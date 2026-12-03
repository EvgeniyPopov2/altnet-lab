"""Actual sender pacing guards; no native, network or VM execution."""
import ast
import asyncio
import copy
import hashlib
import os
from pathlib import Path
import socket
import struct
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
TREE=ast.parse((HERE/'air_tracks_candidate.py').read_bytes())
CLASS=next(n for n in TREE.body if isinstance(n,ast.ClassDef) and n.name=='CameraDeliveryPacer')
env={'time':time,'camera_delivery_sample':lambda *a:None}
exec(compile(ast.Module(body=[CLASS],type_ignores=[]),'<actual CameraDeliveryPacer>','exec'),env)
Pacer=env['CameraDeliveryPacer']


def normalize(tree):
    tree=copy.deepcopy(tree)
    tree.body=[n for n in tree.body if not (isinstance(n,(ast.ClassDef,ast.FunctionDef)) and n.name in ('CameraDeliveryPacer','camera_delivery_sample'))]
    exact=('camera_pacer = CameraDeliveryPacer(writer,handshake_rtt) if desc["source"] == "camera" else None',
        'camera_deadline = time.monotonic()+12.', 'camera_chunk=4096',
        '''if camera_pacer is not None:
    if time.monotonic()>=camera_deadline:raise asyncio.TimeoutError()
    camera_chunk,camera_delay=camera_pacer.allowance(len(data)-at,len(header),time.monotonic())
    if camera_delay>0:
        await asyncio.sleep(min(.05,camera_delay))
        continue''',
        'if camera_pacer is not None:camera_pacer.consumed(len(header)+len(chunk))')
    keys={ast.dump(ast.parse(s).body[0]) for s in exact}
    changed=ast.dump(ast.parse('chunk = data[at:at+min(camera_chunk,1024 if paced else 4096)]').body[0])
    class Strip(ast.NodeTransformer):
        def generic_visit(self,node):
            if isinstance(node,ast.stmt) and ast.dump(node) in keys:return None
            if isinstance(node,ast.Assign) and ast.dump(node)==changed:
                return ast.copy_location(ast.parse('chunk = data[at:at+(1024 if paced else 4096)]').body[0],node)
            return super().generic_visit(node)
    return Strip().visit(tree)


