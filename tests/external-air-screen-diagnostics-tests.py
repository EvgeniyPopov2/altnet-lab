"""Только локальные модели: настоящий QA-код, без IPC/X11/curl/ВМ."""
import copy
import io
import json
from pathlib import Path
import runpy
import subprocess
import types
import threading
import unittest
from unittest.mock import Mock, patch

HERE=Path(__file__).resolve().parent
qa=runpy.run_path(str(HERE/'external-air-duplex.py'))
native=runpy.run_path(str(HERE/'external-air-screen-native.py'))
guest=runpy.run_path(str(HERE/'external-air-guest.py'))
mailbox=runpy.run_path(str(HERE/'external-air-mailbox.py'))
scope=qa['runner'].__globals__
ns=native['handle'].__globals__
gs=guest['exchange'].__globals__
SECRET='private-address-invitation-do-not-export'


def diagnostic():
    row={'command':'duplex_screen_select','stage':'inactive-check','passed':False,'cancel':True,'code':'guard-failed'}
    state={'stateReadComplete':True,'stagePresent':True,'nativeInspectionComplete':False,
           'inactiveVerified':False,'captureWorkers':0,'pickerWorkers':0}
    return {'schema':'altnet-screen-start-diagnostic-v1','commands':[{**row,'elapsedMs':1}],
            'firstFailure':{**row,'state':state},'currentState':state}


def abort():
    return {'schema':'altnet-screen-preflight-abort-v1','role':'node1',
            'stage':'screen-start','code':'local-preflight-failed'}


class Clock:
    now=0.
    def monotonic(self):return self.now
    def sleep(self,seconds):self.now+=seconds


