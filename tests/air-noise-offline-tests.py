"""Числовые негативные контроли; native RNNoise/Opus/микрофон не запускаются."""
from pathlib import Path, PurePosixPath
import builtins
import contextlib
import io
import copy
import hashlib
import json
import runpy
import tempfile
import types
import sys
import unittest
from unittest.mock import patch
import numpy as np

HERE=Path(__file__).resolve().parent
core=runpy.run_path(str(HERE/'air-noise-reference.py'))
headroom=runpy.run_path(str(HERE/'air-noise-headroom.py'))
harness=runpy.run_path(str(HERE/'air-noise-offline.py'))


def input_args():
    # Explicit, nonexistent inputs keep the pure tests independent of the host.
    return types.SimpleNamespace(native=HERE/'unused-native',probe=HERE/'external-air-av-probe.py',
        speech_dir=HERE/'unused-speech',corpus='recorded',keyboards_dir=HERE/'unused-keys',output=HERE)


class SyntheticWord:
    """Only a fixture for runner choreography, never an acoustic acceptance."""
    def __init__(self,path,mode):
        if mode!='rb':raise AssertionError('The fixture must not intercept evidence writes')
        frequency=260+sum(Path(path).name.encode())%190
        t=np.arange(12000)/48000
        self.raw=(4000*np.sin(2*np.pi*frequency*t)+900*np.sin(2*np.pi*1.71*frequency*t)).astype('<i2').tobytes()
    def __enter__(self):return self
    def __exit__(self,*_):pass
    def getnchannels(self):return 1
    def getsampwidth(self):return 2
    def getframerate(self):return 48000
    def getnframes(self):return len(self.raw)//2
    def readframes(self,count):return self.raw[:count*2]


def speech():
    return {'train':{'phrases':9,'threePartMatches':9,'interiorPhrases':9,'completeInterior':9,
              'phraseSequence':[0,1,2]*3,'sequenceBreaks':0,'incomplete':[]},
        'scheduledParts':[{'occurrence':i,'word':i%3,'spreadSeconds':0.,
                           'parts':[{'score':.9,'start':1.5+4*i}]*3} for i in range(9)],
        'fixedGains':[{'occurrence':i,'word':i%3,'region':part,'gainDb':0.}
                       for i in range(9) for part in ('whole','part1','part2','part3')],
        'maxTimingErrorSeconds':0.,'maxAddedPhraseSpacingSeconds':0.,'clippedSamples':0}


def noise():
    return [{'occurrence':i,'rawReductionDb':12.,'gainCompensatedReductionDb':12.} for i in range(9)]


class AcceptanceTests(unittest.TestCase):
    def test_strict_valid_controls_and_filtered_pass(self):
        s=speech();self.assertTrue(core['accept'](s,s,s,s,noise())['passed'])

    def test_noisy_baseline_does_not_replace_clean_source_controls(self):
        s=speech();bad=speech();bad['train']['threePartMatches']=6
        for args in ((bad,s,s,s),(s,bad,s,s)):
            r=core['accept'](*args,noise());self.assertEqual(r['classification'],'source-control-invalid')
        self.assertFalse(core['accept'](s,s,s,s,noise())['noisyOffRecognitionUsedAsPassGate'])

    def test_middle_segment_loss_and_one_quiet_occurrence_fail(self):
        for mutation in ('correlation','gain','wholegain','missing','spread','cadence','order','clip'):
            s=speech();bad=speech()
            if mutation=='correlation':bad['scheduledParts'][7]['parts']=[{'score':.9},{'score':.54},{'score':.9}]
            elif mutation=='gain':bad['fixedGains'][30]['gainDb']=-6.1
            elif mutation=='wholegain':bad['fixedGains'][28]['gainDb']=-6.1
            elif mutation=='missing':bad['fixedGains'].pop()
            elif mutation=='spread':bad['scheduledParts'][7]['spreadSeconds']=.121
            elif mutation=='cadence':bad['maxAddedPhraseSpacingSeconds']=.121
            elif mutation=='order':bad['train']['phraseSequence'][7]=0
            else:bad['clippedSamples']=1
            with self.subTest(mutation=mutation):
                self.assertFalse(core['accept'](s,s,s,bad,noise())['passed'])
                self.assertFalse(core['accept'](s,s,bad,s,noise())['passed'])

    def test_missing_bool_nan_and_infinite_gain_or_noise_fail_closed(self):
        for value in (None,True,False,np.bool_(True),float('nan'),float('inf')):
            s=speech();bad=speech();bad['fixedGains'][7]['gainDb']=value
            with self.subTest(value=value):
                self.assertFalse(core['accept'](s,s,s,bad,noise())['passed'])
                n=noise();n[7]['gainCompensatedReductionDb']=value
                self.assertFalse(core['accept'](s,s,s,s,n)['passed'])

    def test_numpy_real_values_remain_measurements(self):
        s=speech();s['fixedGains'][2]['gainDb']=np.float64(-.2)
        n=noise();n[2]['rawReductionDb']=np.float32(8)
        self.assertTrue(core['accept'](s,s,s,s,n)['passed'])

    def test_boolean_counters_do_not_masquerade_as_zero(self):
        for target in ('sequence','clip'):
            s=speech();bad=speech()
            if target=='sequence':bad['train']['sequenceBreaks']=False
            else:bad['clippedSamples']=False
            self.assertFalse(core['accept'](s,s,s,bad,noise())['passed'])

    def test_zero_noise_or_missing_window_never_pass(self):
        s=speech();n=noise();n[4]['rawReductionDb']=0.
        self.assertFalse(core['accept'](s,s,s,s,n)['passed'])
        self.assertFalse(core['accept'](s,s,s,s,n[:-1])['passed'])


