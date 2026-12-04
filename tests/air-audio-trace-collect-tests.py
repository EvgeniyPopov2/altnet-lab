#!/usr/bin/env python3
"""Checkpoint collector: schema privacy, argv/process ownership and bounded wait."""
import copy
from contextlib import ExitStack
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import signal
import stat
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

PATH=Path(__file__).with_name('air-audio-trace-collect.py')
spec=importlib.util.spec_from_file_location('audio_collect',PATH)
c=importlib.util.module_from_spec(spec);spec.loader.exec_module(c)
STEM='audio-trace-player-123'
READY={'schema':'altnet-audio-trace-ready-v1','pid':123,'role':'player','originNs':100,'epochNs':1000}


def window(serial=1):
    return {'schema':'altnet-audio-trace-v1','pid':123,'role':'player','originNs':100,'epochNs':1000,
        'throughNs':200,'serial':serial,'events':[[150,20,0,1,20,0,0,0,0,1920,0,220,220,0]],
        'counts':[[20,0,1]],'stages':dict(c.STAGES),'windowStartNs':100,'windowEndNs':200,
        'previousCounts':[],'dropped':0,'flowOverflow':0,'windowFlowOverflow':0,'errors':0,
        'expired':False,'checkpoints':[],'limit':8192,'checkpointLimit':16}


def cost(serial=1):
    return {'schema':'altnet-audio-trace-checkpoints-v1','pid':123,'checkpoints':[[serial,200,210,1]],
        'checkpointLimit':16,'indexWriteCostIncluded':False}