class DeliveryPolicy(unittest.TestCase):
    def test_exact_owned_linux_sample_offsets_and_separate_buffers(self):
        fn=next(n for n in TREE.body if isinstance(n,ast.FunctionDef) and n.name=='camera_delivery_sample')
        ns={'struct':struct};exec(compile(ast.Module(body=[fn],type_ignores=[]),'<actual sample>','exec'),ns)
        raw=bytearray(232);struct.pack_into('=Q',raw,120,123456);struct.pack_into('=I',raw,68,25000);struct.pack_into('=I',raw,100,2)
        sock=SimpleNamespace(getsockopt=lambda *a:bytes(raw),fileno=lambda:42)
        underlying=SimpleNamespace(get_extra_info=lambda key:sock,get_write_buffer_size=lambda:400)
        proto=SimpleNamespace(_transport=underlying,_write_buffer_size=200,_sslpipe=SimpleNamespace(_outgoing=SimpleNamespace(pending=300)))
        w=SimpleNamespace(get_extra_info=lambda key:sock,transport=SimpleNamespace(_ssl_protocol=proto,get_write_buffer_size=lambda:999999))
        def ioctl(fd,code,buf,mutate):
            self.assertEqual((fd,code,mutate),(42,0x5411,True));buf[0]=100
        with patch.dict(sys.modules,{'fcntl':SimpleNamespace(ioctl=ioctl)}),patch.object(socket,'TCP_INFO',11,create=True):
            self.assertEqual(ns['camera_delivery_sample'](w),(sock,123456,.025,2,1000))
            self.assertIsNone(ns['camera_delivery_sample'](w,object()))
            struct.pack_into('=Q',raw,120,2**64-1)
            self.assertIsNone(ns['camera_delivery_sample'](w))
            raw.clear();self.assertIsNone(ns['camera_delivery_sample'](w))
    def fixture(self):
        sock=object();state=[0.,0,.01,0,0]
        def sample(writer,expected=None):
            self.assertTrue(expected is None or expected is sock)
            return sock,state[1],state[2],state[3],state[4]
        return Pacer(object(),.01,clock=lambda:state[0],sample=sample),state
    def test_initial_burst_and_duplicate_ack_do_not_mint_credit(self):
        p,s=self.fixture();n,delay=p.allowance(100000,8,0)
        self.assertEqual((n,delay),(1024,0));p.consumed(1032)
        n,delay=p.allowance(100000,0,0);self.assertGreater(delay,0)
        rate=p.rate
        for i in range(1,21):p.allowance(100000,0,i*.005)
        self.assertEqual(p.rate,rate)
    def test_only_fresh_delivery_can_grow_rate(self):
        p,s=self.fixture();old=p.rate;s[1]=10000;p.allowance(100000,0,.1)
        self.assertGreater(p.rate,old);self.assertLessEqual(p.rate,old*2)
        p,s=self.fixture();s[1]=100;p.allowance(100000,0,.1)
        self.assertEqual(p.rate,2048/.05) # App-limited tiny ACK cannot imply more capacity.
    def test_actual_queue_or_rtt_or_retrans_reduces_estimate(self):
        for at,value in ((2,.3),(3,1),(4,50000)):
            p,s=self.fixture();s[1]=1000;s[at]=value;p.allowance(100000,0,.1)
            self.assertLess(p.rate,40000);self.assertLessEqual(p.tokens,2048)
    def test_expired_delivery_stops_old_high_rate(self):
        p,s=self.fixture();p.rate=1000000.;p.tokens=16000
        p.allowance(100000,0,.3)
        self.assertEqual(p.rate,2048);self.assertLessEqual(p.tokens,2048)
    def test_counter_reset_or_identity_loss_cannot_mint_speed(self):
        p,s=self.fixture();s[1]=1000;p.allowance(100000,0,.1);s[1]=999
        with self.assertRaises(ValueError):p.allowance(100000,0,.2)
        p,s=self.fixture();p.sample=lambda *a:None
        with self.assertRaises(ValueError):p.allowance(100000,0,.01)
    def test_chunk_charge_fits_bucket_at_growth_boundary(self):
        for rate in (204800,207999,208000,1000000):
            p,s=self.fixture();p.rate=rate;p.tokens=max(2048,min(16384,rate*.02))
            n,delay=p.allowance(100000,8,0)
            self.assertEqual(delay,0);self.assertLessEqual(n+8+32,p.tokens)
    def test_unsupported_initial_socket_keeps_original_path(self):
        p=Pacer(object(),.01,clock=lambda:0,sample=lambda *a:None)
        self.assertFalse(p.enabled);self.assertEqual(p.allowance(9000,8,0),(4096,0))
    def test_scope_keeps_other_scheduling_mutation_visible(self):
        bad=copy.deepcopy(TREE)
        node=next(n for n in ast.walk(bad) if isinstance(n,ast.Constant) and n.value==.01)
        node.value=.011
        self.assertNotEqual(ast.dump(normalize(bad)),ast.dump(normalize(TREE)))


