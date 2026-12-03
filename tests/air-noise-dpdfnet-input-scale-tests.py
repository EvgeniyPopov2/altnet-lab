"""Pure negative controls; no model, native DSP, network, or virtual machine."""
from pathlib import Path
import ast
import copy
import hashlib
import json
import runpy
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

HERE=Path(__file__).resolve().parent
D=runpy.run_path(str(HERE/'air-noise-dpdfnet-input-scale.py'))
R=runpy.run_path(str(HERE/'air-noise-dpdfnet-input-scale-runner.py'))
B=runpy.run_path(str(HERE/'air-noise-dpdfnet.py'))
S=runpy.run_path(str(HERE/'air-noise-dpdfnet-stream.py'))
OLD_TESTS=runpy.run_path(str(HERE/'air-noise-dpdfnet-tests.py'))


def result(variant):
    value=OLD_TESTS['result']('rnnoise' if variant=='rnnoise' else 'dpdfnet-2')
    gain=R['INPUT_GAINS'][variant]
    value.update(variant=variant,caseIds=list(D['PILOT_CASES']),fixedInputGain=gain,
        inverseBeforeMakeup=True,inputScaleUsesFutureSamples=False,inputClamping=False,
        inputScaleAutomaticGain=False,inputRoundtripControl=D['input_roundtrip_control'](gain))
    value['codecGainPositionControl']['inputScaleGain']=gain
    parity=16 if variant=='dpdfnet-2' else 0
    value['nativeProof'].update(originalDpdf2ParityRenders=parity,originalDpdf2RawModelParityRenders=parity,
        originalDpdf2ParityRecordsPreAndPost=parity*1808*2,originalDpdf2ParitySeconds=.1)
    for row in value['cases']:row['case']=D['PILOT_CASES'][row['case']]
    for row in value['nativeProof']['renders']:
        row['case']=D['PILOT_CASES'][row['case']]
        if variant!='rnnoise' and row['branch'] in ('clean-filter','filtered'):
            data={'inputScaleGain':gain,'inverseOutputGain':1/gain,'inputFloatSamples':1735680,
                'rawScaledOutputSamples':1735200,'scaledInputAboveUnitSamples':0,
                'allFloatsFinite':True,'exactInputFloatRoundtrip':True,'inputClamping':False,
                'inversePosition':'before-fixed-makeup-before-pcm16-before-Opus',
                'rawScaledModelOutputSha256':str(int(gain))[-1]*64}
            for name in ('inputFloatPeak','scaledInputFloatPeak','rawScaledOutputFloatPeak','inverseOutputFloatPeak',
                    'source36sInputFloatPeak','source36sScaledInputFloatPeak',
                    'source36sRawScaledOutputFloatPeak','source36sInverseOutputFloatPeak'):data[name]=.1
            row['numericLevels']['inputScale']=data
            row['numericLevels'].update(rawModelOutputSha256Domain='after-input-inverse-before-fixed-makeup',
                rawFloatPeakDomain='after-input-inverse-before-fixed-makeup')
    return value


def comparison():
    return {v:result(v) for v in R['VARIANTS']},{v:dict(exitCode=0,terminationReason=None) for v in R['VARIANTS']}


