"""Локальные causal/negative checks; Linux guards требуют --require-linux в CI."""
import ast
import asyncio
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import struct
import sys
import tempfile
import time
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
NATIVE=HERE.parent/'browser/tor-browser/linux'
# Canonical capture and media/queue ASTs after removing timing observers.
BASE_AST_SHA={'air_capture.py': '3a71e7e7fbbc5efcca49f61ba4048cfdd4db6efd8e3b082beeb81a566fafd8d3', 'air_tracks.py': '5e6b6ff1198115474dcf2442aa77c08452654642540cdf958a1bac95a0a018e3'}
BASE_AUDIO_METHOD_SHA={'_write': '111ef4d9ddc26154ed1a7ce0d223731c06c888b2b574d3bce04ac771c7298978', 'flow': '3f866fc0c7b67c32a456902e5da321f6f1c09b14e67c89e13fbca13cacf0b021', 'point': '5fd28dcc47a64d68e96bb661989cbd90af1b806bc6549b7d6a99f5bc48cd1cba', '_heartbeat': '023de6ff41bab091e0815ad73345dec11b0d4f62886f911e19661e44372f8de2', '_signal': '6727ac68fc9a5d086256ca3a8fac7956db4a80c7bb03e45fa2e85f025bc51ed8'}
import hashlib
def canonical_ast(node):
    # Python3.14 ast.dump omits empty fields; normalized JSON is stable across3.10+.
    if isinstance(node,ast.AST):
        return [type(node).__name__, [[name,canonical_ast(value)]
            for name,value in sorted(ast.iter_fields(node)) if value is not None and value != []]]
    if isinstance(node,list):return [canonical_ast(value) for value in node]
    if isinstance(node,bytes):return ['bytes',node.hex()]
    if node is Ellipsis:return ['ellipsis']
    return node

def ast_digest(node):
    return hashlib.sha256(json.dumps(canonical_ast(node),separators=(',',':'),ensure_ascii=True).encode()).hexdigest()



def load(name, root=NATIVE):
    module=ModuleType(name)
    module.__file__=str(root/name)
    # PRISM не участвует в camera VP8; ни codec, ни OS services не запускаются.
    with patch('runpy.run_path',return_value={}):
        exec(compile((root/name).read_bytes(),str(root/name),'exec'),module.__dict__)
    return module


diag=load('air_audio_trace.py')
tracks=load('air_tracks.py')
capture=load('air_capture.py')
spec=importlib.util.spec_from_file_location('collector',HERE/'air-camera-trace-collect.py')
collector=importlib.util.module_from_spec(spec);spec.loader.exec_module(collector)
analysis_spec=importlib.util.spec_from_file_location('camera_analysis',HERE/'air-camera-timeline-analysis.py')
analyse=importlib.util.module_from_spec(analysis_spec);analysis_spec.loader.exec_module(analyse)


class StripHooks(ast.NodeTransformer):
    def visit_If(self,node):
        if any(isinstance(n,ast.Name) and n.id.startswith('qa_') for n in ast.walk(node.test)):
            return None
        if 'ALTNET_AIR_CAMERA_TRACE' in ast.unparse(node.test):return None
        return self.generic_visit(node)
    def visit_Assign(self,node):
        if any(isinstance(n,ast.Name) and n.id.startswith('qa_') for t in node.targets for n in ast.walk(t)):
            return None
        return self.generic_visit(node)
    def visit_FunctionDef(self,node):
        return None if node.name=='_camera_context' else self.generic_visit(node)


class Scope(unittest.TestCase):
    def test_entire_capture_and_tracks_ast_equal_after_removing_observers(self):
        for name in ('air_capture.py','air_tracks.py'):
            after=StripHooks().visit(ast.parse((NATIVE/name).read_text(encoding='utf-8')))
            self.assertEqual(ast_digest(after),BASE_AST_SHA[name],name)
    def test_audio_writer_sparse_events_signal_and_heartbeat_unchanged(self):
        def methods(root):
            tree=ast.parse((root/'air_audio_trace.py').read_text(encoding='utf-8'))
            cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='AudioTrace')
            return {n.name:ast_digest(n) for n in cls.body if isinstance(n,ast.FunctionDef)}
        after=methods(NATIVE)
        for name in ('_write','flow','point','_signal','_heartbeat'):
            self.assertEqual(after[name],BASE_AUDIO_METHOD_SHA[name])
    def test_off_does_not_open_files_register_signal_or_allocate(self):
        with patch.dict(os.environ,{},clear=True),patch.object(diag,'AudioTrace') as constructor:
            self.assertIsNone(diag.get_trace('transport'))
            self.assertIsNone(diag.get_trace('capture'))
            constructor.assert_not_called()