class Schema(unittest.TestCase):
    def test_exact_ready_serial_cost(self):
        self.assertEqual(c.validate(STEM+'.ready.json',READY),READY)
        self.assertEqual(c.validate(STEM+'.0001.json',window(),READY)['serial'],1)
        self.assertEqual(c.validate(STEM+'.checkpoints.json',cost(),READY)['checkpoints'][0][3],1)

    def test_rejects_unexpected_text_or_fields_and_wrong_identity(self):
        for mutate in [lambda x:x.update(address='private'),lambda x:x.update(pid=124),
                lambda x:x['events'][0].append('PCM'),lambda x:x['events'][0].__setitem__(6,'address'),
                lambda x:x.update(serial=17),lambda x:x.update(originNs=90),
                lambda x:x.update(events=[x['events'][0]]*8193),lambda x:x.update(throughNs=200.0)]:
            data=window();mutate(data)
            with self.subTest(data=list(data)),self.assertRaises(ValueError):
                c.validate(STEM+'.0001.json',data,READY)

    def test_rejects_nonfinite_duplicate_counters_and_foreign_paths(self):
        for mutate in [lambda x:x['events'][0].__setitem__(6,float('nan')),
                lambda x:x['counts'].append([20,0,2]),lambda x:x.update(stages={'arbitrary':1})]:
            data=window();mutate(data)
            with self.assertRaises(ValueError):c.validate(STEM+'.0001.json',data,READY)
        with self.assertRaises(ValueError):c.validate('../../private.json',READY)

    def test_argv_matches_real_parent_and_player_only(self):
        self.assertTrue(c.approved_argv(['/usr/bin/python3','-I','-B',c.BASE+'voice_transport.py','--contact-air'],'transport'))
        self.assertTrue(c.approved_argv(['/usr/bin/python3.10','-IB',c.BASE+'air_playout.py','qa-speakers'],'player'))
        for argv in [['/usr/bin/python3','-c',c.BASE+'air_playout.py'],
                ['/usr/bin/python3','-IB','/tmp/air_playout.py','qa'],
                ['/usr/bin/python3','-IB',c.BASE+'air_playout.py','0'],
                ['/usr/bin/python3','-I','-B',c.BASE+'voice_transport.py','--identity'],
                ['/bin/sh','-c','python3 '+c.BASE+'voice_transport.py']]:
            self.assertFalse(c.approved_argv(argv,'player'))
            self.assertFalse(c.approved_argv(argv,'transport'))

    def test_feedback_player_has_one_exact_optional_flag(self):
        prefix=['/usr/bin/python3','-IB',c.BASE+'air_playout.py']
        for suffix in (['speakers'],['--feedback','speakers']):
            self.assertTrue(c.approved_argv(prefix+suffix,'player'))
            self.assertFalse(c.approved_argv(prefix+suffix,'unknown'))
        for suffix in (['--feedback'],['--unknown','speakers'],['--feedback','0'],
                       ['speakers','--feedback'],['--feedback','speakers','extra'],
                       ['--feedback','--feedback','speakers'],['--feedback','../sink']):
            self.assertFalse(c.approved_argv(prefix+suffix,'player'),suffix)

    def test_signal_is_not_checkpoint_confirmation(self):
        with patch.object(c,'read_json',side_effect=FileNotFoundError):
            self.assertIsNone(c.confirmed_serial(42,STEM,0,READY))
        documents={STEM+'.checkpoints.json':cost(),STEM+'.0001.json':window()}
        with patch.object(c,'read_json',side_effect=lambda fd,name:(documents[name],100)):
            self.assertEqual(c.confirmed_serial(42,STEM,0,READY),1)
            self.assertIsNone(c.confirmed_serial(42,STEM,1,READY))

    def test_pins_match_actual_current_native_modules(self):
        native=PATH.parents[1]/'browser/tor-browser/linux'
        for role,name in (('player','air_playout.py'),('transport','voice_transport.py')):
            with self.subTest(role=role):
                self.assertEqual(c.SOURCE_SHA[role],hashlib.sha256((native/name).read_bytes()).hexdigest())

    def test_stale_media_pins_reject_actual_current_source(self):
        for role,name,old in (
            ('player','air_playout.py','2c5995e0ed98983f9ffcefd618f9ff5f8b3c8a781ebd84d0b5b56d082e560787'),
            ('player','air_playout.py','c98a9d4f2d9343ab81b8e6547ddd3f2b7f1a514382f0d06c7e6066f957771ba8'),
            ('player','air_playout.py','a1b83efe5cc996322b2b85129a36b96f200182792606880ed296f3c99ab2b370'),
            ('transport','voice_transport.py','65fbbf004f35e44127647c77e4453056b957a0e37721c2976f0576891828f1f8'),
            ('transport','voice_transport.py','190ecad2237d4cedbc4d3949c3aa62042b72393c73a5eac8b55b44963a4a3dec'),
        ):
            with self.subTest(role=role):
                self.check_stale_media_pin(role,name,old)

    def check_stale_media_pin(self,role,name,old):
        # В WAN старый pin закрывал signal всем новым player. Не ослабляем
        # identity-проверку: правильные байты принимаются, старый pin — нет.
        script=(PATH.parents[1]/'browser/tor-browser/linux'/name).read_bytes()
        ready={**READY,'role':role,'originNs':1_000_000_000}
        def read_bytes(path):
            if path.name=='cmdline':
                suffix='\0speakers\0' if role=='player' else '\0'
                return ('/usr/bin/python3\0-IB\0'+c.BASE+name+suffix).encode()
            if path.name=='environ':return b'ALTNET_AIR_TRACE=1\0ALTNET_AIR_DIAGNOSTICS=/tmp/private\0PULSE_SERVER=unix:/tmp/pulse\0'
            return script
        def read_text(path):
            if path.name=='status':return 'Uid:\t1000\t1000\t1000\t1000\n'
            fields=['S']+['0']*19;fields[19]='10'
            return '123 (python3) '+' '.join(fields)
        with ExitStack() as stack:
            stack.enter_context(patch.object(os,'geteuid',return_value=1000,create=True))
            stack.enter_context(patch.object(os,'sysconf',return_value=100,create=True))
            stack.enter_context(patch.object(os,'readlink',return_value='/usr/bin/python3.10'))
            stack.enter_context(patch.object(Path,'stat',return_value=SimpleNamespace(st_uid=1000)))
            stack.enter_context(patch.object(Path,'lstat',return_value=SimpleNamespace(st_uid=0,st_mode=stat.S_IFREG|0o644)))
            stack.enter_context(patch.object(Path,'read_bytes',read_bytes))
            stack.enter_context(patch.object(Path,'read_text',read_text))
            c.process_matches(ready,'/tmp/private')
            with patch.dict(c.SOURCE_SHA,{role:old}):
                with self.assertRaises(ValueError):c.process_matches(ready,'/tmp/private')

    def test_exact_process_environment_owner_starttime_and_source_gate(self):
        ready={**READY,'originNs':1_000_000_000}
        script=b'public fixture'
        cases=[{}, {'uid':1001},{'trace':b'0'},{'directory':b'/tmp/other'},
            {'pulse':b'tcp:remote'},{'ticks':200},{'exe':'/tmp/python3'},
            {'script':b'changed'},{'mode':stat.S_IFLNK|0o777}]
        for case in cases:
            def read_bytes(path):
                if path.name=='cmdline':return ('/usr/bin/python3\0-IB\0'+c.BASE+'air_playout.py\0speakers\0').encode()
                if path.name=='environ':return (b'ALTNET_AIR_TRACE='+case.get('trace',b'1')+
                    b'\0ALTNET_AIR_DIAGNOSTICS='+case.get('directory',b'/tmp/private')+
                    b'\0PULSE_SERVER='+case.get('pulse',b'unix:/tmp/pulse')+b'\0')
                return case.get('script',script)
            def read_text(path):
                if path.name=='status':return 'Uid:\t'+('\t'.join([str(case.get('uid',1000))]*4))+'\n'
                fields=['S']+['0']*19;fields[19]=str(case.get('ticks',10))
                return '123 (python3) '+' '.join(fields)
            with self.subTest(case=case),ExitStack() as stack:
                stack.enter_context(patch.object(os,'geteuid',return_value=1000,create=True))
                stack.enter_context(patch.object(os,'sysconf',return_value=100,create=True))
                stack.enter_context(patch.object(os,'readlink',return_value=case.get('exe','/usr/bin/python3.10')))
                stack.enter_context(patch.object(Path,'stat',return_value=SimpleNamespace(st_uid=1000)))
                stack.enter_context(patch.object(Path,'lstat',return_value=SimpleNamespace(st_uid=0,st_mode=case.get('mode',stat.S_IFREG|0o644))))
                stack.enter_context(patch.object(Path,'read_bytes',read_bytes))
                stack.enter_context(patch.object(Path,'read_text',read_text))
                stack.enter_context(patch.dict(c.SOURCE_SHA,{'player':hashlib.sha256(script).hexdigest()}))
                if case:
                    with self.assertRaises(ValueError):c.process_matches(ready,'/tmp/private')
                else:c.process_matches(ready,'/tmp/private')