class ScaleTests(unittest.TestCase):
    def test_exact_pilot_and_all_inherited_processing_guards(self):
        self.assertEqual(D['PILOT_CASES'],(0,1,22,23,26,27,54,55))
        self.assertEqual(R['shard_cases'](0),list(D['PILOT_CASES']))
        for bad in (True,-1,1,'0',0.0):
            for f in (D['shard_cases'],R['shard_cases']):
                with self.assertRaises(ValueError):f(bad)
        pins={'air-noise-dpdfnet.py':'21f43c21dac26fcb89a51ec7afd21f9b4922f4163cebd3a83ec2af771ffb75e0',
            'air-noise-dpdfnet-runner.py':'2d68f689356b08ec83944e10f618d2a7c531fcef5012ca7905e891eb13b4c031',
            'air-noise-dpdfnet-stream.py':'075913a4120f09cb8e3a6191926aa03fddcbd7f194c2b93441c5d60cbde7345e',
            'fixtures/air-noise-dpdfnet-full56-reference.json':'3ec6532be9dbd16ab285967705538903686caf1b6d7cdfa85814f994158056f0'}
        for name,digest in pins.items():self.assertEqual(hashlib.sha256((HERE/name).read_bytes()).hexdigest(),digest)
        baseline=ast.parse((HERE/'air-noise-dpdfnet.py').read_bytes())
        current=ast.parse((HERE/'air-noise-dpdfnet-input-scale.py').read_bytes())
        def guarded(tree):
            nodes={n.name:n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.ClassDef))}
            selected=[nodes[n] for n in ('native_render','original_interleaved','calibrate_with_tail',
                'pre_opus_measurement','write_wave','FixedMakeupStream','pcm_statistics')]
            selected.append(next(n for n in nodes['run'].body if isinstance(n,ast.For)
                and isinstance(n.target,ast.Name) and n.target.id=='ref'))
            return [ast.dump(n,include_attributes=False) for n in selected]
        self.assertEqual(guarded(baseline),guarded(current))
        mutant=copy.deepcopy(current)
        render=next(n for n in mutant.body if getattr(n,'name',None)=='native_render')
        call=next(n for n in ast.walk(render) if isinstance(n,ast.Call)
            and isinstance(n.func,ast.Attribute) and n.func.attr=='encode')
        call.args=[ast.Constant(b'changed')]
        self.assertNotEqual(guarded(baseline),guarded(mutant))

    def test_gain1_forwards_exact_current_arrays(self):
        samples=np.linspace(-.9,.9,480,dtype=np.float32);output=np.ones(480,np.float32)*.1
        calls=[]
        class Stream:
            def process(self,x,sample_rate):calls.append(x);return output
            def reset(self):pass
        model=D['InputScaleStream'](Stream(),1.)
        self.assertIs(model.process(samples,48000),output)
        self.assertIs(calls[0],samples)
        self.assertEqual(model.metrics['inputFloatSamples'],480)

    def test_input_scale_inverse_before_makeup_no_input_clamp_or_mutation(self):
        samples=np.linspace(-.9,.9,480,dtype=np.float32);before=samples.copy();seen=[]
        class Nonlinear:
            def process(self,x,sample_rate):seen.append(x.copy());return x*x
            def reset(self):pass
        for gain in (4.,16.):
            inner=D['InputScaleStream'](Nonlinear(),gain)
            outer=D['FixedMakeupStream'](inner,2.)
            actual=outer.process(samples,48000)
            expected=(samples*np.float32(gain))**2/np.float32(gain)*np.float32(2.)
            np.testing.assert_array_equal(actual,expected)
            np.testing.assert_array_equal(seen[-1],samples*np.float32(gain))
            self.assertGreater(inner.metrics['scaledInputAboveUnitSamples'],0)
            self.assertGreater(inner.metrics['scaledInputFloatPeak'],1.)
            np.testing.assert_array_equal(samples,before)
            self.assertFalse(np.array_equal(actual,samples*samples*2.))

    def test_full_pcm16_float_roundtrip_and_native_codec_order_with_spy(self):
        class Codec:
            def __init__(self,**kw):pass
            def encode(self,x):return x
            def decode(self,x):return (np.frombuffer(x,'<i2')//7).astype('<i2').tobytes()
            def close(self):pass
        class Off:
            def configure(self,mode):self.mode=mode
            def process(self,x):return x
            def reset(self):pass
        for gain in (1.,4.,16.):
            proof=D['input_roundtrip_control'](gain)
            self.assertEqual(proof['pcm16Values'],65536)
            self.assertEqual(proof['originalSha256'],proof['roundtripSha256'])
            control=D['codec_position_control']({'Opus':Codec,'MicrophoneFilter':Off},S,2.,gain)
            self.assertTrue(control['exactPreAndPost']);self.assertEqual(control['inputScaleGain'],gain)

    def test_bad_gain_nonfinite_model_or_wrong_hop_rejected(self):
        echo=SimpleNamespace(process=lambda x,sample_rate:x,reset=lambda:None)
        for gain in (0,-1,2,True,False,float('nan'),float('inf'),'4'):
            with self.assertRaises(ValueError):D['InputScaleStream'](echo,gain)
        for bad in (np.ones(479,np.float32),np.ones(480,np.float64),np.full(480,np.nan,np.float32)):
            with self.assertRaises(ValueError):D['InputScaleStream'](echo,4.).process(bad,48000)
        for bad in (np.full(480,np.inf,np.float32),np.ones(479,np.float32),np.ones(480,np.float64)):
            stream=SimpleNamespace(process=lambda *a,**kw:bad)
            with self.assertRaises(ValueError):D['InputScaleStream'](stream,4.).process(np.zeros(480,np.float32),48000)

    def test_causal_prefix_original_upstream_state_and_empty_hop_retained(self):
        a,b=OLD_TESTS['original_stream'](),OLD_TESTS['original_stream']()
        x,y=D['InputScaleStream'](a,4.),D['InputScaleStream'](b,4.)
        for i in range(5):
            values=np.full(480,.03*(i+1),np.float32)
            one,two=x.process(values,48000),y.process(values,48000)
            np.testing.assert_array_equal(one,two)
            self.assertEqual(len(one),0 if i==0 else 480)
        x.process(np.full(480,.9,np.float32),48000)
        self.assertEqual(y.hops,5)

    def test_no_hidden_output_clip_and_actual_adapter_clips_counted(self):
        stream=SimpleNamespace(process=lambda x,sample_rate:np.full(480,4.,np.float32),reset=lambda:None)
        model=D['InputScaleStream'](stream,4.);makeup=D['FixedMakeupStream'](model,2.)
        p=OLD_TESTS['proof']();pcm=S['FrameAdapter'](makeup,p).process(bytes(1920))
        self.assertEqual(model.metrics['rawScaledOutputFloatPeak'],4.)
        self.assertEqual(model.metrics['inverseOutputFloatPeak'],1.)
        self.assertEqual(makeup.metrics['afterGainFloatPeak'],2.)
        self.assertEqual(p['preSaturationSamples'],960)
        self.assertTrue(np.all(np.frombuffer(pcm,'<i2')==32767))

    def test_all_exact_controls_valid_even_if_acoustic_quality_failed(self):
        results,runs=comparison();value=R['compare'](results,runs)
        self.assertTrue(value['diagnosticValid']);self.assertFalse(value['accepted'])
        self.assertFalse(any(value['allEightQualityPassed'].values()))
        self.assertFalse(value['rawModelEqualityAcrossInputGainsRequired'])
        self.assertTrue(value['input1OriginalDpdf2Parity'])

    def test_missing_original_dpdf2_same_run_or_input_roundtrip_fails(self):
        for field in ('originalDpdf2ParityRenders','originalDpdf2RawModelParityRenders','originalDpdf2ParityRecordsPreAndPost'):
            results,runs=comparison();results['dpdfnet-2']['nativeProof'][field]-=1
            self.assertFalse(R['compare'](results,runs)['diagnosticValid'])
        for field in ('exactFloatRoundtrip','exactPcmRoundtrip','originalSha256','roundtripSha256'):
            results,runs=comparison();results['dpdfnet-input4']['inputRoundtripControl'][field]=False
            self.assertFalse(R['compare'](results,runs)['diagnosticValid'])

    def test_missing_clipping_finite_inputs_or_inverse_position_rejected(self):
        mutations=[lambda r:r.update(fixedInputGain=8),lambda r:r.update(inputClamping=True),
            lambda r:r.update(inverseBeforeMakeup=False),
            lambda r:r['nativeProof']['renders'][2]['numericLevels']['inputScale'].update(allFloatsFinite=False),
            lambda r:r['nativeProof']['renders'][2]['numericLevels']['inputScale'].update(scaledInputFloatPeak=float('nan')),
            lambda r:r['nativeProof']['renders'][2]['numericLevels']['inputScale'].update(inversePosition='after-Opus'),
            lambda r:r['nativeProof']['renders'][2]['numericLevels']['postOpus'].pop('clippedSamples'),
            lambda r:r['nativeProof']['renders'][2]['numericLevels'].pop('rawFloatPeakDomain'),
            lambda r:r['nativeProof']['renders'][2]['numericLevels'].update(rawModelOutputSha256Domain='direct-model-output'),
            lambda r:r['nativeProof']['renders'][2]['numericLevels']['inputScale'].update(inputFloatSamples=1728000)]
        for mutate in mutations:
            results,runs=comparison();mutate(results['dpdfnet-input16'])
            self.assertFalse(R['compare'](results,runs)['diagnosticValid'])

    def test_input_off_controls_and_missing_or_duplicate_case_rejected(self):
        mutations=[lambda r:r['nativeProof']['renders'][0].update(inputSha256='changed'),
            lambda r:r['nativeProof']['renders'][1].update(outputSha256='changed'),
            lambda r:r['cases'][0].update(cleanOpus={'changed':True}),
            lambda r:r['cases'].pop(),lambda r:r['cases'][1].update(case=0),
            lambda r:r.update(referenceSha256='different'),lambda r:r.update(qaSourceCommit='b'*40)]
        for mutate in mutations:
            results,runs=comparison();mutate(results['dpdfnet-input4'])
            self.assertFalse(R['compare'](results,runs)['diagnosticValid'])

    def test_clipping_is_valid_negative_measurement_never_quality_pass(self):
        results,runs=comparison();v=results['dpdfnet-input16']
        for case in v['cases']:case.update(passed=True,filterFailures=[],classification='passed')
        v['nativeProof']['renders'][2]['numericLevels']['postOpus']['clippedSamples']=1
        v.update(makeupLevelValid=False,allEightQualityPassed=False)
        out=R['compare'](results,runs)
        self.assertTrue(out['diagnosticValid']);self.assertFalse(out['allEightQualityPassed']['dpdfnet-input16'])
        v['allEightQualityPassed']=True
        self.assertFalse(R['compare'](results,runs)['diagnosticValid'])

    def test_baseline_parity_implemented_in_actual_render_before_verdict(self):
        tree=ast.parse((HERE/'air-noise-dpdfnet-input-scale.py').read_bytes())
        run=next(n for n in tree.body if getattr(n,'name',None)=='run')
        render=next(n for n in run.body if getattr(n,'name',None)=='render')
        parity=next(n for n in render.body if isinstance(n,ast.If) and "dpdfnet-2" in ast.unparse(n.test))
        self.assertIn("FixedMakeupStream(factory.create(), 2.0)",ast.unparse(parity))
        self.assertEqual(sum(isinstance(n,ast.Call) and isinstance(n.func,ast.Name)
            and n.func.id=='exact_records' for n in ast.walk(parity)),2)
        self.assertIn('scaled_model.raw_digest.hexdigest()',ast.unparse(parity))

    def test_same_timeout_offline_and_artifact_budget(self):
        self.assertEqual(R['MAX_SECONDS'],1050);self.assertEqual(R['ARTIFACT_LIMIT'],128<<20)
        workflow=(HERE.parent/'.github/workflows/noise-dpdfnet-input-scale.yml').read_text(encoding='utf-8')
        self.assertIn('timeout-minutes: 20',workflow);self.assertIn('--source-commit "$GITHUB_SHA"',workflow)
        runner=(HERE/'air-noise-dpdfnet-input-scale-runner.py').read_text(encoding='utf-8')
        self.assertIn("timeout=420,deadline=deadline,memory_limit=True",runner)
        self.assertIn("['unshare','--user','--map-root-user','--net','--']",runner)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for i in range(128):(root/str(i)).write_bytes(b'')
            report={'status':'complete','diagnosticValid':True}
            self.assertFalse(R['stage'](root,report))
            self.assertFalse(report['diagnosticValid'])

    def test_summary_is_included_in_artifact_quota(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);report={'status':'complete','diagnosticValid':True,'oversized':'x'*65536}
            self.assertFalse(R['stage'](root,report))
            self.assertFalse(report['diagnosticValid'])
            self.assertLess((root/'artifact/run.json').stat().st_size,65536)


if __name__=='__main__':unittest.main()
