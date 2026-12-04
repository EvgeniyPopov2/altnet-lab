"""Pure regressions exercising exact negotiation plus removable QA observations."""
import ast
import asyncio
import copy
import errno
import hashlib
import json
import os
from pathlib import Path
import runpy
import ssl
import types
import unittest
from unittest import mock

HERE=Path(__file__).resolve().parent
BASELINE=HERE.parent/'browser/tor-browser/linux'
if not BASELINE.is_dir():BASELINE=HERE.parents[1]/'baseline'
FIXTURE=HERE/'fixtures/camera-startup'
OUTPUTS={n:(FIXTURE/n).read_bytes() for n in ('air_tracks.py','contact_air.py','air_audio_trace.py')}

def load(name='air_tracks.py'):
    ns={'__file__':str(BASELINE/name),'__name__':'_startup_test'}
    with mock.patch('runpy.run_path',return_value={}):
        exec(compile(OUTPUTS[name],str(HERE/name),'exec'),ns)
    return ns

def normalized(data):
    source=data.decode().split('# BEGIN QA STARTUP OBSERVER')[0]
    class Remove(ast.NodeTransformer):
        def visit_Assign(self,n):
            if len(n.targets)==1 and isinstance(n.targets[0],ast.Name) and n.targets[0].id=='CAMERA_DURATION_NS' and isinstance(n.value,ast.Constant) and n.value.value==420_000_000_000:
                n.value=ast.Constant(value=240_000_000_000)
            return self.generic_visit(n)
        def visit_Await(self,n):
            n=self.generic_visit(n)
            call=n.value
            if isinstance(call,ast.Call) and (
                isinstance(call.func,ast.Name) and call.func.id=='_qa_observe_await' or
                isinstance(call.func,ast.Subscript) and isinstance(call.func.value,ast.Name)
                and call.func.value.id=='track_module' and isinstance(call.func.slice,ast.Constant)
                and call.func.slice.value=='_qa_observe_await'):
                assert len(call.args)==2 and not call.keywords
                n.value=call.args[1]
            return n
        def visit_Expr(self,n):
            c=n.value
            if isinstance(c,ast.Call) and isinstance(c.func,ast.Subscript) and isinstance(c.func.value,ast.Name) and c.func.value.id=='track_module' and isinstance(c.func.slice,ast.Constant) and c.func.slice.value in ('_qa_startup_init','_qa_startup_arm','_qa_point'):
                return None
            return self.generic_visit(n)
    return ast.dump(Remove().visit(ast.parse(source)),include_attributes=False)

class Source(unittest.TestCase):
    def test_exact_native_ast_after_removing_only_hooks(self):
        pins=json.loads((FIXTURE/'source.json').read_bytes())
        for name,output in OUTPUTS.items():
            with self.subTest(name=name):
                old=(BASELINE/name).read_bytes()
                self.assertEqual(hashlib.sha256(old).hexdigest(),pins['files'][name])
                self.assertEqual(normalized(output),ast.dump(ast.parse(old),include_attributes=False))
                ast.parse(output,feature_version=(3,10))

    def test_scope_guard_detects_changed_timeout_protocol_and_begin(self):
        old=normalized((BASELINE/'air_tracks.py').read_bytes())
        for a,b in [(b'reader.read(1),8',b'reader.read(1),80'),(b'"trackFormats":1',b'"trackFormats":2'),(b'def begin(',b'def begin_changed(')]:
            self.assertTrue(a in OUTPUTS['air_tracks.py'],repr(a))
            self.assertNotEqual(normalized(OUTPUTS['air_tracks.py'].replace(a,b,1)),old)

    def test_initialization_precedes_lobby_session_and_tasks(self):
        t=ast.parse(OUTPUTS['contact_air.py'])
        f=next(n for n in t.body if getattr(n,'name',None)=='serve')
        first=ast.unparse(f.body[0])
        self.assertIn("_qa_startup_init",first)
        self.assertEqual(ast.unparse(f.body[1]),'lobby = Lobby(voice)')