class WaveformTests(unittest.TestCase):
    def setUp(self):
        self.starts=[1.5+4*i for i in range(9)]
        self.length=36*16000
        rng=np.random.default_rng(42)
        self.words=[rng.normal(size=3500) for _ in range(3)]
        self.clean=np.zeros(self.length)
        for i,start in enumerate(self.starts):self.clean[round(start*16000):round(start*16000)+3500]=self.words[i%3]

    def test_single_clean_delay_not_each_speech_segment(self):
        shifted=np.r_[np.zeros(320),self.clean[:-320]]
        d=core['calibrate_delay'](self.clean,shifted)
        self.assertEqual(d['samples'],320)
        self.assertFalse(d['perPartRealignment'])
        with self.assertRaises(ValueError):core['calibrate_delay'](self.clean,np.zeros(self.length))
        delayed=np.r_[np.zeros(4000),self.clean[:-4000]]
        with self.assertRaises(ValueError):core['calibrate_delay'](self.clean,delayed)

    def test_each_of_36_fixed_gains_and_delayed_segment_remain_visible(self):
        same=core['fixed_gain_rows'](self.clean,self.clean,self.words,self.starts,0,0)
        self.assertEqual(len(same),36);self.assertTrue(all(abs(r['gainDb'])<1e-8 for r in same))
        broken=self.clean.copy();offset=core['part_offsets'](self.words[1])[1]
        start=round(self.starts[7]*16000)+offset
        broken[start:start+2000]*=.1
        rows=core['fixed_gain_rows'](broken,self.clean,self.words,self.starts,0,0)
        self.assertLess(next(r['gainDb'] for r in rows if r['occurrence']==7 and r['region']=='part2'),-19)
        shifted=self.clean.copy();shifted[start:start+2000]=np.roll(shifted[start:start+2000],500)
        rows=core['fixed_gain_rows'](shifted,self.clean,self.words,self.starts,0,0)
        value=next(r['gainDb'] for r in rows if r['occurrence']==7 and r['region']=='part2')
        self.assertTrue(value is None or value < -6)

    def test_fixed_source_noise_windows_never_follow_filtered_minima(self):
        source=np.ones(self.length)*100
        windows=core['noise_windows'](source,self.clean,self.starts)
        same=core['noise_reduction'](source,source,windows,0,0,0.)
        self.assertTrue(all(abs(r['rawReductionDb'])<1e-8 for r in same))
        quiet=core['noise_reduction'](source,source*.2,windows,0,0,0.)
        self.assertTrue(all(r['gainCompensatedReductionDb']>13 for r in quiet))
        uniform=core['noise_reduction'](source,source*.5,windows,0,0,20*np.log10(.5))
        self.assertTrue(all(r['rawReductionDb']>6 for r in uniform))
        self.assertTrue(all(abs(r['gainCompensatedReductionDb'])<1e-8 for r in uniform))
        s=speech()
        self.assertFalse(core['accept'](s,s,s,s,same)['passed'])
        self.assertFalse(core['accept'](s,s,s,s,uniform)['passed'])

    def test_speech_contamination_of_noise_window_is_rejected(self):
        self.clean[16000]=1.
        with self.assertRaises(ValueError):core['noise_windows'](np.ones(self.length),self.clean,self.starts)