class ActualLoop(unittest.IsolatedAsyncioTestCase):
    async def execute(self,source='camera',action='ready',expired=False):
        loop=next(n for n in ast.walk(TREE) if isinstance(n,ast.While) and ast.unparse(n.test)=='at < len(data)')
        body=ast.parse('at=0\nheader=b"head"\nwaited=0.\nnext_write=0.').body+[copy.deepcopy(loop)]
        fn=ast.AsyncFunctionDef(name='actual',args=ast.arguments(posonlyargs=[],args=[],kwonlyargs=[],kw_defaults=[],defaults=[]),body=body,decorator_list=[])
        module=ast.fix_missing_locations(ast.Module(body=[fn],type_ignores=[]))
        events=[];written=[];state={'queue':0,'active':True,'wait':action!='ready'}
        async def sleep(value):
            if value==.05:
                events.append('deliveryWait');state['wait']=False
                if action=='voice':state['queue']=3
                if action=='cancel':raise asyncio.CancelledError()
                if action=='inactive':state['active']=False
            elif value==.01:events.append('voiceWait');state['queue']=0
            else:raise AssertionError(value)
        async def drain():events.append('drain')
        def write(data):events.append('write');written.append(data)
        def allowance(*args):return 1024,.05 if state['wait'] else 0.
        pacer=SimpleNamespace(allowance=allowance,consumed=lambda n:events.append('consume')) if source=='camera' else None
        env={'asyncio':SimpleNamespace(sleep=sleep,wait_for=asyncio.wait_for,TimeoutError=asyncio.TimeoutError),
             'time':time,'data':b'x'*9000,'stamp':1,'flight':[0,0,1],
             'camera_deadline':time.monotonic()+(-1 if expired else 12),
             'desc':{'source':source},'pace':0,'pace_until':0,'qa_camera':None,'active':lambda:state['active'],
             'member':(None,None,SimpleNamespace(qsize=lambda:state['queue'])),
             'queue':SimpleNamespace(),'writer':SimpleNamespace(write=write,drain=drain),
             'self':SimpleNamespace(stages={'voiceWaitMs':0,'pacedMs':0}),'camera_pacer':pacer}
        exec(compile(module,'<actual Tracks.publish chunk loop>','exec'),env)
        try:await env['actual']()
        except BaseException as e:return events,written,e
        return events,written,None
    async def test_ready_camera_and_unchanged_screen_preserve_exact_framing(self):
        for source in ('camera','screen'):
            e,w,error=await self.execute(source)
            self.assertIsNone(error);self.assertEqual(b''.join(w),b'head'+b'x'*9000)
            if source=='screen':self.assertEqual(len(w),3);self.assertNotIn('consume',e)
    async def test_voice_is_rechecked_after_every_delivery_wait(self):
        e,w,error=await self.execute(action='voice')
        self.assertIsNone(error);self.assertEqual(e[:4],['deliveryWait','voiceWait','consume','write'])
    async def test_cancel_or_changed_consent_never_flushes(self):
        for action in ('cancel','inactive'):
            e,w,error=await self.execute(action=action)
            self.assertEqual(w,[]);self.assertNotIn('consume',e)
            if action=='cancel':self.assertIsInstance(error,asyncio.CancelledError)
    async def test_same_fixed_frame_deadline(self):
        for action in ('ready','wait'):
            e,w,error=await self.execute(action=action,expired=True)
            self.assertIsInstance(error,asyncio.TimeoutError);self.assertEqual(w,[])


class Pure(unittest.TestCase):
    def test_trace_is_stable_before_media_tasks_and_until_cleanup(self):
        tree=ast.parse((HERE/'native.py').read_bytes())
        fn=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='case')
        assignments=[n for n in ast.walk(fn) if isinstance(n,ast.Assign) and any(ast.unparse(t)=='voice._AUDIO_TRACE' for t in n.targets)]
        self.assertEqual(len(assignments),2)
        install=next(n for n in assignments if ast.unparse(n.value)=='Trace()')
        restore=next(n for n in assignments if ast.unparse(n.value)=='old_trace')
        scope=next(n for n in fn.body if isinstance(n,ast.Try))
        self.assertIs(scope.body[0],install);self.assertIs(scope.finalbody[-1],restore)
        self.assertLess(install.lineno,next(n.lineno for n in ast.walk(fn) if isinstance(n,ast.Await) and 'start_server' in ast.unparse(n)))
        self.assertTrue(any('check_media_tasks(named)'==ast.unparse(n) for n in ast.walk(fn) if isinstance(n,ast.Call)))
        expected=ast.dump(ast.parse('helpers + [t for _, t in named]',mode='eval').body)
        self.assertTrue(any(ast.dump(n)==expected for n in ast.walk(fn)))
    def test_journal_preserves_full_counters_and_bounded_prefix(self):
        tree=ast.parse((HERE/'native.py').read_bytes());node=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='MediaJournal')
        env={'time':time};exec(compile(ast.Module(body=[node],type_ignores=[]),'<actual journal>','exec'),env)
        log=env['MediaJournal']()
        for role in (1,3,4,11,13,14):
            for i in range(5000):
                for kind in (1,2,3):log.point(kind,role,i,100,50)
        report=log.report()
        self.assertEqual(len(log.rows),2*4096+4*512);self.assertEqual(report['totalEvents'],90000)
        self.assertEqual(report['summarizedEvents'],90000-(2*4096+4*512));self.assertEqual(report['dropped'],0)
        self.assertTrue(all(r[2:]==[5000,500000,50,250000] for r in report['rows']))
        log.point(99,1);self.assertEqual(log.dropped,1)
        voice=env['MediaJournal']()
        for role in (1,11):
            for i in range(1101):
                for kind in (1,2,3):voice.point(kind,role,i,100,50)
        self.assertEqual(voice.report()['summarizedEvents'],0)
    def test_closed_ssl_readback_uses_original_owned_socket_and_rejects_live_fd(self):
        source=ast.parse((HERE/'native.py').read_bytes())
        fn=next(n for n in source.body if isinstance(n,ast.FunctionDef) and n.name=='owned_sockets_closed')
        env={};exec(compile(ast.Module(body=[fn],type_ignores=[]),'<actual cleanup readback>','exec'),env)
        closed=SimpleNamespace(get_extra_info=lambda key:None)
        with self.assertRaises(AttributeError):closed.get_extra_info('socket').fileno()
        check=env['owned_sockets_closed']
        self.assertTrue(check([closed],[SimpleNamespace(fileno=lambda:-1)]))
        self.assertFalse(check([closed],[SimpleNamespace(fileno=lambda:14)]))
        self.assertFalse(check([closed],[]));self.assertFalse(check([closed],[None]))
        # Ownership is captured at both real writer acquisition sites.
        text=ast.unparse(source)
        self.assertEqual(text.count("raw_sockets.append(writer.get_extra_info('socket'))"),2)