class NumericArena(unittest.TestCase):
    def arena(self,role='transport'):
        return diag.CameraTimeline(role,time.monotonic_ns())
    def test_every_event_kept_no_sparse_filter_and_no_token_export(self):
        a=self.arena();epoch=a.stream('private-wire-token-never-export',1)
        for i in range(120):a.point('firstWrite',epoch,i*33,100)
        report=a.report()
        self.assertEqual(len(report['rows']),120)
        self.assertTrue(report['complete'])
        self.assertNotIn('private-wire-token',json.dumps(report))
        self.assertFalse(report['accepted'])
    def test_unknown_text_bool_negative_overflow_are_rejected(self):
        a=self.arena();epoch=a.stream('x',1)
        for args in [('unknown-private',epoch,1,1),('firstWrite',epoch,True,1),
                     ('firstWrite',epoch,1,98305),('firstWrite',epoch,1,1,'peer'),
                     ('firstWrite',epoch,1,1,2**64)]:
            a.point(*args)
        self.assertEqual(a.errors,5);self.assertEqual(a.used,0)
        self.assertNotIn('peer',json.dumps(a.report()))
    def test_limit_no_wrap_and_expiry_do_not_clear_or_grow(self):
        with patch.dict(diag.CAMERA_LIMITS,{'capture':3}):a=self.arena('capture')
        epoch=a.stream('x',3)
        for i in range(5):a.point('encodeEnd',epoch,i,10)
        self.assertEqual([r[3] for r in a.report()['rows']],[0,1,2])
        self.assertEqual(a.dropped,2);self.assertEqual(len(a.rows),30)
        with patch.object(diag.time,'monotonic_ns',return_value=a.first+diag.CAMERA_DURATION_NS+1):
            a.point('encodeEnd',epoch,10,10)
        self.assertEqual(a.expired,1);self.assertFalse(a.report()['complete'])
    def test_stream_quota_is_bounded_and_new_epochs_are_distinct(self):
        a=self.arena()
        self.assertNotEqual(a.stream('same',1),a.stream('same',2))
        for i in range(30):a.stream(str(i),1)
        self.assertEqual(a.stream('extra',1),0)
        self.assertEqual(len(a.streams),32);self.assertEqual(a.stream_overflow,1)
    def test_actual_schema_and_private_or_forged_complete_rejected(self):
        a=self.arena();a.point('firstWrite',a.stream('x',1),33,100)
        valid=a.report();through=time.monotonic_ns()
        collector.camera_timeline(valid,'transport',a.origin,through)
        for mutate in (lambda r:r.update(private='secret'),lambda r:r.update(complete=False),
                       lambda r:r['rows'][0].__setitem__(3,'private'),
                       lambda r:r.update(dropped=1),lambda r:r['rows'][0].__setitem__(0,2**63)):
            bad=copy.deepcopy(valid);mutate(bad)
            with self.assertRaises(ValueError):collector.camera_timeline(bad,'transport',a.origin,through)
    def test_maximum_encoded_report_fits_exact_file_bound(self):
        a=self.arena();a.stream('x',1)
        # Максимальная ширина чисел в каждой разрешённой колонке.
        row=[240_000_000_000,47,32,0xffffffff,98304,*([1_000_000_000]*5)]
        worst=len(json.dumps(row,separators=(',',':')))+1
        self.assertLess(worst*a.limit+65536,collector.MAX_BYTES)
        self.assertEqual(a.report()['rawArrayBytes'],7_864_320)


