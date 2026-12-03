"""Pure voice-only control; no live call, credentials, subprocess or media."""
from pathlib import Path
from contextlib import nullcontext
import ast
import copy
import hashlib
import runpy
import os
import sys
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
Q=runpy.run_path(str(HERE/'external-air-duplex.py'))
BASE=HERE/'fixtures/voice-only-baseline.py'


def inactive():
    return dict(inactiveVerified=True,nativeReadbackComplete=True,nativeCaptureWorkers=0,
        nativeControlPresent=False,nativeLocalActive=False,nativePending=False,nativeReconnecting=False)


def complete():
    r=Q['new_report']('github-ubuntu')
    r.update(completed=True,consentPreflight={'gestureRejected':True,'nativeInactive':True},
        phases={p:{'observationComplete':True,'sameSession':True,'speechVerdict':{'passed':False}}
            for p in Q['PHASES']},continuous={'measured':True},continuousVerdict={'passed':False},
        sweepVerdict={'passed':False},mediaCleanup={'passed':True},
        audioTrace=[{'tag':'final','summary':{'audioComplete':True,'complete':False,'cameraRolesComplete':False}}])
    return r


class VoiceOnly(unittest.TestCase):
    def test_exact_speech_sequence_and_source_policy_unchanged(self):
        old=ast.parse(BASE.read_bytes());new=ast.parse((HERE/'external-air-duplex.py').read_bytes())
        def funcs(t):return {n.name:ast.dump(n,include_attributes=False) for n in t.body if isinstance(n,(ast.FunctionDef,ast.ClassDef))}
        a,b=funcs(old),funcs(new)
        for name in ('speech_verdict','cross_sequence','ObservedBandwidth','shutdown_media','instrument_identity','trace_checkpoint'):
            self.assertEqual(a[name],b[name],name)
        self.assertEqual(Q['PHASES'],{'free':45,'limited':45,'restored':60});self.assertEqual(Q['LIMIT_KBIT'],95)
        self.assertTrue(Q['TRACE_DIAGNOSTICS'])

    def test_missing_camera_is_not_missing_audio_but_quality_stays_failed(self):
        r=complete();self.assertTrue(Q['diagnostic_complete'](r));self.assertFalse(r['productAccepted'])
        self.assertFalse(Q['verdict'](r)['passed'])
        for mutate in (lambda x:x.update(cameraEnabled=True),lambda x:x.update(cameraFixtureCreated=True),
            lambda x:x['audioTrace'][0]['summary'].update(audioComplete=False),
            lambda x:x['mediaCleanup'].update(passed=False),
            lambda x:x['phases']['limited'].update(observationComplete=False)):
            bad=copy.deepcopy(r);mutate(bad);self.assertFalse(Q['diagnostic_complete'](bad))

    def test_native_inactive_requires_all_fields(self):
        self.assertTrue(Q['camera_off'](lambda *a,**k:inactive()))
        for key in inactive():
            bad=inactive();bad.pop(key)
            self.assertFalse(Q['camera_off'](lambda *a,**k:bad),key)
        bad=inactive();bad['nativeCaptureWorkers']=1
        self.assertFalse(Q['camera_off'](lambda *a,**k:bad))

    def test_actual_prepare_and_handshake_never_start_camera(self):
        calls=[]
        def ui(op,**kw):
            calls.append((op,kw))
            if op=='airview':return {'phase':'connected'}
            if op=='duplex_consent_probe':return {'gestureRejected':True,'nativeInactive':True}
            if op=='duplex_camera_state':return inactive()
            if op in ('air_test_tones','av_begin','av_listen'):return True
            raise AssertionError(op)
        guest={'wait':lambda fn,accept,*a: self.assertTrue(accept(fn()))}
        with patch.dict(Q['prepare'].__globals__,dependencies=lambda:({}, {},guest)):
            Q['prepare'](ui);Q['begin_camera'](ui)
        self.assertIn(('av_begin',{'preset':'off','speechOnly':True}),calls)
        self.assertNotIn('hd_camera',[op for op,_ in calls])

    def test_actual_phase_observes_off_and_keeps_source_output_speech_policy(self):
        clock=[0.];calls=[]
        def ui(op,**kw):
            calls.append(op)
            if op=='duplex_camera_state':return inactive()
            if op=='hd_stages':return {'sent':0,'received':0}
            if op=='av_duplex_mark':return True
            if op=='av_duplex_speech':return {'output':{},'microphone':{}}
            if op=='air_room':return 'private-room'
            if op=='browser_pid':return 1
            if op=='air_workers':return [2]
            raise AssertionError(op)
        with patch.object(Q['time'],'monotonic',side_effect=lambda:clock[0]), \
             patch.object(Q['time'],'sleep',side_effect=lambda n:clock.__setitem__(0,clock[0]+n)):
            result=Q['phase_sample'](ui,'free',('private-room',1,(2,)))
        self.assertEqual(clock[0],45);self.assertTrue(result['observationComplete'])
        self.assertTrue(result['sameSession']);self.assertFalse(result['speechVerdict']['passed'])
        self.assertEqual(result['speechVerdict'],Q['speech_verdict'](result['speech'],43))
        self.assertNotIn('duplex_counter_start',calls)

    def test_main_has_no_camera_process_creation(self):
        tree=ast.parse((HERE/'external-air-duplex.py').read_bytes())
        main=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='main')
        self.assertFalse(any(isinstance(n,ast.Call) and getattr(n.func,'attr',None)=='Popen' for n in ast.walk(main)))
        self.assertFalse(Q['new_report']('node1')['cameraFixtureCreated'])

    def test_actual_runner_stops_before_export_and_preserves_quality_failure(self):
        for trace_ok,export_ok in ((True,True),(False,True),(True,False)):
            with self.subTest(trace_ok=trace_ok,export_ok=export_ok):
                events=[];r=Q['new_report']('github-ubuntu')
                def ui(op,**kw):
                    events.append(op)
                    if op=='av_voice_export':
                        self.assertIn('stop',events)
                        if not export_ok:raise ValueError('export failed')
                        return {'files':{'av-received-off.pcm':{}}}
                    return {'measured':True}
                def checkpoint(ui,r,tag,export=False):
                    events.append('checkpoint');r['audioTrace']=[{'tag':tag,'summary':{'audioComplete':trace_ok}}]
                def stop(ui,r):events.append('stop');r['mediaCleanup']={'passed':True}
                def exchange(cfg,slot,value=None):events.append(slot);return True
                av={'bandwidth_control':lambda:nullcontext(lambda x:nullcontext()),
                    'voice_octets':lambda:nullcontext(lambda:[1,1]),'wire_counts':lambda:[1,1]}
                with patch.dict(Q['runner'].__globals__,dependencies=lambda:(None,av,{'exchange':exchange}),
                    prepare=lambda ui:{'gestureRejected':True,'nativeInactive':True},identity=lambda ui:(),
                    begin_camera=lambda ui:None,phase_sample=lambda *a:{'observationComplete':True},
                    persist=lambda r:None,speech_verdict=lambda *a:{'passed':False},verdict=lambda r:{'passed':False},
                    trace_checkpoint=checkpoint,shutdown_media=stop):
                    if trace_ok and export_ok:Q['runner'](ui,{'duplex_report':r})
                    else:
                        with self.assertRaises((ValueError,RuntimeError)):Q['runner'](ui,{'duplex_report':r})
                self.assertEqual(list(r['phases']),list(Q['PHASES']))
                self.assertEqual(events.count('checkpoint'),1)
                self.assertLess(events.index('checkpoint'),events.index('stop'))
                self.assertEqual('avReceipt' in events,trace_ok and export_ok)
                self.assertFalse(r['productAccepted']);self.assertFalse(r['sweepVerdict']['passed'])

    def test_actual_main_never_creates_camera_and_rejects_missing_export(self):
        for exported in (True,False):
            r=complete();r['peerDiagnosticCompleted']=True
            if exported:r['pcmExport']={'files':{'av-received-off.pcm':{}}}
            saved=[]
            with patch.object(sys,'argv',['pilot','call']),patch.dict(os.environ,QA_TRANSFER='{}'), \
                 patch.dict(Q['main'].__globals__,new_report=lambda role:r,verify_install=lambda:{'verified':True},
                    dependencies=lambda:(None,None,{'call':lambda *a:None}),guest_driver_tree=lambda g:nullcontext(),
                    persist=lambda value:saved.append(copy.deepcopy(value))), \
                 patch.object(Q['subprocess'],'Popen',side_effect=AssertionError('Camera process forbidden')):
                if exported:Q['main']()
                else:
                    with self.assertRaises(SystemExit):Q['main']()
            self.assertEqual(saved[-1]['diagnosticCompleted'],exported)
            self.assertFalse(saved[-1]['productAccepted'])

    def test_audio_completion_does_not_ignore_dropped_events(self):
        source=(HERE/'air-voice-only-trace-collect.py').read_text()
        tree=ast.parse(source);collect=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='collect')
        statements=[]
        for n in ast.walk(collect):
            if isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Subscript) and isinstance(n.targets[0].slice,ast.Constant) and n.targets[0].slice.value in ('audioWindowsWithLoss','audioRolesComplete','audioComplete'):
                statements.append(n)
        code=compile(ast.fix_missing_locations(ast.Module(body=sorted(statements,key=lambda n:n.lineno),type_ignores=[])),'collector-audio','exec')
        report={'processes':[{'role':r,'checkpointConfirmed':True} for r in ('transport','player')]}
        value=dict(schema='altnet-audio-trace-v1',dropped=0,errors=0,flowOverflow=0,expired=0)
        for field in (None,'dropped','errors','flowOverflow','expired'):
            row=dict(value)
            if field:row[field]=1
            env={'after':{'numeric.json':row},'report':copy.deepcopy(report)};exec(code,env)
            self.assertIs(env['report']['audioComplete'],field is None)
        report['processes'].pop();env={'after':{'numeric.json':value},'report':report};exec(code,env)
        self.assertFalse(env['report']['audioComplete'])


if __name__=='__main__':unittest.main()
