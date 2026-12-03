"""Pure regression checks: no X11, Pulse, capture, network or VM commands."""
from contextlib import contextmanager
import copy
import json
from pathlib import Path
import runpy
import types
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
qa = runpy.run_path(str(HERE/'external-air-duplex.py'))
native = runpy.run_path(str(HERE/'external-air-screen-native.py'))
window = runpy.run_path(str(HERE/'external-air-screen-window.py'))
scope = qa['outage_sample'].__globals__
ns = native['handle'].__globals__


def speech(seconds=30):
    n = int(seconds//4)
    side = {'seconds':seconds,'phrases':n,'interiorPhrases':n,'completeInterior':n,
        'threePartMatches':n,'sequenceBreaks':0,'phraseSeconds':[1.5+4*i for i in range(n)],
        'phraseSequence':[i%3 for i in range(n)],'unmatchedStartSeconds':1.5,'unmatchedEndSeconds':2.5}
    return {'microphone':copy.deepcopy(side),'output':copy.deepcopy(side)}


def off():
    return {'nativeInspectionComplete':True,'captureWorkers':0,'pickerWorkers':0,'inactiveVerified':True}


def video():
    return {'observationComplete':True,'visibleFps':29.8,
        'video':{'motionVerified':True,'clock':'ChromeUtils.now-v1','clockResolutionMs':.001,'maxFrameGapMs':100}}


def endpoint(role):
    result = qa['new_report'](role)
    result['consentPreflight'] = {'gestureRejected':True,'nativeInactive':True}
    for phase,seconds in qa['PHASES'].items():
        result['phases'][phase] = {**video(),'sameSession':True,'speech':speech(seconds),
            'speechVerdict':{'passed':True},'samples':[{'height':360 if phase=='limited' else 720}]*10,
            'stageCounts':dict.fromkeys(('sent','acked','received','panel'),100)}
    result['continuous'],result['continuousVerdict'] = speech(240),{'passed':True}
    result['sweepVerdict'] = qa['verdict'](result)
    result.update(passed=True,completed=True,mediaCleanup={'passed':True},cameraFixtureCleanup=True)
    result['outage'] = {'tailSpeech':speech(),'recoveryVerdict':{'passed':True},'screenStoppedAndStayedOff':True}
    if role=='node1':
        result['selectedWindow']={'selectedWindowVerified':True,'desktopCapture':False,'cancelBeforeStartVerified':True,'stopBeforeStartVerified':True}
        result['screenFixtureCleanup']={'passed':True}
    return result


class Clock:
    def __init__(self):self.now=0.
    def monotonic(self):self.now+=.000001;return self.now
    def sleep(self,seconds):self.now+=seconds


class SelectedWindowTests(unittest.TestCase):
    def test_exact_capture_worker_settings_not_desktop_label(self):
        info={'window':123,'rootWindow':1}
        settings=[[1280,720,30],'x11grab',':99',{'window_id':'123'},262144,[],True,True,True]
        def proof(value):
            argv=[b'python3',b'-IB',native['CAPTURE'],json.dumps(value).encode(),b'']
            with patch.dict(ns,own_window=lambda p:info,processes=lambda:([{'argv':argv}],True)), patch.dict(ns['os'].environ,DISPLAY=':99'):
                return native['capture_proof'](object())
        self.assertTrue(proof(settings)['selectedWindowVerified'])
        for index,value in ((0,[640,360,30]),(1,'video4linux2'),(2,'remote:99'),(3,{}),(3,{'window_id':'1'}),(3,{'window_id':'999'})):
            changed=copy.deepcopy(settings);changed[index]=value
            with self.subTest(index=index,value=value),self.assertRaises(RuntimeError):proof(changed)

    def test_foreign_window_fails_before_ui_action(self):
        click=Mock()
        with patch.dict(ns,own_window=Mock(side_effect=RuntimeError('foreign')),tap=click):
            with self.assertRaises(RuntimeError):native['select_window'](object(),False)
        click.assert_not_called()

    def test_window_selection_has_one_trusted_tap_and_no_desktop_fallback(self):
        click,commands=Mock(),Mock()
        waits=Mock(side_effect=['321',True,{'selectedWindowVerified':True}])
        with patch.dict(ns,own_window=lambda p:{'window':123},state=lambda p:{'inactiveVerified':True},
                        tap=click,command=commands,wait_for=waits):
            native['select_window'](object(),False)
        click.assert_called_once_with(unittest.mock.ANY,'Показать экран')
        self.assertIn(('Home','Return'),[tuple(c.args[-2:]) for c in commands.call_args_list])
        self.assertNotIn('End',[a for c in commands.call_args_list for a in c.args])
        self.assertIn(('640','360','click','1'),[tuple(c.args[-4:]) for c in commands.call_args_list])

    def test_cancellation_never_clicks_owned_source(self):
        commands=Mock()
        with patch.dict(ns,own_window=lambda p:{'window':123},state=lambda p:{'inactiveVerified':True},
            tap=Mock(),command=commands,wait_for=Mock(side_effect=['321',True])):
            self.assertEqual(native['select_window'](object(),True),{'cancelled':True,'captureInactive':True})
        self.assertEqual(commands.call_count,1)
        self.assertEqual(commands.call_args.args[-1],'Escape')

    def test_ambiguous_picker_fails_before_keyboard_action(self):
        rows=[{'pid':1,'executable':'zenity','argv':[]},{'pid':2,'executable':'zenity','argv':[]}]
        with patch.dict(ns,processes=lambda:(rows,True)),patch.object(ns['subprocess'],'run') as command:
            with self.assertRaises(RuntimeError):native['picker_window']()
            command.assert_not_called()

    def test_source_scan_cannot_assert_inactive_when_inspection_failed(self):
        data={'stagePresent':True,'hasLocalLevel':False,'startButtons':1,'stopButtons':0,
              'cameraStopButtons':0,'resumeButtons':0}
        panel=types.SimpleNamespace(b=types.SimpleNamespace(panel=lambda text:copy.deepcopy(data)))
        with patch.dict(ns,processes=lambda:([],False)):
            self.assertFalse(native['state'](panel)['inactiveVerified'])
        with patch.dict(ns,processes=lambda:([],True)):
            self.assertTrue(native['state'](panel)['inactiveVerified'])

    def test_generator_changes_full_pattern_without_reading_pixels(self):
        a,b=window['pattern'](0),window['pattern'](1)
        self.assertEqual(len(a),300)
        self.assertEqual(sum(x!=y for x,y in zip(a,b)),300)
        self.assertTrue(all(0<=x<x+w<=1280 and 0<=y<y+h<=720 for x,y,w,h,c in a))

    def test_fixture_cleanup_reports_forced_termination_as_failure(self):
        proc=Mock();proc.stdin.closed=False
        proc.wait.side_effect=[ns['subprocess'].TimeoutExpired('owned',5),0]
        proc.poll.side_effect=[None,0]
        panel=types.SimpleNamespace(_screen_fixture={'process':proc,'info':{}})
        result=native['fixture_stop'](panel)
        self.assertFalse(result['passed']);self.assertTrue(result['processStopped'])
        proc.terminate.assert_called_once();proc.kill.assert_not_called()


class ScreenScenarioTests(unittest.TestCase):
    def test_real_call_requires_cancel_selection_stop_and_fresh_selection_before_phases(self):
        calls=[]
        def ui(op,**data):
            calls.append((op,data))
            if op=='duplex_screen_select':
                return {'cancelled':True,'captureInactive':True} if data.get('cancel') else {
                    'selectedWindowVerified':True,'desktopCapture':False,'requestedFormat':'720p30'}
            if op=='duplex_screen_state':return {'inactiveVerified':True}
            return True
        with patch.dict(scope,dependencies=lambda:({}, {}, {'wait':lambda *a:True}),reverse_camera_ready=lambda ui:{'frames':3,'distinct':3}):
            result=qa['begin_screen'](ui)
        self.assertTrue(result['stopBeforeStartVerified'])
        self.assertEqual([x[0] for x in calls],['duplex_screen_select','duplex_screen_select',
            'duplex_screen_stop','duplex_screen_state','duplex_screen_select'])
        self.assertTrue(calls[0][1]['cancel'])

    def test_same_camera_counter_and_strict_speech_criteria_preserved(self):
        row=endpoint('node1')
        self.assertTrue(qa['verdict'](row)['passed'])
        row['phases']['free']['visibleFps']=59.9
        self.assertTrue(qa['verdict'](row)['passed'])
        row['phases']['restored']['video']['maxFrameGapMs']=251
        self.assertFalse(qa['verdict'](row)['passed'])
        for name in ('output','microphone'):
            for change in ('parts','pause','order'):
                pcm=speech()
                if change=='parts':pcm[name]['completeInterior']-=1
                elif change=='pause':pcm[name]['phraseSeconds'][3]+=.5
                else:pcm[name]['sequenceBreaks']=1
                with self.subTest(name=name,change=change):self.assertFalse(qa['speech_verdict'](pcm)['passed'])

    def test_cross_endpoint_and_cleanup_failure_cannot_pass(self):
        h,r=endpoint('node1'),endpoint('github-ubuntu')
        self.assertTrue(qa['compare_endpoints'](h,r)['passed'])
        for kind in ('screen-cleanup','video-cleanup','window','resumed','tail-sequence'):
            h,r=endpoint('node1'),endpoint('github-ubuntu')
            if kind=='screen-cleanup':h['screenFixtureCleanup']['passed']=False
            elif kind=='video-cleanup':r['cameraFixtureCleanup']=False
            elif kind=='window':h['selectedWindow']['desktopCapture']=True
            elif kind=='resumed':h['outage']['screenStoppedAndStayedOff']=False
            else:r['outage']['tailSpeech']['output']['phraseSequence']=[9]*7
            with self.subTest(kind=kind):self.assertFalse(qa['compare_endpoints'](h,r)['passed'])

    def test_screen_off_guard_keeps_earlier_restart_not_only_tail(self):
        rows=[{'seconds':i,**off()} for i in range(120)]
        self.assertTrue(qa['screen_off_verdict'](rows))
        for field,value in (('captureWorkers',1),('pickerWorkers',1),('nativeInspectionComplete',False),('inactiveVerified',False)):
            changed=copy.deepcopy(rows);changed[30][field]=value
            with self.subTest(field=field):self.assertFalse(qa['screen_off_verdict'](changed))
        self.assertFalse(qa['screen_off_verdict'](rows[:29]))
        self.assertFalse(qa['screen_off_verdict'](rows[::4]))

    def exercise_outage(self,*,cut=False,restart=False,freeze=False):
        clock=Clock();calls=[]
        def ui(op,**data):
            calls.append(op)
            if op=='duplex_screen_state':
                active=clock.now<5 or restart and 40<clock.now<42
                return {**off(),'inactiveVerified':not active,'captureWorkers':int(active)}
            if op=='duplex_view':return {'width':1280,'height':720}
            if op=='av_duplex_speech':return speech(30)
            if op=='av_duplex_mark':return {}
            raise AssertionError('Unexpected/opening operation: '+op)
        def capture(observed,seconds,**kwargs):
            for _ in range(seconds):clock.sleep(1);observed('duplex_view')
            result=video()
            if freeze:result['video']['maxFrameGapMs']=501
            return result
        @contextmanager
        def disconnected():
            proof=lambda:{'seconds':22,'droppedPackets':{'input':3,'output':3}}
            proof.restoration={'epoch':100.}
            yield proof
        with patch.dict(scope,time=clock,capture_window=capture,identity=lambda u:('room','browser',('worker',)),
            runpy=types.SimpleNamespace(run_path=lambda p:{'disconnected':disconnected})):
            row=qa['outage_sample'](ui,('room','browser',('worker',)),cut=cut)
        return row,calls

    def test_host_outage_preserves_reverse_camera_but_does_not_open_screen(self):
        row,calls=self.exercise_outage()
        self.assertTrue(row['recoveryVerdict']['passed'],row)
        self.assertTrue(row['screenStoppedAndStayedOff'])
        self.assertNotIn('duplex_screen_select',calls)
        self.assertNotIn('hd_camera',calls)

    def test_outage_restart_or_camera_freeze_fails(self):
        for kwargs in ({'restart':True},{'freeze':True}):
            row,_=self.exercise_outage(**kwargs)
            with self.subTest(kwargs=kwargs):self.assertFalse(row['recoveryVerdict']['passed'])

    def test_remote_outage_needs_voice_but_not_automatic_screen_video(self):
        row,calls=self.exercise_outage(cut=True)
        self.assertTrue(row['recoveryVerdict']['passed'],row)
        self.assertTrue(row['videoAcceptance']['expectedScreenOff'])
        self.assertNotIn('duplex_counter_start',calls)
        self.assertNotIn('duplex_screen_select',calls)

    def test_cleanup_attempts_audio_and_owned_window_even_after_stop_failure(self):
        calls=[]
        def ui(op,**data):
            calls.append(op)
            if op=='duplex_screen_stop':raise RuntimeError('private exception not exposed')
            if op=='duplex_screen_fixture_stop':return {'passed':True,'processStopped':True}
            return True
        report=endpoint('node1')
        qa['shutdown_media'](ui,report)
        self.assertFalse(report['passed'])
        self.assertEqual(calls,['duplex_screen_stop','av_stop','duplex_screen_fixture_stop'])
        self.assertNotIn('private exception',json.dumps(report))


if __name__=='__main__':unittest.main()