@unittest.skipUnless(sys.platform.startswith('linux'),'Linux private files/process guards')
class LinuxFiles(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='air-collect-unit-')
        self.root=Path(self.temp.name);self.root.chmod(0o700)
        self.source=self.root/'source';self.source.mkdir(mode=0o700)
        self.put(STEM+'.ready.json',READY)

    def tearDown(self):self.temp.cleanup()

    def put(self,name,value):
        p=self.source/name;p.write_text(json.dumps(value));p.chmod(0o600)

    def test_private_schema_copy_and_confirmation(self):
        def checkpoint(*args):
            self.put(STEM+'.0001.json',window());self.put(STEM+'.checkpoints.json',cost())
        with patch.object(os,'pidfd_open',side_effect=lambda *_:os.open('/dev/null',os.O_RDONLY)), \
                patch.object(c,'process_matches'),patch.object(signal,'pidfd_send_signal',side_effect=checkpoint) as send:
            result=c.collect(self.source,self.root/'result')
        self.assertTrue(result['complete']);self.assertEqual(send.call_count,1)
        self.assertEqual(result['copied'],3)
        for file in (self.root/'result').iterdir():self.assertEqual(stat.S_IMODE(file.stat().st_mode),0o600)

    def test_identity_refusal_never_signals_and_keeps_old_windows(self):
        self.put(STEM+'.0001.json',window());self.put(STEM+'.checkpoints.json',cost())
        with patch.object(os,'pidfd_open',side_effect=lambda *_:os.open('/dev/null',os.O_RDONLY)), \
                patch.object(c,'process_matches',side_effect=ValueError),patch.object(signal,'pidfd_send_signal') as send:
            result=c.collect(self.source,self.root/'result')
        send.assert_not_called();self.assertFalse(result['complete'])
        self.assertEqual(result['copied'],3)
        self.assertTrue(result['processes'][0]['incompleteTail'])

    def test_dead_player_marks_unflushed_tail_without_signal(self):
        with patch.object(os,'pidfd_open',side_effect=ProcessLookupError),patch.object(signal,'pidfd_send_signal') as send:
            result=c.collect(self.source,self.root/'result')
        send.assert_not_called()
        self.assertEqual(result['processes'][0]['state'],'exited-unflushed-tail')
        self.assertFalse(result['complete'])

    def test_symlink_hardlink_and_public_files_refused(self):
        p=self.source/(STEM+'.ready.json')
        original=p.read_bytes();p.chmod(0o644)
        fd=c.private_directory(self.source)
        try:
            with self.assertRaises(ValueError):c.inventory(fd)
            p.chmod(0o600);os.link(p,self.root/'hard')
            with self.assertRaises(ValueError):c.inventory(fd)
            p.unlink();p.symlink_to(self.root/'hard')
            with self.assertRaises(OSError):c.inventory(fd)
            self.assertEqual((self.root/'hard').read_bytes(),original)
        finally:os.close(fd)

    def test_duplicate_json_keys_and_existing_output_refused(self):
        p=self.source/(STEM+'.ready.json');p.write_text('{"pid":123,"pid":124}')
        output=self.root/'result';output.mkdir(mode=0o700)
        keep=output/'keep';keep.write_text('untouched')
        result=c.collect(self.source,output)
        self.assertFalse(result['complete']);self.assertEqual(keep.read_text(),'untouched')
        fd=c.private_directory(self.source)
        try:
            with self.assertRaises(ValueError):c.inventory(fd)
        finally:os.close(fd)

    def test_quota_prevents_any_further_signal(self):
        self.put(STEM+'.0016.json',window(16));self.put(STEM+'.checkpoints.json',cost(16))
        with patch.object(os,'pidfd_open') as pidfd:
            result=c.collect(self.source,self.root/'result')
        pidfd.assert_not_called()
        self.assertEqual(result['processes'][0]['state'],'checkpoint-quota')

    def test_wait_deadline_does_not_infer_success_from_signal(self):
        # После signal нет durable serial; искусственные часы исключают sleep4s.
        with patch.object(os,'pidfd_open',side_effect=lambda *_:os.open('/dev/null',os.O_RDONLY)), \
                patch.object(c,'process_matches'),patch.object(signal,'pidfd_send_signal') as send, \
                patch.object(c.time,'monotonic',side_effect=[0,0,0,5]):
            result=c.collect(self.source,self.root/'result')
        self.assertEqual(send.call_count,1)
        self.assertFalse(result['complete'])
        self.assertEqual(result['processes'][0]['state'],'checkpoint-timeout')


if __name__=='__main__':unittest.main()
