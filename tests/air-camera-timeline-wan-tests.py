"""Чистые проверки диагностического lifecycle; никаких моделей, ВМ или сети."""
from pathlib import Path
from contextlib import nullcontext
import ast
import copy
import hashlib
import json
import os
import runpy
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
Q=runpy.run_path(str(HERE/'external-air-duplex.py'))
BASE=HERE/'fixtures/camera-timeline-wan-baseline.py'


def trace(report):
    report['audioTrace']=[{'tag':'final','summary':{'complete':True,'cameraRolesComplete':True,'cameraCoverageComplete':True,'startupComplete':True}}]


def complete_report():
    r=Q['new_report']('github-ubuntu')
    r.update(startup={'outcome':'encoder-ready'},completed=True,consentPreflight={'gestureRejected':True,'nativeInactive':True},
        phases={p:{'observationComplete':True} for p in Q['PHASES']},continuous={'measured':True},
        sweepVerdict={'passed':False,'failures':['free:smoothness','continuous:speech']},
        mediaCleanup={'passed':True},cameraFixtureCleanup=True,peerDiagnosticCompleted=True)
    trace(r);return r


class DiagnosticTests(unittest.TestCase):
    @unittest.skipUnless(os.name=='posix','Exact Linux nofollow/ownership export')
    def test_stopped_pcm_export_exact_and_rejects_replacement(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);source=root/'source.pcm';target=root/'copy.pcm'
            source.write_bytes(b'\x01\x02'*160);source.chmod(0o600)
            proof=Q['copy_pcm'](source,target)
            self.assertEqual(target.read_bytes(),source.read_bytes())
            self.assertEqual(proof['sha256'],hashlib.sha256(source.read_bytes()).hexdigest())
            with self.assertRaises(FileExistsError):Q['copy_pcm'](source,target)
            self.assertEqual(target.read_bytes(),source.read_bytes())
            link=root/'link.pcm';link.symlink_to(source)
            with self.assertRaises(OSError):Q['copy_pcm'](link,root/'bad1.pcm')
            source.chmod(0o644)
            with self.assertRaises(RuntimeError):Q['copy_pcm'](source,root/'bad2.pcm')
            self.assertFalse((root/'bad1.pcm').exists());self.assertFalse((root/'bad2.pcm').exists())

    def test_notice_counters_are_real_safe_deltas_without_replacing_frame_ack(self):
        keys=('noticeLow','noticeHigh','resumeByNotice','resumeByAck','noticeLeadSamples','noticeLeadMs','resumeFrameSamples','resumeFrameMs','acked')
        a={k:10 for k in keys}; b={k:17 for k in keys}
        self.assertEqual(Q['stage_deltas'](a,b),{k:7 for k in keys})
        for bad in (True,1.0,'private',-1,2**53):
            self.assertNotIn('noticeLow',Q['stage_deltas']({'noticeLow':0},{'noticeLow':bad}))
        self.assertNotIn('noticeLow',Q['stage_deltas']({}, {'noticeLow':2}))

    @unittest.skipUnless(os.name=='posix','Exact Linux ownership/mode creator')
    def test_pcm_private_creator_keeps_existing_files_and_creates0600(self):
        # Execute only the real file creator AST; no NumPy/device/browser imports.
        import stat
        path=HERE/'external-air-av-probe.py'
        function=next(n for n in ast.parse(path.read_bytes()).body if isinstance(n,ast.FunctionDef) and n.name=='private_pcm')
        scope={'os':os,'stat':stat};exec(compile(ast.Module(body=[function],type_ignores=[]),str(path),'exec'),scope)
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'record.pcm';mask=os.umask(0o022)
            try:
                with scope['private_pcm'](p) as f:f.write(b'exact')
                if os.name=='posix':self.assertEqual(stat.S_IMODE(p.stat().st_mode),0o600)
                with self.assertRaises(FileExistsError):scope['private_pcm'](p)
                self.assertEqual(p.read_bytes(),b'exact')
                if os.name=='posix':
                    link=Path(td)/'link.pcm';link.symlink_to(p)
                    with self.assertRaises(FileExistsError):scope['private_pcm'](link)
                    self.assertTrue(link.is_symlink());self.assertEqual(p.read_bytes(),b'exact')
            finally:os.umask(mask)

    def test_existing_stale_camera_counter_is_retained_without_new_private_fields(self):
        base={'staleCameraFrames':7,'sent':10,'privateText':'sensitive-before'}
        end={'staleCameraFrames':19,'sent':18,'privateText':'sensitive-after','address':42}
        self.assertEqual(Q['stage_deltas'](base,end),{'staleCameraFrames':12,'sent':8})

    def test_stale_camera_counter_missing_reset_noninteger_or_unsafe_is_omitted(self):
        for before,after in (({}, {'staleCameraFrames':3}),({'staleCameraFrames':3},{})):
            self.assertNotIn('staleCameraFrames',Q['stage_deltas'](before,after))
        for a,b in ((3,2),(-1,3),(True,3),(0,True),(0,1.0),(0,'private'),(0,2**53)):
            self.assertNotIn('staleCameraFrames',Q['stage_deltas']({'staleCameraFrames':a},{'staleCameraFrames':b}))

    def test_exact_baseline_and_all_quality_observers_unchanged(self):
        raw=BASE.read_bytes();self.assertEqual(hashlib.sha256(raw).hexdigest(),'5fc40fae0eb84820c8b4866d2e663d616dbca2ae7487425307ed80a418569667')
        old=ast.parse(raw);new=ast.parse((HERE/'external-air-duplex.py').read_bytes())
        def functions(tree):return {n.name:ast.dump(n,include_attributes=False) for n in tree.body if isinstance(n,(ast.FunctionDef,ast.ClassDef))}
        # Only the preceding finite DOM observation is new; exact old
        # camera/audio cleanup remains structurally identical.
        cleanup=next(n for n in new.body if isinstance(n,ast.FunctionDef) and n.name=="shutdown_media")
        self.assertIsInstance(cleanup.body[0],ast.Try)
        self.assertIn("startupFinalState",ast.unparse(cleanup.body[0]))
        cleanup.body=cleanup.body[1:]
        a,b=functions(old),functions(new)
        for name in ('speech_verdict','verdict','cross_sequence','capture_window','phase_sample','shutdown_media',
                     'ObservedBandwidth','prepare','close_camera','outage_sample','compare_endpoints'):
            self.assertEqual(a[name],b[name],name)
        old_counter=next(n for n in old.body if isinstance(n,ast.Assign) and getattr(n.targets[0],'id',None)=='PRESENTED_COUNTER')
        new_counter=next(n for n in new.body if isinstance(n,ast.Assign) and getattr(n.targets[0],'id',None)=='PRESENTED_COUNTER')
        self.assertEqual(ast.dump(old_counter),ast.dump(new_counter))

    def test_diagnostic_can_complete_with_quality_failure_but_never_product_pass(self):
        r=complete_report();self.assertTrue(Q['diagnostic_complete'](r));self.assertFalse(r['productAccepted'])
        self.assertFalse(r['sweepVerdict']['passed']);self.assertFalse(Q['endpoint_completed'](r))
        self.assertEqual(r['phaseSeconds'],{'free':45,'limited':45,'restored':60});self.assertFalse(r['outageExecuted'])

    def test_any_missing_trace_role_coverage_or_checkpoint_prevents_completion(self):
        base=complete_report()
        for field in ('complete','cameraRolesComplete','cameraCoverageComplete','startupComplete'):
            r=copy.deepcopy(base);r['audioTrace'][0]['summary'][field]=False
            self.assertFalse(Q['diagnostic_complete'](r),field)
        for rows in ([],base['audioTrace']*2,[{'tag':'final','failureType':'ValueError'}]):
            r=copy.deepcopy(base);r['audioTrace']=rows;self.assertFalse(Q['diagnostic_complete'](r))

    def test_cleanup_missing_phase_consent_and_runtime_failure_cannot_pass(self):
        for mutate in (lambda r:r['mediaCleanup'].update(passed=False),
                       lambda r:r.update(cameraFixtureCleanup=False),lambda r:r['phases'].pop('restored'),
                       lambda r:r['phases']['free'].update(observationComplete=False),
                       lambda r:r.update(completed=False),lambda r:r.update(continuous={}),
                       lambda r:r.update(failureType='RuntimeError'),lambda r:r.update(consentPreflight={})):
            r=complete_report();mutate(r);self.assertFalse(Q['diagnostic_complete'](r))

    def test_old_quality_gap_and_speech_criteria_still_fail(self):
        base=runpy.run_path(str(BASE))
        for r in ({},complete_report()):
            self.assertEqual(Q['verdict'](r),base['verdict'](r))
        self.assertFalse(Q['verdict'](complete_report())['passed'])
        self.assertFalse(Q['speech_verdict']({'output':{},'microphone':{}})['passed'])

    def test_environment_is_optin_to_both_traces_only_in_private_driver(self):
        source='    def handle(self, op, data):\n        pass\n                    av_probe = probe(args.name,root,stack,ui,media)\n    os.environ["ALTNET_AIR_DIAGNOSTICS"] = str(diag)\n'
        source+='        return Panel(profile.enter_context(native["session"](root,executable=args.browser,headless=False,require_tor_status=False)))\n'
        modified=Q['instrument_identity'](source)
        self.assertEqual(modified.count('os.environ["ALTNET_AIR_CAMERA_TRACE"] = "1"'),1)
        self.assertEqual(modified.count('os.environ["ALTNET_AIR_TRACE"] = "1"'),1)
        with patch.dict(Q['instrument_identity'].__globals__,TRACE_DIAGNOSTICS=False):
            self.assertNotIn('ALTNET_AIR_CAMERA_TRACE',Q['instrument_identity'](source))

    def mocked_runner(self, trace_good=True, phase_error=False):
        events=[];r=Q['new_report']('github-ubuntu');scope=Q['runner'].__globals__
        def sample(*args):
            events.append(args[1])
            if phase_error:raise RuntimeError('private detail')
            return {'observationComplete':True}
        def checkpoint(ui,report,tag,export=False):
            events.append('checkpoint')
            if trace_good:trace(report)
            else:report['audioTrace']=[{'tag':'final','complete':False}]
        def stop(ui,report):events.append('stop');report['mediaCleanup']={'passed':True};report['passed']=False
        def exchange(cfg,slot,value=None):events.append(slot);return True
        av={'bandwidth_control':lambda:nullcontext(lambda x:nullcontext()),'voice_octets':lambda:nullcontext(lambda:[1,1]),'wire_counts':lambda:[1,1]}
        overrides={'dependencies':lambda:(None,av,{'exchange':exchange}),'prepare':lambda ui:{'gestureRejected':True,'nativeInactive':True},
            'identity':lambda ui:(),'begin_camera':lambda ui,r:r.update(startup={'outcome':'encoder-ready'}),'phase_sample':sample,'persist':lambda r:None,
            'speech_verdict':lambda *a:{'passed':False},'verdict':lambda r:{'passed':False,'failures':['free:smoothness']},
            'trace_checkpoint':checkpoint,'shutdown_media':stop,'outage_sample':lambda *a,**k:(_ for _ in ()).throw(AssertionError('outage forbidden'))}
        with patch.dict(scope,overrides):
            if phase_error or not trace_good:
                with self.assertRaises((ValueError,RuntimeError)):Q['runner'](lambda *a,**k:{'measured':True},{'duplex_report':r})
            else:Q['runner'](lambda *a,**k:{'measured':True},{'duplex_report':r})
        return r,events

    def test_actual_runner_failed_quality_kept_single_checkpoint_before_stop(self):
        r,events=self.mocked_runner();self.assertTrue(r['diagnosticCompleted']);self.assertFalse(r['sweepVerdict']['passed'])
        self.assertEqual(events.count('checkpoint'),1);self.assertLess(events.index('checkpoint'),events.index('stop'))
        self.assertLess(events.index('stop'),events.index('avReceipt'));self.assertTrue(r['peerDiagnosticCompleted'])
        self.assertFalse(any('recovery' in e for e in events));self.assertEqual(list(r['phases']),list(Q['PHASES']))

    def test_actual_runner_failed_checkpoint_still_stops_and_does_not_send_completion(self):
        r,events=self.mocked_runner(trace_good=False);self.assertIn('stop',events)
        self.assertFalse(r['diagnosticCompleted']);self.assertNotIn('avReceipt',events)

    def test_actual_runner_phase_exception_keeps_partial_failure_and_cleanup(self):
        r,events=self.mocked_runner(phase_error=True);self.assertIn('checkpoint',events);self.assertIn('stop',events)
        self.assertFalse(r['diagnosticCompleted']);self.assertFalse(r['completed'])

    def test_actual_host_waits_for_peer_only_after_local_trace_and_cleanup(self):
        events=[];scope=Q['host'].__globals__;endpoint=SimpleNamespace(cmd=lambda op,**k:{'phase':'invited'} if op=='airview' else {'measured':True})
        def checkpoint(ui,r,tag,export=False):events.append('checkpoint');trace(r)
        def shutdown(ui,r):events.append('stop');r['mediaCleanup']={'passed':True};r['passed']=False
        def slot(key,value=None):events.append(key);return True
        def wait(fn,accept,*a):v=fn();self.assertTrue(accept(v));return v
        with patch.dict(scope,prepare=lambda ui:{'gestureRejected':True,'nativeInactive':True},identity=lambda ui:(),begin_camera=lambda ui,r:r.update(startup={'outcome':'encoder-ready'}),
            phase_sample=lambda *a:{'observationComplete':True},speech_verdict=lambda *a:{'passed':False},
            verdict=lambda r:{'passed':False,'failures':['free:smoothness']},trace_checkpoint=checkpoint,shutdown_media=shutdown,
            outage_sample=lambda *a:(_ for _ in ()).throw(AssertionError('outage forbidden'))):
            r=Q['host'](endpoint,slot,wait,lambda *a:None)
        self.assertTrue(r['diagnosticCompleted']);self.assertTrue(r['peerDiagnosticCompleted']);self.assertFalse(r['productAccepted'])
        self.assertEqual(events.count('checkpoint'),1);self.assertLess(events.index('checkpoint'),events.index('stop'))
        self.assertLess(events.index('stop'),events.index('avReceipt'))

    def test_actual_main_uses_diagnostic_status_and_requires_camera_cleanup(self):
        for clean in (True,False):
            r=complete_report();camera=SimpleNamespace(stdout=SimpleNamespace(readline=lambda:'ready'))
            with (tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,QA_TRANSFER='{}',ALTNET_QA_RESULT=str(Path(folder)/'result.json')),
                 patch.object(sys,'argv',['pilot','call'])):
                with patch.dict(Q['main'].__globals__,SOURCE='c'*40,DIGEST='d'*64,new_report=lambda role:r,verify_install=lambda **kwargs:{'verified':True},
                    subprocess=SimpleNamespace(Popen=lambda *a,**k:camera,PIPE=-1),dependencies=lambda:(None,None,{'call':lambda *a:None}),
                    guest_driver_tree=lambda g:nullcontext(),close_camera=lambda c:clean):
                    if clean:Q['main']()
                    else:
                        with self.assertRaises(SystemExit):Q['main']()
                saved=json.loads((Path(folder)/'result.json').read_bytes());self.assertEqual(saved['diagnosticCompleted'],clean)
                self.assertFalse(saved['passed']);self.assertFalse(saved['productAccepted'])

    def test_unbound_main_cannot_install_or_start_media(self):
        for mode in ('install','call'):
            with patch.object(sys,'argv',['pilot',mode]),patch.dict(Q['main'].__globals__,SOURCE=None,DIGEST=None,
                install=lambda c:(_ for _ in ()).throw(AssertionError('install forbidden')),
                verify_install=lambda **kwargs:(_ for _ in ()).throw(AssertionError('runtime forbidden')),persist=lambda r:None):
                with self.assertRaises(SystemExit):Q['main']()


if __name__=='__main__':unittest.main()