class Matching(unittest.TestCase):
    def test_repeated_credit_and_pacing_waits_pair_in_order_not_as_frame_ack(self):
        rows=[[0,20,1,33,100,0,0,0,0,0],[90,21,1,-1,0,0,0,0,0,0],
              [100,20,1,33,100,0,0,0,0,0],[180,21,1,-1,0,0,0,0,0,0],
              [200,20,1,66,100,0,0,0,0,0]]
        result=analyse.local_wait_pairs(rows,20,21,1)
        self.assertEqual([r['durationNs'] for r in result['samples']],[90,80])
        self.assertEqual(result['missingEnds'],1)
        self.assertFalse(result['waitedFrameNecessarilySent'])
        with self.assertRaises(ValueError):analyse.local_wait_pairs([rows[0],rows[2]],20,21,1)
    def rows(self,code,epoch=1,clock=0):
        return [[clock+i*1000000,code,epoch,i*33,100+i,0,0,0,0,0] for i in range(4)]
    def test_crosshost_arbitrary_clock_offset_does_not_change_pair(self):
        expected=analyse.cross_endpoint_alignment(self.rows(47),self.rows(40,5))
        offset=analyse.cross_endpoint_alignment(self.rows(47,clock=10**14),self.rows(40,5,-10**14))
        self.assertEqual(expected,offset);self.assertTrue(expected['matched'])
        self.assertFalse(expected['crossHostTimeSubtracted'])
    def test_identical_restart_sequence_and_reordered_frames_rejected(self):
        self.assertFalse(analyse.cross_endpoint_alignment(self.rows(47)+self.rows(47,2),self.rows(40))['matched'])
        self.assertFalse(analyse.cross_endpoint_alignment(self.rows(47),list(reversed(self.rows(40))))['matched'])
        with self.assertRaises(ValueError):analyse.cross_endpoint_alignment(self.rows(47)*2,self.rows(40))
    def test_missing_end_not_zero_and_real_local_encode_delay_preserved(self):
        rows=[[0,2,1,33,0,0,0,0,0,0],[90_000_000,3,1,33,100,0,0,0,0,0],
              [100_000_000,2,1,66,0,0,0,0,0,0]]
        result=analyse.local_spans(rows,2,3,1,by_pts=True)
        self.assertEqual(result['samples'][0]['durationNs'],90_000_000)
        self.assertEqual(result['missingEnds'],1)
    def test_ui_adapter_retains250_failure_and_omits_motion_hash(self):
        v={'complete':True,'restored':True,'motionVerified':True,'motionSamples':[{'hash':'private'}],
           'worstFrameGaps':[{'gapMs':501,'fromMs':100,'toMs':601,'tail':False,
             'previousFrame':{'epoch':1,'timestampUs':33000},'nextFrame':{'epoch':1,'timestampUs':66000}}]}
        result=analyse.presented_gap_keys(v)
        self.assertEqual(result['gaps'][0]['gapMs'],501)
        self.assertFalse(result['accepted']);self.assertNotIn('private',json.dumps(result))
        v['complete']=False
        with self.assertRaises(ValueError):analyse.presented_gap_keys(v)