class HarnessTests(unittest.TestCase):
    def linux_shallow_module(self):
        # Реальный полный source выполняется с POSIX-семантикой /tmp, даже
        # когда локальные tests запущены Windows. Native imports не выполняются.
        class PosixFixturePath(PurePosixPath):
            def resolve(self):return self
        original_import=builtins.__import__
        def importing(name,*args,**kwargs):
            if name=='pathlib':return types.SimpleNamespace(Path=PosixFixturePath)
            return original_import(name,*args,**kwargs)
        scope={'__file__':'/tmp/altnet-identity-qa.abcd1234/air-noise-offline.py','__name__':'shallow_test'}
        source=(HERE/'air-noise-offline.py').read_text(encoding='utf-8')
        with patch.object(sys,'platform','linux'),patch('builtins.__import__',side_effect=importing):
            exec(compile(source,'<actual noise v2 relocated Linux source>','exec'),scope)
        self.assertEqual(len(scope['HERE'].parents),2)
        return scope

    def test_linux_shallow_import_and_help_need_no_project_or_native_files(self):
        scoped=self.linux_shallow_module()
        self.assertEqual(str(scoped['NATIVE_DEFAULT']),'/opt/altnet-browser/Browser/altnet-linux')
        self.assertEqual(str(scoped['PROBE_DEFAULT']),'/tmp/altnet-identity-qa.abcd1234/external-air-av-probe.py')
        with patch.object(sys,'argv',['air-noise-offline.py','--help']),contextlib.redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit) as ended:scoped['main']()
        self.assertEqual(ended.exception.code,0);self.assertIn('--native',out.getvalue())

    def test_linux_shallow_explicit_paths_are_accepted_before_any_file_read(self):
        scoped=self.linux_shallow_module();seen=[]
        def prepared(args):
            seen.append(args)
            return {},{'status':'prepared-not-executed','passed':False,'nativeExecuted':False,'casesExpected':56}
        scoped['prepare']=prepared
        argv=['air-noise-offline.py','--native','/opt/custom','--probe','/qa/probe.py',
              '--speech-dir','/qa/speech','--keyboards-dir','/qa/keys']
        with patch.object(sys,'argv',argv),contextlib.redirect_stdout(io.StringIO()):scoped['main']()
        self.assertEqual([str(getattr(seen[0],key)) for key in ('native','probe','speech_dir','keyboards_dir')],
                         ['/opt/custom','/qa/probe.py','/qa/speech','/qa/keys'])
    def test_clipping_between_decimated_samples_remains_visible(self):
        raw=np.zeros(96,dtype='<i2')
        for offset in (1,2):
            raw[:]=0;raw[offset]=32767;raw[offset+3]=-32768
            self.assertEqual(harness['full_rate_clipped'](raw),2)
            self.assertEqual(harness['full_rate_clipped'](raw[::3]),0)
    def test_explicit_input_verification_does_not_execute_native_or_read_old_evidence(self):
        args=input_args()
        manifest=json.loads((HERE/'fixtures/air-noise-manifest.json').read_text(encoding='utf-8'))
        expected={args.native/name:digest for name,digest in harness['PINS'].items()}
        expected[args.probe]=harness['PROBE_SHA']
        expected.update({args.speech_dir/name:digest for name,digest in manifest['speech'].items()})
        expected.update({args.keyboards_dir/row['name']:row['sha256'] for row in manifest['recordedKeyboards']})
        read=[];actual_sha=harness['sha']
        def fake_sha(path):
            path=Path(path);read.append(path)
            return expected[path] if path in expected else actual_sha(path)
        with patch.dict(harness['prepare'].__globals__,sha=fake_sha,
                        runpy=types.SimpleNamespace(run_path=lambda *_:self.fail('Native code loaded during preparation'))):
            _,r=harness['prepare'](args)
        self.assertTrue(set(expected).issubset(read))
        self.assertFalse(r['nativeExecuted']);self.assertEqual(r['casesExpected'],56)
        self.assertEqual([x['voiceScale'] for x in r['variants']][-2:],[.25,.0625])
        self.assertEqual(r['pcmRetention']['maxCases'],2)

    def test_path_traversal_and_forged_hash_rejected(self):
        for name in ('../secret','a/b','a\\b','H:secret',''):
            with self.assertRaises(ValueError):harness['basename'](name)
        args=input_args()
        with patch.dict(harness['prepare'].__globals__,sha=lambda p:'0'*64):
            with self.assertRaises(ValueError):harness['prepare'](args)

    def test_full_worst_pcm_export_is_bounded_and_never_overwrites(self):
        # Уменьшается только размер unit-фикстуры, не runtime-константы.
        scope=harness['save_pcm_evidence'].__globals__
        payload={name:b'\x01\x00'*32 for name in ('clean-source','clean-opus','noisy-off','filtered','clean-filter')}
        with tempfile.TemporaryDirectory(dir=HERE) as folder, patch.dict(scope,RATE=32,SECONDS=1,PCM_LIMIT=1080):
            path=Path(folder)
            rows=harness['save_pcm_evidence'](path,[((),0,payload),((),1,payload)])
            self.assertEqual(len(rows),10)
            self.assertEqual(sum(r['bytes'] for r in rows),1080)
            with self.assertRaises(ValueError):harness['save_pcm_evidence'](path,[((),0,payload)])
            self.assertEqual(len(list(path.iterdir())),10)
        with tempfile.TemporaryDirectory(dir=HERE) as folder, patch.dict(scope,RATE=32,SECONDS=1,PCM_LIMIT=1079):
            path=Path(folder)
            with self.assertRaises(ValueError):harness['save_pcm_evidence'](path,[((),0,payload),((),1,payload)])
            self.assertEqual(list(path.iterdir()),[])

    def test_pcm_missing_branch_short_word_and_extra_case_rejected_before_io(self):
        scope=harness['save_pcm_evidence'].__globals__
        payload={name:b'\x01\x00'*32 for name in ('clean-source','clean-opus','noisy-off','filtered','clean-filter')}
        for mutation in ('missing','short','extra'):
            changed=copy.deepcopy(payload)
            if mutation=='missing':changed.pop('clean-opus')
            if mutation=='short':changed['filtered']=b'\0\0'
            rows=[((),0,changed)] if mutation!='extra' else [((),i,changed) for i in range(3)]
            with tempfile.TemporaryDirectory(dir=HERE) as folder,patch.dict(scope,RATE=32,SECONDS=1):
                path=Path(folder)
                with self.assertRaises(ValueError):harness['save_pcm_evidence'](path,rows)
                self.assertEqual(list(path.iterdir()),[])

    def test_complete_branch_choreography_and_failed_clean_filter_cannot_abort_or_pass(self):
        # Это mock wire codec, НЕ RNNoise/Opus: проверяет границы actual runner.
        modes=[]
        class Codec:
            def __init__(self,*,speech_budget):self.closed=False;assert speech_budget
            def encode(self,raw):return raw
            def decode(self,raw):return raw
            def close(self):self.closed=True
        class Microphone:
            def configure(self,mode):self.mode=mode;modes.append(mode)
            def process(self,raw):return bytes(len(raw)) if self.mode=='balanced' else raw
            def reset(self):pass
        def fake_train(raw,words,parts):
            result=speech()['train'];result['phraseSeconds']=[1.5+4*i for i in range(9)]
            return result
        probe={'speech_train':fake_train,
               'word_evidence':lambda raw,word,start,radius:[{'score':1.,'start':start}]*3,
               'pcm':lambda *args:np.random.default_rng(42).normal(0,100,4*48000)}
        real_scope=harness['execute'].__globals__
        def loader(path):
            name=Path(path).name
            if name=='air-noise-reference.py':return core
            if name=='air-noise-headroom.py':return headroom
            if name=='voice_transport.py':return {'Opus':Codec,'MicrophoneFilter':Microphone}
            if name=='external-air-av-probe.py':return probe
            raise AssertionError('Unexpected import')
        retained=[]
        def save(directory,items):
            retained.extend(items)
            return [{'case':case,'mockOnly':True} for _,case,_ in items]
        args=input_args()
        report={'casesExpected':2}
        manifest={'recordedKeyboards':[{'name':'Typing_1.wav'}]}
        with patch.dict(real_scope,runpy=types.SimpleNamespace(run_path=loader),
                sys=types.SimpleNamespace(platform='linux'),VARIANTS=((0,.0625),),
                SPEAKERS={'node1':harness['SPEAKERS']['node1']},save_pcm_evidence=save,
                wave=types.SimpleNamespace(open=SyntheticWord)):
            result=harness['execute'](args,manifest,report)
        self.assertEqual(modes,['off','balanced','strong','off','balanced','strong'])
        self.assertEqual(result['nativeRenderCount'],6)
        self.assertEqual(result['status'],'measured');self.assertFalse(result['passed'])
        self.assertEqual(len(result['cases']),2)
        self.assertTrue(result['headroom']['valid'])
        self.assertEqual(result['cleanOpusValidity']['total'],1)
        self.assertEqual(result['cases'][0]['filtered']['clippingCheckRate'],48000)
        self.assertFalse(result['cases'][0]['delays']['filtered']['valid'])
        self.assertEqual(result['cases'][0]['classification'],'filter-failed')
        self.assertIn('clean-filter:delay-calibration-invalid',result['cases'][0]['filterFailures'])
        self.assertEqual(len(retained),2)
        for _,_,payload in retained:
            self.assertEqual(len(payload),5)
            self.assertTrue(all(len(raw)==36*48000*2 for raw in payload.values()))