class ScreenStartDiagnostics(unittest.TestCase):
    def setUp(self):
        guard=patch.dict(scope,reverse_camera_ready=lambda ui:{'frames':3,'distinct':3,
            'width':256,'height':144,'complete':True,'restored':True})
        guard.start();self.addCleanup(guard.stop)

    def test_actual_begin_screen_keeps_each_failed_stage_before_cleanup(self):
        operations=['cancel','select','stop','stop-readback','reselect']
        for failed in operations:
            with self.subTest(failed=failed):
                calls=[]; report={}; original=RuntimeError(SECRET)
                def ui(op,**data):
                    if op=='duplex_screen_diagnostic':return diagnostic()
                    stage=operations[len(calls)];calls.append(stage)
                    if stage==failed:raise original
                    if stage=='cancel':return {'cancelled':True,'captureInactive':True}
                    if stage in ('select','reselect'):
                        return {'selectedWindowVerified':True,'desktopCapture':False,'requestedFormat':'720p30'}
                    if stage=='stop':return True
                    if stage=='stop-readback':return {'inactiveVerified':True}
                    raise AssertionError(op)
                with self.assertRaises(RuntimeError) as caught:qa['begin_screen'](ui,report)
                self.assertIs(caught.exception,original)
                self.assertEqual(report['screenStart']['stage'],failed)
                self.assertEqual(report['screenStart']['native'],diagnostic())
                self.assertFalse(report['screenStart']['passed'])
                self.assertNotIn(SECRET,json.dumps(report))

    def test_failed_diagnostic_read_does_not_replace_primary_exception(self):
        original=RuntimeError(SECRET); report={}
        def ui(op,**data):
            if op=='duplex_screen_diagnostic':raise OSError('another '+SECRET)
            raise original
        with self.assertRaises(RuntimeError) as caught:qa['begin_screen'](ui,report)
        self.assertIs(caught.exception,original)
        self.assertFalse(report['screenStart']['nativeDiagnosticValid'])
        self.assertNotIn(SECRET,json.dumps(report))

    def test_native_command_records_exact_stage_and_first_state_is_immutable(self):
        panel=types.SimpleNamespace()
        snapshot={'stateReadComplete':True,'nativeInspectionComplete':False,'inactiveVerified':False}
        with patch.dict(ns,own_window=lambda p:{'window':1},state=lambda p:{'inactiveVerified':False},
                        partial_state=lambda p:dict(snapshot)):
            with self.assertRaises(RuntimeError):native['handle'](panel,'duplex_screen_select',{'cancel':True})
        first=copy.deepcopy(panel._screen_first_failure)
        self.assertEqual(first['stage'],'inactive-check')
        self.assertEqual(first['code'],'guard-failed')
        with patch.dict(ns,command_impl=lambda *a:True,partial_state=lambda p:{'inactiveVerified':True}):
            native['handle'](panel,'duplex_screen_stop',{})
            value=native['handle'](panel,'duplex_screen_diagnostic',{})
        self.assertEqual(value['firstFailure'],first)
        self.assertTrue(value['currentState']['inactiveVerified'])
        self.assertEqual(len(value['commands']),2)

    def test_native_log_is_bounded_and_contains_no_exception_text(self):
        panel=types.SimpleNamespace()
        with patch.dict(ns,command_impl=Mock(side_effect=OSError(SECRET)),partial_state=lambda p:{}):
            for _ in range(40):
                with self.assertRaises(OSError):native['handle'](panel,'duplex_screen_stop',{})
        self.assertEqual(len(panel._screen_command_log),32)
        self.assertNotIn(SECRET,json.dumps(panel._screen_command_log))
        self.assertEqual(panel._screen_first_failure['code'],'io-error')

    def test_partial_state_keeps_only_safe_known_booleans_and_counts(self):
        view={'stagePresent':True,'captureWorkers':1,'pickerWorkers':False,'startButtons':SECRET,'argv':SECRET}
        panel=types.SimpleNamespace(b=types.SimpleNamespace(panel=lambda text:{'hasAlert':True,'private':SECRET}))
        with patch.dict(ns,state=lambda p:view):value=native['partial_state'](panel)
        self.assertTrue(value['hasAlert'])
        self.assertEqual(value['captureWorkers'],1)
        self.assertNotIn('pickerWorkers',value)
        self.assertNotIn(SECRET,json.dumps(value))

    def test_private_unknown_remote_diagnostic_is_rejected(self):
        self.assertEqual(qa['safe_screen_diagnostic'](diagnostic()),diagnostic())
        for change in ('field','stage','code','state','count','size'):
            value=diagnostic()
            if change=='field':value['private']=SECRET
            elif change=='stage':value['commands'][0]['stage']=SECRET
            elif change=='code':value['commands'][0]['code']=SECRET
            elif change=='state':value['currentState']['argv']=SECRET
            elif change=='count':value['currentState']['captureWorkers']=True
            else:value['commands']*=33
            with self.subTest(change=change),self.assertRaises(RuntimeError):qa['safe_screen_diagnostic'](value)