class CollectorGuards(unittest.TestCase):
    def test_incomplete_boundaries_multi_target_and_checkpoint_double_count_rejected(self):
        required={'capture':(1,2,3,4),'transport':(10,11,24,47,25,26,40,41,42,43,44,45)}
        reports=[]
        for pid,(role,codes) in enumerate(required.items(),1):
            rows=[[i,c,1,i,100,0,0,1,0,0] for c in codes for i in range(3)]
            reports.append({'role':role,'pid':pid,'serial':1,'cameraTimeline':{'role':role,'rows':rows}})
        self.assertTrue(collector.camera_coverage(reports)['complete'])
        short=copy.deepcopy(reports)
        short[0]['cameraTimeline']['rows']=short[0]['cameraTimeline']['rows'][:2]
        self.assertFalse(collector.camera_coverage(short)['complete'])
        duplicated=copy.deepcopy(reports)
        for r in duplicated:r['cameraTimeline']['rows']=[row for row in r['cameraTimeline']['rows'] if row[0]==0]
        self.assertFalse(collector.camera_coverage(duplicated*3)['complete'])
        multi=copy.deepcopy(reports)
        next(r for r in multi[1]['cameraTimeline']['rows'] if r[1]==11)[7]=2
        self.assertFalse(collector.camera_coverage(multi)['complete'])
    def test_only_exact_camera_child_argv_allowed(self):
        settings=[[1280,720,30],'video4linux2','/dev/video2',{},98304,
            [[1280,720,30,100000]]*5,False,False,False,3]
        prefix=['/usr/bin/python3','-IB',collector.BASE+'air_capture.py']
        self.assertTrue(collector.approved_argv(prefix+[json.dumps(settings)],'capture'))
        for index,value in ((1,'x11grab'),(2,'https://private'),(9,True),(6,True),(0,[1920,1080,60])):
            changed=copy.deepcopy(settings);changed[index]=value
            self.assertFalse(collector.approved_argv(prefix+[json.dumps(changed)],'capture'))
        self.assertFalse(collector.approved_argv(prefix+['{}'],'capture'))
        self.assertFalse(collector.approved_argv(prefix+[json.dumps(settings),'extra'],'capture'))
    def test_feedback_player_has_one_exact_optional_flag(self):
        prefix=['/usr/bin/python3','-IB',collector.BASE+'air_playout.py']
        for suffix in (['speakers'],['--feedback','speakers']):
            self.assertTrue(collector.approved_argv(prefix+suffix,'player'))
            self.assertFalse(collector.approved_argv(prefix+suffix,'unknown'))
        for suffix in (['--feedback'],['--unknown','speakers'],['--feedback','0'],
                       ['speakers','--feedback'],['--feedback','speakers','extra'],
                       ['--feedback','--feedback','speakers'],['--feedback','../sink']):
            self.assertFalse(collector.approved_argv(prefix+suffix,'player'),suffix)

    def test_collector_source_pins_match_all_three_actual_files(self):
        import hashlib
        self.assertEqual(set(collector.CAMERA_SOURCE_SHA),{'air_tracks.py','air_capture.py','air_audio_trace.py'})
        for name,digest in collector.CAMERA_SOURCE_SHA.items():
            self.assertEqual(hashlib.sha256((NATIVE/name).read_bytes()).hexdigest(),digest)


class ActualPath(unittest.IsolatedAsyncioTestCase):
    async def exchange(self,enabled):
        sender_arena=diag.CameraTimeline('transport',time.monotonic_ns()) if enabled else None
        receiver_arena=diag.CameraTimeline('transport',time.monotonic_ns()) if enabled else None
        data_reader,ack_reader=asyncio.StreamReader(),asyncio.StreamReader()
        tx,acks=[],[]
        class Writer:
            def __init__(self,reader,out):self.reader,self.out=reader,out
            def write(self,data):self.out.append(bytes(data));self.reader.feed_data(data)
            async def drain(self):await asyncio.sleep(0)
            def close(self):pass
        async def offer(*_):pass
        def make(arena):
            voice=SimpleNamespace(distant_video=set(),reserve_ms=lambda:220,audio_delayed=lambda **_:False)
            member=('other',voice,asyncio.Queue())
            lobby=SimpleNamespace(room='private-room-not-exported',known={'other':({'id':'other'},b'pin')},
                video=SimpleNamespace(connection=lambda _:member),
                voice=SimpleNamespace(_AUDIO_TRACE=SimpleNamespace(camera=arena),media_diagnostic=lambda **_:None))
            result=tracks.Tracks(lobby,offer);result.room=lobby.room
            return result,member
        sender,member=make(sender_arena);receiver,_=make(receiver_arena)
        desc={'v':3,'id':'a'*32,'source':'camera','format':'720p30','codec':'vp8'}
        sender.local=desc;queue=tracks.Pictures();sender.targets['other']=queue
        receiver.formats={'720p30'};receiver.spatial=receiver.reserve_feedback=True
        receiver.last_poll=time.monotonic()
        async def route(*_):return ack_reader,Writer(data_reader,tx)
        sender.media_stream=route
        key=b'\x10\x00\x00\x9d\x01\x2a'+struct.pack('<HH',1280,720)
        delta=b'\x11\x00\x00\x00'
        sender.put(0,key)
        receive=asyncio.create_task(receiver.receive('other',receiver.room,desc,data_reader,Writer(ack_reader,acks)))
        send=asyncio.create_task(sender.send({'id':'other'},member,desc,queue))
        async def count(n):
            while sender.stages['acked']<n:
                if send.done():send.result();self.fail('Sender exited')
                if receive.done():receive.result();self.fail('Receiver exited')
                await asyncio.sleep(0)
        try:
            await asyncio.wait_for(count(1),1)
            for i in range(1,5):
                sender.put(i*33,delta)
                await asyncio.wait_for(count(i+1),1)
            snapshot=receiver.snapshot(['720p30'],spatial=True,reserve_feedback=True)
        finally:
            send.cancel();receive.cancel();await asyncio.gather(send,receive,return_exceptions=True)
        return b''.join(tx),b''.join(acks),snapshot,sender_arena,receiver_arena
    async def test_real_send_receive_snapshot_bytes_and_ack_unchanged(self):
        off=await self.exchange(False);on=await self.exchange(True)
        self.assertEqual(off[:3],on[:3])
        for arena in on[3:]:self.assertTrue(arena.report()['complete'])
        alignment=analyse.cross_endpoint_alignment(on[3].report()['rows'],on[4].report()['rows'])
        self.assertTrue(alignment['matched'])
        for code in (11,24,47,25,26):self.assertEqual(sum(r[1]==code for r in on[3].report()['rows']),5)
        for code in (40,41,42,43,44,45):self.assertEqual(sum(r[1]==code for r in on[4].report()['rows']),5)