class HeadroomTests(unittest.TestCase):
    def test_one_scale_from_whole_corpus_preserves_every_snr_and_no_clipping(self):
        scope=headroom['plan'].__globals__
        speakers={'first':[np.ones(80)*1000]*3,'last':[np.ones(80)*60000]*3}
        noises=[np.ones(640)*850,np.r_[np.ones(639)*850,45000]]
        variants=((0,1.),(3,.25),(4,.0625))
        with patch.dict(scope,RATE=160):
            result=headroom['plan'](speakers,noises,variants)
        self.assertEqual(len(result['conditions']),12)
        self.assertEqual(result['ceilingPCM16'],30000)
        self.assertEqual(result['commonScale'],30000/result['wholeCorpusUnscaledPeak'])
        self.assertLess(result['commonScale'],1)
        self.assertTrue(all(r['clippedSamples']==r['cleanClippedSamples']==0 for r in result['conditions']))
        self.assertTrue(all(abs(r['floatSnrAfterDb']-r['floatSnrBeforeDb'])<1e-9 for r in result['conditions']))
        self.assertTrue(all(r['quantizationMaxAbsLSB']<1 for r in result['conditions']))
        self.assertLess(result['conditions'][0]['peakAfterCommonScale'],result['conditions'][0]['unscaledPeak'])

    def test_preflight_invalid_source_raises_before_any_native_loader(self):
        real_scope=harness['execute'].__globals__;loaded=[]
        def loader(path):
            name=Path(path).name;loaded.append(name)
            if name=='air-noise-reference.py':return core
            if name=='air-noise-headroom.py':return headroom
            if name=='external-air-av-probe.py':return {'pcm':lambda *args:np.full(4*48000,np.nan)}
            raise AssertionError('Native loader reached before source acceptance')
        args=input_args()
        report={'casesExpected':2}
        with patch.dict(real_scope,runpy=types.SimpleNamespace(run_path=loader),sys=types.SimpleNamespace(platform='linux'),
                VARIANTS=((0,.0625),),SPEAKERS={'node1':harness['SPEAKERS']['node1']},
                wave=types.SimpleNamespace(open=SyntheticWord)):
            with self.assertRaisesRegex(ValueError,'Nonfinite'):
                harness['execute'](args,{'recordedKeyboards':[{'name':'Typing_1.wav'}]},report)
        self.assertFalse(report['nativeExecuted']);self.assertEqual(report['nativeRenderCount'],0)
        self.assertNotIn('voice_transport.py',loaded)

    def test_projection_is_separate_from_rms_and_does_not_change_acceptance(self):
        a=np.sin(np.arange(4000)*2*np.pi/100)
        b=np.sin(np.arange(4000)*2*np.pi/100+1.2)
        rows=core['fixed_gain_rows'](b,a,[a,a,a],[0.],0,0)
        self.assertTrue(all(abs(row['diagnosticRmsGainDb'])<1e-10 for row in rows))
        self.assertTrue(all(row['projectionDb']==row['gainDb']<-6 for row in rows))
        self.assertTrue(all(row['diagnosticFixedCorrelation']<.55 for row in rows))
        import ast
        baseline=(HERE/'fixtures/noise-reference-v2.py').read_bytes()
        self.assertEqual(hashlib.sha256(baseline).hexdigest(),
                         'b4067d27c0aca4d6b07d3b954d3898fce797c0b0d20fcd996c59c050a4873f61')
        old=ast.parse(baseline)
        new=ast.parse((HERE/'air-noise-reference.py').read_text(encoding='utf-8'))
        for name in ('accept','speech_failures','noise_reduction','calibrate_delay'):
            first=next(n for n in old.body if isinstance(n,ast.FunctionDef) and n.name==name)
            second=next(n for n in new.body if isinstance(n,ast.FunctionDef) and n.name==name)
            self.assertEqual(ast.dump(first),ast.dump(second))


if __name__=='__main__':unittest.main()