class ActualAudioObservation(unittest.IsolatedAsyncioTestCase):
    def actual_reader(self):
        path=Path(os.environ.get('ALTNET_QA_VOICE_SOURCE',str(HERE.parents[1]/'browser/tor-browser/linux/voice_transport.py')))
        source=path.read_bytes()
        self.assertEqual(hashlib.sha256(source).hexdigest(),'190ecad2237d4cedbc4d3949c3aa62042b72393c73a5eac8b55b44963a4a3dec')
        fn=next(n for n in ast.parse(source).body if isinstance(n,ast.AsyncFunctionDef) and n.name=='read_audio_packet')
        env={'asyncio':asyncio,'time':time,'struct':struct,'MAX_PACKET':1275,'VoiceError':ValueError,'_AUDIO_TRACE':None}
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'<exact86d5 read_audio_packet>','exec'),env)
        return env
    async def probe(self,change_during_read):
        env=self.actual_reader();entered=asyncio.Event();stream=asyncio.StreamReader()
        class Reader:
            async def readexactly(self,n):entered.set();return await stream.readexactly(n)
        trace=SimpleNamespace(flow=lambda value:1,point=lambda *a,**k:None)
        if not change_during_read:env['_AUDIO_TRACE']=trace
        task=asyncio.create_task(env['read_audio_packet'](Reader()))
        await asyncio.wait_for(entered.wait(),1)
        env['_AUDIO_TRACE']=trace;stream.feed_data(b'\x00\x01X')
        return await asyncio.wait_for(task,1)
    async def test_old_mid_read_enable_reproduces_first_header_failure(self):
        with self.assertRaises(UnboundLocalError):await self.probe(True)
    async def test_stable_trace_before_task_delivers_payload(self):
        self.assertEqual(await self.probe(False),b'X')
    async def test_monitor_does_not_hide_receive_exception(self):
        tree=ast.parse((HERE/'native.py').read_bytes())
        nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ('check_media_tasks','media_task_failures')]
        env={};exec(compile(ast.Module(body=nodes,type_ignores=[]),'<actual monitor>','exec'),env)
        async def broken():raise UnboundLocalError('private detail must not be copied')
        task=asyncio.create_task(broken())
        with self.assertRaises(UnboundLocalError):await task
        with self.assertRaises(UnboundLocalError):env['check_media_tasks']([(20,task)])
        rows=env['media_task_failures']([(20,task)])
        self.assertEqual(rows[0]['role'],20);self.assertEqual(rows[0]['errorType'],'UnboundLocalError')
        self.assertEqual(set(rows[0]),{'role','errorType','sourceLine'})


if __name__=='__main__':unittest.main()