class PeerAbortTests(unittest.TestCase):
    def test_first_phase_failure_is_not_published_as_preflight_abort(self):
        report=qa['new_report']('node1')
        report['preflightCompleted']=True
        exchange=Mock()
        qa['publish_preflight_abort'](exchange,report)
        exchange.assert_not_called()
        self.assertNotIn('abortPublishSucceeded',report)

    def test_abort_stops_wait_before_any_ready_slot_or_ui_action(self):
        calls=[]; report={}
        def lookup(name):calls.append(name);return abort()
        with self.assertRaises(qa['PreflightPeerAbort']):qa['preflight_wait'](lookup,'avAckvideo',report)
        self.assertEqual(calls,['avAbortHost'])
        self.assertEqual(report['peerAbort'],abort())

    def test_missing_unknown_and_private_values_are_not_confirmed_abort(self):
        for value in (None,{'qaPeekUnknown':True},{'stage':SECRET},True):
            report={};qa['check_preflight_abort'](lambda slot:value,report)
            self.assertNotIn('peerAbort',report)
            self.assertNotIn(SECRET,json.dumps(report))
        report={};qa['check_preflight_abort'](Mock(side_effect=OSError(SECRET)),report)
        self.assertEqual(report,{'peerAbortChecksUnknown':1})

    def test_transient_unknown_preserves_absolute_deadline_and_can_recover(self):
        for success in (True,False):
            report={};clock=Clock()
            def lookup(slot):
                if slot in ('avAbortHost','avAbortRunner'):return {'qaPeekUnknown':True}
                return True if success and clock.now>=.4 else None
            with patch.dict(scope,time=clock):
                if success:self.assertTrue(qa['preflight_wait'](lookup,'avAckvideo',report,1))
                else:
                    with self.assertRaises(RuntimeError):qa['preflight_wait'](lookup,'avAckvideo',report,1)
            self.assertLess(clock.now,1.5)
            self.assertNotIn('peerAbort',report)

    def test_real_runner_peer_abort_preserves_report_and_runs_cleanup(self):
        report=qa['new_report']('github-ubuntu');events=[]
        def exchange(cfg,name,value=None,**kwargs):
            events.append(('exchange',name,kwargs.get('peek',False)))
            return abort() if name in ('avAbortHost','avAbortRunner') else True
        def prepare(ui):ui('hd_limit');return {}
        def shutdown(ui,data):events.append(('shutdown',));data['mediaCleanup']={'passed':True}
        with patch.dict(scope,dependencies=lambda:({}, {}, {'exchange':exchange}),prepare=prepare,
            shutdown_media=shutdown,persist=lambda d:events.append(('persist',)),trace_checkpoint=lambda *a,**k:None):
            with self.assertRaises(qa['PreflightPeerAbort']):qa['runner'](Mock(),{'duplex_report':report})
        self.assertEqual(events,[('exchange','avAbortHost',True),('shutdown',),('persist',)])
        self.assertTrue(report['mediaCleanup']['passed'])
        self.assertIsNot(report.get('passed'),True)

    def test_real_host_primary_error_survives_failed_abort_and_cleanup_runs(self):
        report_capture={};events=[]
        def slot(name,value=None):
            if value is not None and name in ('avAbortHost','avAbortRunner'):raise OSError(SECRET)
            return None if name in ('avAbortHost','avAbortRunner') else True
        def ui(op,**data):return {'phase':'invited'} if op=='airview' else True
        def failed(ui,report,**kwargs):report['screenStart']={'stage':'cancel'};raise RuntimeError(SECRET)
        def shutdown(ui,report):events.append('cleanup');report['mediaCleanup']={'passed':True}
        def wait(fn,accept,*args):value=fn();assert accept(value);return value
        with patch.dict(scope,screen_prepare=lambda ui:{'gestureRejected':True,'nativeInactive':True},
            identity=lambda ui:('room','browser',()),begin_screen=failed,shutdown_media=shutdown,
            trace_checkpoint=lambda *a,**k:None):
            result=qa['host'](types.SimpleNamespace(cmd=ui),slot,wait,lambda *a:None)
        self.assertEqual(events,['cleanup'])
        self.assertEqual(result['failureType'],'RuntimeError')
        self.assertFalse(result['abortPublishSucceeded'])
        self.assertNotIn(SECRET,json.dumps(result))


class PeekTests(unittest.TestCase):
    cfg={'onion':'a'*56+'.onion','token':'b'*40}
    def test_single_get_empty_success_and_error_are_distinct(self):
        for code,stdout,expected in ((0,'\n204',None),(0,'true\n200',True),
                                    (7,'',{'qaPeekUnknown':True}),(0,'bad\n200',{'qaPeekUnknown':True})):
            run=Mock(return_value=types.SimpleNamespace(returncode=code,stdout=stdout))
            with patch.object(gs['subprocess'],'run',run):value=guest['exchange'](dict(self.cfg),'avAbortHost',peek=True)
            self.assertEqual(value,expected);run.assert_called_once()
            args=run.call_args.args[0]
            self.assertEqual(args[args.index('--max-time')+1],'3')
            self.assertEqual(run.call_args.kwargs['timeout'],4)
            self.assertNotIn(self.cfg['onion'],str(args))
            self.assertNotIn(self.cfg['token'],str(args))
            self.assertNotIn('data =',run.call_args.kwargs['input'])

    def test_timeout_unknown_never_uses_background_process_or_coordinator_restart(self):
        proc=Mock();cfg={**self.cfg,'coordinator':proc}
        with patch.object(gs['subprocess'],'run',Mock(side_effect=subprocess.TimeoutExpired(SECRET,4))):
            value=guest['exchange'](cfg,'avAbortHost',peek=True)
        self.assertEqual(value,{'qaPeekUnknown':True})
        proc.stdin.write.assert_not_called()
        self.assertNotIn(SECRET,json.dumps(value))