class ActualCapture(unittest.TestCase):
    def frame(self,enabled):
        module=load('air_capture.py')
        clock=SimpleNamespace(now=1.)
        arena=diag.CameraTimeline('capture',1_000_000_000) if enabled else None
        trace=SimpleNamespace(camera=arena,poll=lambda:None)
        out=io.BytesIO()
        class Encoder:
            def open(self):pass
            def encode(self,frame):
                # Настоящий worker вызывает этот codec; задержка возникает внутри encode.
                clock.now+=.09
                data=b'\x10\x00\x00\x9d\x01\x2a'+struct.pack('<HH',self.width,self.height)
                class Packet:
                    size=len(data)
                    is_keyframe=True
                    def __bytes__(self):return data
                return [Packet()]
        av=SimpleNamespace(open=lambda *a,**k:None,CodecContext=SimpleNamespace(create=lambda *_:Encoder()))
        class Capture:
            def __enter__(self):return self
            def __exit__(self,*_):pass
            def decode(self,**_):
                clock.now=1.04
                yield SimpleNamespace()
        env={'ALTNET_AIR_TRACE':'1','ALTNET_AIR_CAMERA_TRACE':'1'} if enabled else {}
        with patch.dict(os.environ,env,clear=True),patch.dict(sys.modules,{'av':av}), \
             patch('runpy.run_path',return_value={'get_trace':lambda _:trace}), \
             patch.object(module,'open_capture',return_value=Capture()), \
             patch.object(module,'render_devices',return_value=iter(())), \
             patch.object(module,'capture_graph',return_value=SimpleNamespace(push=lambda _:None,pull=lambda:SimpleNamespace())), \
             patch.object(module.sys,'stdin',SimpleNamespace(fileno=lambda:0)), \
             patch.object(module.sys,'stdout',SimpleNamespace(buffer=out)), \
             patch.object(module.select,'select',return_value=([],[],[])), \
             patch.object(module,'time',SimpleNamespace(monotonic=lambda:clock.now)), \
             patch.object(diag,'time',SimpleNamespace(monotonic_ns=lambda:round(clock.now*1e9))):
            module.worker([[1280,720,30],'video4linux2','fixture',{},98304,
                tracks.spatial_modes('720p30',3,'camera'),False,False,False,3])
        return out.getvalue(),arena
    def test_actual_worker_bytes_equal_and_encode_delay_not_misattributed_to_pipe(self):
        raw,_=self.frame(False);observed,arena=self.frame(True)
        self.assertEqual(raw,observed)
        rows=arena.report()['rows']
        self.assertEqual([r[1] for r in rows],[1,2,3,4])
        self.assertEqual(analyse.local_spans(rows,2,3,1,by_pts=True)['samples'][0]['durationNs'],90_000_000)
        self.assertEqual(analyse.local_spans(rows,3,4,1)['samples'][0]['durationNs'],0)
        self.assertEqual(capture.RECORD.unpack(raw[:capture.RECORD.size])[1],40)