class Observer(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ns=load();self.p=self.ns['_QaStartupProbe']();self.ns['_qa_probe']=self.p
    async def test_result_identity_and_nested_parent_are_preserved(self):
        result=object()
        async def inner():return result
        async def outer():return await self.ns['_qa_observe_await'](17,inner())
        self.assertIs(await self.ns['_qa_observe_await'](16,outer()),result)
        rows=self.p.rows
        self.assertEqual([(r[3],r[4]) for r in rows],[(16,0),(17,0),(17,1),(16,1)])
        self.assertEqual(rows[1][2],rows[0][1]);self.assertEqual(rows[2][2],rows[0][1])
        self.assertEqual(self.ns['_qa_parent'].get(),0)
    async def test_exact_exception_errno_cause_no_raw_message(self):
        secret='PRIVATE-HOST-KEY-ADDRESS'
        cause=ConnectionRefusedError(111,secret)
        error=RuntimeError(secret);error.__cause__=cause
        async def fail():raise error
        with self.assertRaises(RuntimeError) as caught:await self.ns['_qa_observe_await'](1,fail())
        self.assertIs(caught.exception,error)
        row=self.p.rows[-1];self.assertEqual(row[6:10],[10,0,3,111])
        self.assertNotIn(secret,json.dumps(self.p.report()))
    async def test_cancellation_keeps_original_cleanup_and_exception(self):
        entered=asyncio.Event();cleanup=asyncio.Event()
        async def wait():
            try:entered.set();await asyncio.Event().wait()
            finally:await asyncio.sleep(0);cleanup.set()
        task=asyncio.create_task(self.ns['_qa_observe_await'](17,wait()))
        await entered.wait();task.cancel()
        with self.assertRaises(asyncio.CancelledError):await task
        self.assertTrue(cleanup.is_set());self.assertEqual(self.p.rows[-1][6],7)
    async def test_quota_and_expiry_do_not_interrupt_native_await(self):
        self.p.LIMIT=2
        async def value():return b'C'
        for _ in range(5):self.assertEqual(await self.ns['_qa_observe_await'](12,value()),b'C')
        self.assertEqual(len(self.p.rows),2);self.assertEqual(self.p.dropped,8)
        self.p.origin-=self.p.DURATION+1
        self.assertEqual(await self.ns['_qa_observe_await'](12,value()),b'C')
        self.assertEqual(self.p.expired,2)
    async def test_disabled_has_no_rows_and_no_tasks_created(self):
        self.ns['_qa_probe']=None
        async def value():return 7
        with mock.patch('asyncio.create_task',side_effect=AssertionError('observer scheduled work')):
            self.assertEqual(await self.ns['_qa_observe_await'](1,value()),7)
        self.assertEqual(self.p.rows,[])

class Initialization(unittest.TestCase):
    def test_actual_lobby_endpoint_stays_ram_and_start_arms_before_join(self):
        ns=load();trace=types.SimpleNamespace(_write=lambda name,value:None)
        voice=types.SimpleNamespace(_AUDIO_TRACE=None,
            RoomChannels=types.SimpleNamespace(protocols=lambda *a:['fixture']))
        def require(value,*args):
            if not value:raise ValueError('invalid fixture')
        tree=ast.parse(OUTPUTS['contact_air.py'])
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Lobby')
        context={'track_module':ns,'require':require,'member':lambda v:(v,b'certificate'),
            'tls':lambda *a:types.SimpleNamespace(set_alpn_protocols=lambda x:None),
            'base64':__import__('base64'),'MEDIA_PORT':17911}
        exec(compile(ast.Module(body=[cls],type_ignores=[]),'actual-Lobby','exec'),context)
        lobby=context['Lobby'].__new__(context['Lobby'])
        one={'id':'one','device':'device-one','address':'200::1','certificate':'YQ==','name':'one'}
        two={'id':'two','device':'device-two','address':'200::2','certificate':'Yg==','name':'two'}
        lobby.me=one;lobby.voice=voice;lobby.room=None;lobby.roster=[];lobby.links=None
        lobby.interface='fixture';lobby.endpoint={'address':'200::1'};lobby.pair=None
        lobby.expire=lambda:None;lobby.address=lambda device:{'device':device}
        joins=[]
        def join(value):
            self.assertIs(voice._AUDIO_TRACE,trace,'trace must be armed before media tasks can start')
            self.assertTrue(ns['_qa_probe'].early_audio_trace);joins.append(value)
        lobby.session=types.SimpleNamespace(join=join)
        create=mock.Mock(return_value=trace)
        with mock.patch.dict(os.environ,{'ALTNET_AIR_TRACE':'1','ALTNET_AIR_STARTUP_TRACE':'1'}),mock.patch('runpy.run_path',return_value={'get_trace':create}):
            ns['_qa_startup_init'](voice)
            self.assertEqual(asyncio.run(lobby.command('airEndpoint',{'device':'only-endpoint'})),{'device':'only-endpoint'})
            create.assert_not_called();self.assertIsNone(voice._AUDIO_TRACE)
            lobby.start('a'*32,[one,two],'one')
        self.assertEqual(joins,[False]);create.assert_called_once_with('transport')

    def test_single_early_trace_checkpoint_augmentation_only(self):
        ns=load();writes=[]
        trace=types.SimpleNamespace(_write=lambda name,value:writes.append((name,value)))
        voice=types.SimpleNamespace(_AUDIO_TRACE=None)
        create=mock.Mock(return_value=trace)
        with mock.patch.dict(os.environ,{'ALTNET_AIR_TRACE':'1','ALTNET_AIR_STARTUP_TRACE':'1'}),mock.patch('runpy.run_path',return_value={'get_trace':create}):
            ns['_qa_startup_init'](voice);ns['_qa_startup_init'](voice)
            create.assert_not_called();self.assertIsNone(voice._AUDIO_TRACE)
            ns['_qa_point'](23,1)
            first_origin=ns['_qa_probe'].origin
            ns['_qa_startup_arm'](voice);ns['_qa_startup_arm'](voice)
            self.assertEqual(ns['_qa_probe'].origin,first_origin)
        create.assert_called_once_with('transport');self.assertIs(voice._AUDIO_TRACE,trace)
        old={'schema':'altnet-audio-trace-v1','role':'transport','events':[[1,2]]}
        trace._write('checkpoint',old);self.assertNotIn('startupProbe',old)
        self.assertEqual({k:v for k,v in writes[0][1].items() if k!='startupProbe'},old)
        other={'schema':'unrelated','role':'transport'};trace._write('ready',other)
        self.assertIs(writes[1][1],other)
        self.assertTrue(writes[0][1]['startupProbe']['earlyAudioTraceInitialized'])
        self.assertEqual(len(writes[0][1]['startupProbe']['rows']),1)
    def test_optin_and_owned_trace_required(self):
        ns=load();voice=types.SimpleNamespace(_AUDIO_TRACE=None)
        with mock.patch.dict(os.environ,{},clear=True):ns['_qa_startup_init'](voice)
        self.assertIsNone(ns['_qa_probe'])
        with mock.patch.dict(os.environ,{'ALTNET_AIR_STARTUP_TRACE':'1'},clear=True):
            with self.assertRaises(RuntimeError):ns['_qa_startup_init'](voice)

class Negotiation(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ns=load();self.ns['_qa_probe']=self.ns['_QaStartupProbe']()
        self.peer={'id':'peer'};self.member=object();self.writer=types.SimpleNamespace(close=mock.Mock())
        self.lobby=types.SimpleNamespace(room='room',roster=[self.peer],me={'id':'me'},session=types.SimpleNamespace(phase='connected'),known={'peer':(self.peer,b'pin')})
        self.t=self.ns['Tracks'].__new__(self.ns['Tracks']);self.t.lobby=self.lobby
        self.t.member=lambda who:self.member
        self.packets=[]
        async def write(writer,packet):self.packets.append(packet)
        self.t.write_packet=write
    async def _reply(self,data):
        reader=asyncio.StreamReader()
        async def stream(peer,pin):
            for byte in data:reader.feed_data(bytes([byte]));await asyncio.sleep(0)
            reader.feed_eof();return reader,self.writer
        self.lobby.signal_stream=stream
        return await self.t.agreed_mode('camera','720p30',['720p30'],True,True)
    async def test_actual_fragmented_camera_capability_and_old_peer(self):
        self.assertEqual(await self._reply(b'\x01SRPZTMC'),('720p30',4))
        self.assertEqual(self.packets,[{'room':'room','trackFormats':1}])
        self.assertEqual(await self._reply(b'\x01SRPZTM'),('720p30',3))
        self.assertEqual(self.writer.close.call_count,2)
        rows=self.ns['_qa_probe'].rows
        self.assertIn((12,1,1),[(r[3],r[4],r[10]) for r in rows])
        self.assertIn((12,1,0),[(r[3],r[4],r[10]) for r in rows])
    async def test_actual_connect_failure_preserves_cause_and_bounded_retry(self):
        calls=[];error=ConnectionRefusedError(111,'private address')
        async def stream(peer,pin):calls.append(1);raise error
        self.lobby.signal_stream=stream
        with self.assertRaises(self.ns['TrackTransient']) as caught:
            await self.t.agreed_mode('camera','720p30',['720p30'],True,True)
        self.assertIs(caught.exception.__cause__,error);self.assertEqual(len(calls),2)
        rows=self.ns['_qa_probe'].rows
        self.assertEqual(sum(r[3]==15 and r[4]==2 and r[6]==3 for r in rows),2)
        self.assertEqual(rows[-1][8:10],[3,111])
    async def test_real_mask_eof_keeps_existing_all_formats_fallback(self):
        self.assertEqual(await self._reply(b''),('720p30',1))
        self.assertEqual(self.writer.close.call_count,1)



Q=runpy.run_path(str(HERE/"external-air-startup.py"))
O=load()

class Wait(unittest.TestCase):
    def run_case(self, state):
        now=[0.];calls=[]
        def ui(op,**kw):
            calls.append((op,kw))
            if op=='hd_camera':return True
            self.assertEqual(op,'duplex_startup_state');return state(now[0])
        def sleep(n):now[0]+=n
        try:report=Q['start'](ui,lambda:now[0],sleep)
        except Q['StartupFailure'] as e:report=e.report
        self.assertEqual(sum(op=='hd_camera' for op,kw in calls),1)
        self.assertFalse(any(op in ('airTrackPoll','airTrackOpen') for op,kw in calls))
        return report
    def base(self,**kw):
        return dict(visible=True,stagePresent=True,encoderReady=False,startButtons=0,
            stopButtons=1,cancelButtons=0,screenButtons=0,remainingSeconds=None,alert=0,**kw)
    def test_first_failure_at_30_then_ready_at_118_without_second_gesture(self):
        def state(t):
            s=self.base()
            if 30<=t<118:s.update(stopButtons=0,cancelButtons=1,remainingSeconds=max(1,int(120-t)))
            if t>=118:s['encoderReady']=True
            return s
        r=self.run_case(state);self.assertEqual(r['outcome'],'encoder-ready');self.assertEqual(r['elapsedSeconds'],118)
        self.assertEqual(r['startGestures'],1)
    def test_native_expiry_not_a_second_open(self):
        def state(t):
            s=self.base()
            if t>=120:s.update(stopButtons=0,startButtons=1,alert=3)
            return s
        r=self.run_case(state);self.assertEqual(r['outcome'],'native-or-panel-error');self.assertEqual(r['elapsedSeconds'],120)
    def test_explicit_cancellation_or_hidden_stops_observing(self):
        for field in ('cancel','hidden'):
            def state(t):
                s=self.base()
                if t>=2:s.update(stopButtons=0,startButtons=1) if field=='cancel' else s.update(visible=False)
                return s
            r=self.run_case(state);self.assertEqual(r['elapsedSeconds'],2)
            self.assertIn(r['outcome'],('consent-ended','revoked-or-wrong-panel'))
    def test_stuck_countdown_does_not_expand_outer_bound(self):
        def state(t):
            s=self.base();s.update(stopButtons=0,cancelButtons=1,remainingSeconds=90);return s
        r=self.run_case(state);self.assertEqual(r['outcome'],'bounded-observation-timeout')
        self.assertEqual(r['elapsedSeconds'],180)
    def test_invalid_or_identifying_fields_are_rejected(self):
        for change in ({'remainingSeconds':91},{'alert':'private address'},{'token':'private'}, {'encoderReady':1}):
            def state(t):return {**self.base(),**change}
            r=self.run_case(state);self.assertEqual(r['outcome'],'observation-error')
            self.assertNotIn('private',json.dumps(r))

class Trace(unittest.TestCase):
    def test_eof_or_capability_or_ack_alone_cannot_prove_negotiation(self):
        def proof(mask=1,cap=1,version=4,ack=True,camera_origin=100):
            rows=[[0,1,0,1,0,0,0,0,0,0,-1],
                [1,2,1,5,0,0,0,0,0,0,-1],[2,2,1,5,1,1,0,0,0,0,mask],
                [3,3,1,12,0,0,0,0,0,0,-1],[4,3,1,12,1,1,0,0,0,0,cap],
                [5,1,0,1,1,5,0,0,0,0,version]]
            return Q['negotiation_summary']({'rows':rows,'originNs':100},[[6,26]] if ack else [],camera_origin)['attempts'][0]
        self.assertEqual(proof()['negotiationEvidence'],'v4-offer-and-later-frame-ack')
        for change in ({'mask':-1},{'mask':0},{'cap':0},{'version':1},{'ack':False},{'camera_origin':90}):
            self.assertEqual(proof(**change)['negotiationEvidence'],'legacy-candidate-or-unknown')
    def test_actual_numeric_report_roundtrip_and_negative_controls(self):
        p=O['_QaStartupProbe']();p.early_audio_trace=True;p.point(17,1,0,0)
        p.point(17,1,0,2,100,error=ConnectionRefusedError(111,'secret'))
        v=json.loads(json.dumps(p.report()));through=p.origin+v['rows'][-1][0]
        self.assertIs(Q['startup_trace'](v,through),v)
        for field,value in [('rows',[[0]*11]*2049),('stages',{'1':'secret'}),('originNs',True),('rawOrIdentifyingContent',True)]:
            with self.assertRaises(ValueError):Q['startup_trace']({**v,field:value},through)
        bad=json.loads(json.dumps(v));bad['rows'][0][7]=999999
        with self.assertRaises(ValueError):Q['startup_trace'](bad,through)



import sys
import stat
import io
with mock.patch.dict(sys.modules,{'pwd':types.SimpleNamespace()}):
    M=runpy.run_path(str(HERE/'external-air-startup-mount.py'))['mount'].__globals__

class P:
    data={};mounted={};readonly=True
    def __init__(self,name):self.name=str(name)
    def __truediv__(self,name):return P(self.name+'/'+name)
    def __str__(self):return self.name
    def __eq__(self,other):return isinstance(other,P) and self.name==other.name
    def is_absolute(self):return True
    def resolve(self):return self
    def is_symlink(self):return self.data[self.name].get('symlink',False)
    def lstat(self):return self.data[self.mounted.get(self.name,self.name)]['stat']
    stat=lstat
    def read_bytes(self):return self.data[self.mounted.get(self.name,self.name)]['bytes']
    def read_text(self):
        return '\n'.join('1 0 0:1 / '+str(M['BASE']/n)+' '+('ro' if self.readonly else 'rw')+' - ext4 /x ro' for n in M['ORIGINAL'])

def info(uid,mode,ino=1,links=1):return types.SimpleNamespace(st_mode=mode,st_uid=uid,st_nlink=links,st_size=10,st_ino=ino,st_dev=1,st_mtime_ns=1)

class Mount(unittest.TestCase):
    def setUp(self):
        self.calls=[];P.data={};P.mounted={};P.readonly=True;self.root=P('/owned')
        self.fds={};self.fd=10
        P.data['/owned']={'stat':info(1000,stat.S_IFDIR|0o700)}
        old={};new={}
        for i,n in enumerate(M['ORIGINAL']):
            a=b'base-'+n.encode();b=b'overlay-'+n.encode()
            old[n]=M['hashlib'].sha256(a).hexdigest();new[n]=M['hashlib'].sha256(b).hexdigest()
            P.data['/base/'+n]={'stat':info(0,stat.S_IFREG|0o644,i+10),'bytes':a}
            P.data['/owned/startup-'+n]={'stat':info(1000,stat.S_IFREG|0o400,i+20),'bytes':b}
            P.data['/owned/startup-'+n]['stat'].st_size=len(b)
        def opened(path,flags):
            self.fd+=1;self.fds[self.fd]=path;return self.fd
        def private(root,uid,payloads):
            result={}
            for i,(name,payload) in enumerate(payloads.items()):
                p=P('/private/'+name);P.data[str(p)]={'stat':info(0,stat.S_IFREG|0o444,i+50,1),'bytes':payload}
                result[name]=p
            return result
        def run(argv,**kw):
            self.calls.append(argv)
            if argv[:2]==['mount','--bind']:P.mounted[argv[3]]=argv[2]
        self.stack=mock.patch.dict(M['mount'].__globals__,Path=P,BASE=P('/base'),ORIGINAL=old,OVERLAY=new,
            subprocess=types.SimpleNamespace(run=run),private_sources=private,os=types.SimpleNamespace(geteuid=lambda:0,
                O_RDONLY=0,O_NOFOLLOW=1,O_NONBLOCK=2,open=opened,close=lambda fd:None,
                fstat=lambda fd:self.fds[fd].stat(),fdopen=lambda fd,*a,**kw:io.BytesIO(self.fds[fd].read_bytes()),
                readlink=lambda p:'private' if p.startswith('/proc/self/') else 'host'))
        self.stack.start();self.addCleanup(self.stack.stop)
    def test_exact_three_readonly_bindings_after_all_hash_checks(self):
        r=M['mount'](self.root,1000)
        self.assertTrue(r['readOnly']);self.assertTrue(r['diagnosticOnly']);self.assertEqual(len(self.calls),6)
        self.assertEqual(self.calls[0][:2],['mount','--bind'])
        self.assertEqual(self.calls[0][3],'/base/air_tracks.py')
        self.assertEqual(self.calls[1],['mount','-o','remount,bind,ro','/base/air_tracks.py'])
        self.assertTrue(r['rootOwnedPrivateTmpfs'])
    def test_existing_root_owned_rollback_hardlink_is_allowed(self):
        P.data['/base/contact_air.py']['stat'].st_nlink=2
        self.assertTrue(M['mount'](self.root,1000)['readOnly'])
    def test_wrong_second_source_cannot_mount_first(self):
        P.data['/owned/startup-contact_air.py']['bytes']=b'foreign'
        with self.assertRaises(ValueError):M['mount'](self.root,1000)
        self.assertEqual(self.calls,[])
    def test_global_namespace_and_invalid_uid_do_not_mutate(self):
        for uid in (0,True,999):
            with self.assertRaises(ValueError):M['mount'](self.root,uid)
        with mock.patch.object(M['os'],'readlink',return_value='same'):
            with self.assertRaises(ValueError):M['mount'](self.root,1000)
        self.assertEqual(self.calls,[])
    def test_foreign_writable_symlink_or_hardlink_rejected(self):
        target=P.data['/owned/startup-contact_air.py'];original=target['stat']
        for bad in (info(0,stat.S_IFREG|0o400),info(1000,stat.S_IFREG|0o600),info(1000,stat.S_IFREG|0o400,links=2)):
            target['stat']=bad
            with self.assertRaises(ValueError):M['mount'](self.root,1000)
        target['stat']=original;target['symlink']=True
        with self.assertRaises(ValueError):M['mount'](self.root,1000)
        self.assertEqual(self.calls,[])
    def test_successful_mount_command_without_readonly_readback_is_failure(self):
        P.readonly=False
        with self.assertRaises(ValueError):M['mount'](self.root,1000)
        self.assertEqual(len(self.calls),2)



import contextlib
import os
def preserve_flag():
    tree=ast.parse((HERE/'external-air-startup-mount.py').read_bytes())
    fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='runner')
    found=[n.value for n in ast.walk(fn) if isinstance(n,ast.Constant) and isinstance(n.value,str) and n.value.startswith('--preserve-env=')]
    assert len(found)==1
    return found[0]
def load_guard():
    path=HERE/'external-air-av.py'
    if not path.exists():path=HERE.parents[1].with_name('air-camera-startup-qa')/'qa-candidate/tests/external-air-av.py'
    tree=ast.parse(path.read_bytes());fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='bandwidth_control')
    calls=[]
    scope=dict(contextmanager=contextlib.contextmanager,ExitStack=contextlib.ExitStack,os=os,
        overlay_interface=lambda:'owned-test-only',subprocess=types.SimpleNamespace(run=lambda argv,**kw:calls.append(argv)))
    exec(compile(ast.Module(body=[fn],type_ignores=[]),str(path),'exec'),scope)
    return scope['bandwidth_control'],calls