class MailboxIntegrationTests(unittest.TestCase):
    def request(self, method, slot, value=None, authorized=True):
        handler=object.__new__(mailbox['Handler']); replies=[]
        body=json.dumps(value).encode()
        handler.path='/'+slot
        handler.headers={'Authorization':'Bearer '+(mailbox['token'] if authorized else 'invalid'),
                         'Content-Length':str(len(body))}
        handler.rfile=io.BytesIO(body)
        handler.reply=lambda status,data=b'':replies.append((status,data))
        handler.send_error=lambda status:replies.append((status,b''))
        getattr(handler,'do_'+method)()
        return replies[-1]

    def test_actual_http_and_stdin_directional_abort_contract(self):
        state=mailbox['state'];state.clear()
        self.assertEqual(self.request('GET','avAbortHost')[0],204)
        host=abort();runner={**abort(),'role':'github-ubuntu','stage':'camera-start'}
        self.assertEqual(mailbox['local_request']({'slot':'avAbortHost','value':host}),host)
        status,body=self.request('GET','avAbortHost')
        self.assertEqual(status,200);self.assertEqual(json.loads(body),host)
        self.assertEqual(self.request('POST','avAbortRunner',runner),(200,b'true'))
        self.assertEqual(mailbox['local_request']({'slot':'avAbortRunner'}),runner)
        self.assertEqual(self.request('GET','avAbortRunner')[0],404)
        self.assertEqual(self.request('POST','avAbortHost',host)[0],404)
        self.assertEqual(mailbox['local_request']({'slot':'avAbortHost','value':{**host,'stage':'prepare'}}),host)
        self.assertEqual(self.request('POST','avAbortRunner',{**runner,'stage':'prepare'})[0],409)
        self.assertEqual(mailbox['local_request']({'slot':'avAbortRunner'}),runner)

    def test_abort_does_not_open_a_generic_private_payload_channel(self):
        mailbox['state'].clear()
        for value in (True,abort(),{**abort(),'role':'github-ubuntu','private':SECRET},
                      {**abort(),'role':'github-ubuntu','code':SECRET}):
            self.assertEqual(self.request('POST','avAbortRunner',value)[0],400)
        with self.assertRaises(AssertionError):mailbox['local_request']({'slot':'avAbortHost','value':SECRET})
        self.assertEqual(self.request('GET','avAbortHost',authorized=False)[0],404)
        self.assertEqual(mailbox['state'],{})

    def test_real_handler_peek_drives_peer_abort_without_background_ipc(self):
        mailbox['state'].clear();mailbox['local_request']({'slot':'avAbortHost','value':abort()})
        commands=[]
        def fake_curl(argv,**kwargs):
            commands.append(argv)
            status,body=self.request('GET','avAbortHost')
            return types.SimpleNamespace(returncode=0,stdout=body.decode()+'\n'+str(status))
        report={'role':'github-ubuntu'}
        with patch.object(gs['subprocess'],'run',fake_curl):
            with self.assertRaises(qa['PreflightPeerAbort']):
                qa['preflight_wait'](lambda slot:guest['exchange'](PeekTests.cfg,slot,peek=True),'avAckvideo',report)
        self.assertEqual(len(commands),1)
        self.assertEqual(report['peerAbort'],abort())