@unittest.skipUnless(sys.platform=='linux','Actual Linux private directory/pidfd validation requires Linux CI')
class LinuxGuards(unittest.TestCase):
    def test_only_opted_in_camera_transport_has_room_for_long_audio_observation(self):
        for role, flag, expected in (('transport','1',32768), ('transport','0',8192),
                                     ('player','1',8192), ('capture','1',8192)):
            with self.subTest(role=role, flag=flag), tempfile.TemporaryDirectory() as name, \
                    patch.dict(os.environ, {'ALTNET_AIR_CAMERA_TRACE':flag}):
                trace = diag.AudioTrace(role, name)
                try:
                    self.assertEqual(trace.event_limit, expected)
                    for _ in range(9000):
                        trace.point('loop', force=True)
                    self.assertEqual(len(trace.events), min(9000, expected))
                    self.assertEqual(trace.dropped, max(0, 9000 - expected))
                finally:
                    self.close(trace)

    def make(self,root):
        return diag.AudioTrace('capture',str(root))
    def close(self,t):
        if signal.getsignal(signal.SIGUSR2)==t._signal:signal.signal(signal.SIGUSR2,t.old_signal)
        os.close(t.fd)
    def test_private_guard_and_signal_ownership(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name);root.chmod(0o755)
            with self.assertRaises(ValueError):self.make(root)
            root.chmod(0o700)
            before=signal.getsignal(signal.SIGUSR2)
            handler=lambda *_:None
            signal.signal(signal.SIGUSR2,handler)
            try:
                with self.assertRaises(ValueError):self.make(root)
                self.assertIs(signal.getsignal(signal.SIGUSR2),handler)
            finally:signal.signal(signal.SIGUSR2,before)
    def test_deferred_checkpoint_actual_json_and_signal_restore(self):
        with tempfile.TemporaryDirectory() as name,patch.dict(os.environ,{'ALTNET_AIR_CAMERA_TRACE':'1'}):
            root=Path(name);root.chmod(0o700);t=self.make(root)
            try:
                t.camera.point('encodeEnd',t.camera.stream('x',3),33,100)
                t._signal()
                self.assertFalse(list(root.glob('*.0001.json')))
                t.poll()
                self.assertEqual(t.camera.used,1)
                data=collector.inventory(t.fd)
                report=next(v for k,v in data.items() if k.endswith('.0001.json'))
                self.assertEqual(report['cameraTimeline']['rows'][0][3:5],[33,100])
                self.assertTrue(report['cameraTimeline']['complete'])
                self.assertEqual(t.checkpoints[-1][3],1)
            finally:self.close(t)
    def test_failed_write_retains_camera_and_does_not_claim_confirmation(self):
        with tempfile.TemporaryDirectory() as name,patch.dict(os.environ,{'ALTNET_AIR_CAMERA_TRACE':'1'}):
            root=Path(name);root.chmod(0o700);t=self.make(root)
            try:
                t.camera.point('encodeEnd',t.camera.stream('x',3),33,100)
                with patch.object(t,'_write',side_effect=OSError):t._signal();t.poll()
                self.assertEqual(t.camera.used,1);self.assertEqual(t.checkpoints[-1][3],0)
            finally:self.close(t)
    def test_dead_capture_ready_is_retained_and_collection_is_incomplete(self):
        with tempfile.TemporaryDirectory() as name,patch.dict(os.environ,{'ALTNET_AIR_CAMERA_TRACE':'1'}):
            parent=Path(name);parent.chmod(0o700)
            source=parent/'source';source.mkdir(mode=0o700)
            t=self.make(source);self.close(t)
            with patch.object(collector,'process_matches',side_effect=ProcessLookupError), \
                 patch.object(collector.signal,'pidfd_send_signal') as sent:
                result=collector.collect(source,parent/'output')
            sent.assert_not_called()
            self.assertFalse(result['complete'])
            self.assertEqual(result['processes'][0]['state'],'exited-unflushed-tail')
            self.assertTrue(result['processes'][0]['incompleteTail'])
            self.assertEqual(len(list((parent/'output').glob('*.ready.json'))),1)


if __name__=='__main__':
    if '--require-linux' in sys.argv:
        sys.argv.remove('--require-linux')
        if sys.platform!='linux':raise SystemExit('Linux evidence required')
    unittest.main()