class Environment(unittest.TestCase):
    def test_exact_old_filter_reproduces_early_failure_before_tc(self):
        guard,calls=load_guard()
        with mock.patch.dict(os.environ,{},clear=True):
            with self.assertRaisesRegex(RuntimeError,'Bandwidth test requires a GitHub-hosted runner'):
                with guard():pass
        self.assertEqual(calls,[])
    def test_actual_runner_allowlist_retains_required_markers_and_no_general_environment(self):
        flag=preserve_flag();keys=set(flag.split('=',1)[1].split(','))
        self.assertEqual(keys,{'QA_TRANSFER','ALTNET_QA_RESULT','GITHUB_ACTIONS','RUNNER_ENVIRONMENT','RUNNER_TEMP'})
        source={'GITHUB_ACTIONS':'true','RUNNER_ENVIRONMENT':'github-hosted','RUNNER_TEMP':'/tmp/owned-fixture','UNRELATED_PRIVATE':'must-not-pass'}
        filtered={k:v for k,v in source.items() if k in keys}
        self.assertNotIn('UNRELATED_PRIVATE',filtered)
        guard,calls=load_guard()
        with mock.patch.dict(os.environ,filtered,clear=True):
            with guard() as limit:self.assertTrue(callable(limit))
        self.assertTrue(any('qdisc' in command for command in calls))
        self.assertTrue(any('del' in command for command in calls))
    def test_wrong_host_markers_still_fail_unchanged_gate(self):
        for value in ({'GITHUB_ACTIONS':'false','RUNNER_ENVIRONMENT':'github-hosted'},
                      {'GITHUB_ACTIONS':'true','RUNNER_ENVIRONMENT':'self-hosted'}):
            guard,calls=load_guard()
            with mock.patch.dict(os.environ,value,clear=True),self.assertRaises(RuntimeError):
                with guard():pass
            self.assertEqual(calls,[])
    @unittest.skipUnless(os.name=='posix' and os.environ.get('GITHUB_ACTIONS')=='true','Actual hosted sudo/runuser environment proof')
    def test_real_hosted_sudo_runuser_preserves_three_markers(self):
        import json,pwd,subprocess
        user=pwd.getpwuid(os.getuid()).pw_name
        names=('GITHUB_ACTIONS','RUNNER_ENVIRONMENT','RUNNER_TEMP')
        expected={k:os.environ[k] for k in names}
        self.assertEqual(expected['RUNNER_ENVIRONMENT'],'github-hosted')
        child='import json,os; print(json.dumps({k:os.environ.get(k) for k in '+repr(names)+'}))'
        actual=[]
        for flag in ('--preserve-env=QA_TRANSFER,ALTNET_QA_RESULT',preserve_flag()):
            data=subprocess.check_output(['sudo','-n',flag,'/usr/sbin/runuser','-u',user,'--',
                '/usr/bin/python3','-IB','-c',child],timeout=15)
            actual.append(json.loads(data))
        self.assertEqual(actual[0],dict.fromkeys(names))
        self.assertEqual(actual[1],expected)
if __name__=='__main__':unittest.main()