class ScreenReadinessTests(unittest.TestCase):
    def good(self):
        return {'video':{'frames':3,'distinct':3,'width':256,'height':144,'complete':True,'restored':True,'error':False}}

    def test_reverse_readiness_requires_actual_frames_and_restored_observer(self):
        def wait(get,accept,*args):
            value=get();self.assertTrue(accept(value));return value
        for field,value in ((None,None),('frames',0),('distinct',1),('complete',False),('restored',False),('error',True)):
            row=self.good()
            if field:row['video'][field]=value
            with self.subTest(field=field),patch.dict(scope,dependencies=lambda:({}, {}, {'wait':wait}),capture_window=lambda *a:row):
                if field:
                    with self.assertRaises(RuntimeError):qa['reverse_camera_ready'](lambda *a:{'width':1280,'height':720})
                else:
                    self.assertEqual(qa['reverse_camera_ready'](lambda *a:{'width':1280,'height':720})['frames'],3)

    def test_first_cancel_and_selection_wait_for_running_reverse_camera_without_deadlock(self):
        started,screen=threading.Event(),threading.Event();failures=[];events=[]
        def start(ui,source):events.append('camera-start');started.set()
        def wait(get,accept,label,*args):
            if label=='decoded remote camera':
                if not screen.wait(1):raise RuntimeError('Circular camera wait')
            else:self.assertTrue(started.wait(1))
            value=get();self.assertTrue(accept(value));return value
        def ui(op,**data):
            if op=='duplex_view':return {'width':1280,'height':720}
            if op=='duplex_screen_select':
                self.assertIn('fresh-frames',events)
                if data['cancel']:events.append('cancel');return {'cancelled':True,'captureInactive':True}
                screen.set();events.append('screen-select')
                return {'selectedWindowVerified':True,'desktopCapture':False,'requestedFormat':'720p30'}
            if op=='duplex_screen_stop':return True
            if op=='duplex_screen_state':return {'inactiveVerified':True}
            raise AssertionError(op)
        def capture(*args):events.append('fresh-frames');return self.good()
        def runner():
            try:qa['begin_camera'](ui)
            except BaseException as exc:failures.append(type(exc).__name__)
        with patch.dict(scope,dependencies=lambda:({'start':start},{},{'wait':wait}),capture_window=capture):
            thread=threading.Thread(target=runner,daemon=True);thread.start()
            try:
                report={};self.assertTrue(qa['begin_screen'](ui,report)['selectedWindowVerified'])
            finally:screen.set();thread.join(2)
        self.assertFalse(thread.is_alive());self.assertEqual(failures,[])
        self.assertLess(events.index('fresh-frames'),events.index('cancel'))
        self.assertEqual(report['screenStart']['completedStages'][0],'reverse-camera-ready')

    def test_alert_diagnostic_keeps_only_exact_codes_never_private_text(self):
        panel=types.SimpleNamespace(b=types.SimpleNamespace(panel=Mock(return_value={'hasAlert':True,
            'trackAlertCodes':['hd-negotiation-failed','unknown']})))
        with patch.dict(ns,state=lambda p:{}):value=native['partial_state'](panel)
        self.assertEqual(value['trackAlertCodes'],['hd-negotiation-failed','unknown'])
        self.assertIn('Object.hasOwn(known,text)',panel.b.panel.call_args.args[0])
        panel.b.panel.return_value={'hasAlert':True,'trackAlertCodes':[SECRET]}
        with patch.dict(ns,state=lambda p:{}):value=native['partial_state'](panel)
        self.assertNotIn('trackAlertCodes',value)
        self.assertNotIn(SECRET,json.dumps(value))
        for codes,valid in ((['hd-negotiation-failed','unknown'],True),([SECRET],False),(['audio-not-ready']*9,False)):
            d=diagnostic();d['currentState']['trackAlertCodes']=codes
            if valid:self.assertEqual(qa['safe_screen_diagnostic'](d),d)
            else:
                with self.assertRaises(RuntimeError):qa['safe_screen_diagnostic'](d)


if __name__=='__main__':unittest.main()
