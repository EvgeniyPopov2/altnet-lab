"""Pure gain safety, original pipeline parity and unchanged full56 criteria tests."""
from pathlib import Path
import ast
import copy
import json
import runpy
from types import SimpleNamespace
import unittest

import numpy as np

HERE=Path(__file__).resolve().parent
driver=SimpleNamespace(**runpy.run_path(str(HERE/'air-noise-codec.py')))
runner=SimpleNamespace(**runpy.run_path(str(HERE/'air-noise-codec-runner.py')))


class Gain(unittest.TestCase):
    def signal(self,peak=1000):return np.full(36*48000,peak,dtype='<i2')

    def test_constant_whole_capture_gain_is_bounded_by_late_peak(self):
        raw=self.signal();raw[-1]=20000
        gain,peak=driver.actual_gain(raw,16)
        self.assertEqual((gain,peak),(1.5,20000));self.assertEqual(raw[0],1000)
        self.assertEqual(driver.actual_gain(raw,1)[0],1)

    def test_existing_large_peak_is_not_attenuated_or_clipped(self):
        raw=self.signal(31000)
        self.assertEqual(driver.actual_gain(raw,16)[0],1)
        self.assertEqual(driver.actual_gain(raw,1)[0],1)

    def test_gain4_and16_are_actual_when_safe_and_silence_finite(self):
        for requested in (1,4,16):self.assertEqual(driver.actual_gain(self.signal(100),requested)[0],requested)
        self.assertEqual(driver.actual_gain(self.signal(0),16),(16,0))

    def test_input_clipping_and_unsupported_gain_fail_closed(self):
        for value in (32767,-32768):
            with self.assertRaises(ValueError):driver.actual_gain(self.signal(value),4)
        for value in (0,True,4.,32):
            with self.assertRaises(ValueError):driver.actual_gain(self.signal(),value)

    def codec(self,fail=False):
        instances=[]
        class Codec:
            def __init__(self,*,speech_budget):assert speech_budget;self.closed=False;instances.append(self)
            def encode(self,pcm):
                if fail:raise ValueError('controlled codec failure')
                return pcm
            def decode(self,pcm):return pcm
            def close(self):self.closed=True
        return Codec,instances

    def test_codec_input_scaled_and_exact_inverse_for_identity_codec(self):
        raw=np.tile(np.arange(-480,480,dtype='<i2'),1800);factory,instances=self.codec()
        post,proof=driver.encoded_capture(raw,16,factory)
        np.testing.assert_array_equal(raw,post);self.assertEqual(proof['encodedPeakLsb'],7680)
        self.assertTrue(instances[0].closed);self.assertEqual(proof['gainTransitionsWithinCapture'],0)

    def test_bad_amplification_rejected_without_saturating_samples(self):
        factory,instances=self.codec()
        with self.assertRaises(ValueError):driver.encoded_capture(self.signal(20000),4,factory)
        self.assertTrue(instances[0].closed)

    def test_codec_closed_if_encoding_raises(self):
        factory,instances=self.codec(True)
        with self.assertRaises(ValueError):driver.encoded_capture(self.signal(),1,factory)
        self.assertTrue(instances[0].closed)

    def test_decoded_clipping_is_counted_before_inverse_can_hide_it(self):
        class SaturatingCodec:
            def __init__(self,**_):pass
            def encode(self,pcm):return b'packet'
            def decode(self,packet):return np.full(960,32767,dtype='<i2').tobytes()
            def close(self):pass
        output,proof=driver.encoded_capture(self.signal(1),4,SaturatingCodec)
        self.assertEqual(int(output.max()),8192)
        self.assertEqual(proof['decodedClippedSamplesBeforeInverse'],36*48000)


class Scope(unittest.TestCase):
    def test_only_nested_render_changes_in_actual_full56_ast(self):
        source=(HERE/'air-noise-offline.py').read_text(encoding='utf-8')
        old=ast.parse(source);new=driver.transform(source)
        def strip(tree):
            execute=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='execute')
            render=next(n for n in execute.body if isinstance(n,ast.FunctionDef) and n.name=='render')
            render.body=[ast.Pass()];return ast.dump(tree,include_attributes=False)
        self.assertEqual(strip(old),strip(new))
        with self.assertRaises(ValueError):driver.transform(source.replace('minimum=min(gains)','minimum=max(gains)'))

    def test_original_filter_and_codec_baseline_exact(self):
        filters=[];codecs=[]
        class Filter:
            def __init__(self):self.closed=False;filters.append(self)
            def configure(self,mode):self.mode=mode
            def process(self,pcm):return pcm
            def reset(self):self.closed=True
        class Codec:
            def __init__(self,*,speech_budget):assert speech_budget;self.closed=False;codecs.append(self)
            def encode(self,pcm):return pcm
            def decode(self,pcm):return pcm
            def close(self):self.closed=True
        native={'MicrophoneFilter':Filter,'Opus':Codec}
        report={'nativeRenderCount':0,'codecExperiment':{'renders':[],'sameRunOriginalExactRecords20ms':0}}
        signal=np.zeros(36*48000,dtype='<i2');signal[48000]=9000
        output,_=driver.Renderer(1)(signal,'balanced',native,report)
        np.testing.assert_array_equal(signal,output)
        self.assertEqual(report['codecExperiment']['sameRunOriginalExactRecords20ms'],1800)
        self.assertEqual(len(filters),2);self.assertEqual(len(codecs),2);self.assertTrue(all(x.closed for x in filters+codecs))


class Gates(unittest.TestCase):
    def result(self,gain=1):
        row={'mode':'balanced','inputSha256':'a','preOpusSha256':'b','requestedGain':gain,'actualGain':gain,
            'encodedRecords20ms':1800,'encodedPacketMaxBytes':64,'encodedPeakLsb':30000,'gainTransitionsWithinCapture':0,
            'decodedClippedSamplesBeforeInverse':0,
            'sameRunOriginalPreExact':True,'sameRunOriginalPostExact':True}
        return {'status':'measured','passed':False,'nativeRenderCount':126,'casesExpected':56,
            'cases':[{'case':i,'passed':False,'classification':'filter-failed','sourceControlFailures':[],'filterFailures':['failure']} for i in range(56)],
            'headroom':{'commonScale':.8},'criteriaSha256':'frozen',
            'codecExperiment':{'requestedGain':gain,'filterChanged':False,'codecBudgetChanged':False,
                'offlineOracleNotRealtimeAgc':True,'sameRunOriginalExactRecords20ms':226800,
                'renders':[copy.deepcopy(row) for _ in range(126)]}}

    def test_quality_fail_is_valid_experiment_but_never_acceptance(self):
        r=self.result();child={'exitCode':1,'terminationReason':None}
        self.assertTrue(runner.complete(r,child,1))
        self.assertFalse(runner.complete(r,{**child,'exitCode':0},1))

    def test_false_complete_clipping_missing_parity_or_unknown_gain_rejected(self):
        for defect in ('count','pre','post','clipping','gain','bool','budget','falsepass','timeout'):
            with self.subTest(defect=defect):
                r=self.result();child={'exitCode':1,'terminationReason':None};p=r['codecExperiment'];row=p['renders'][0]
                if defect=='count':p['renders'].pop()
                if defect=='pre':row['sameRunOriginalPreExact']=False
                if defect=='post':row['sameRunOriginalPostExact']=False
                if defect=='clipping':row['encodedPeakLsb']=32767
                if defect=='gain':row['actualGain']=float('nan')
                if defect=='bool':r['passed']=True;child['exitCode']=0
                if defect=='budget':p['codecBudgetChanged']=True
                if defect=='falsepass':r['status']='failed-or-inconclusive'
                if defect=='timeout':child['terminationReason']='timeout'
                self.assertFalse(runner.complete(r,child,1))

    def test_filter_mismatch_aborts_cross_variant_comparison(self):
        results={g:self.result(g) for g in (1,4,16)}
        reference={'historicalRenders':[{'inputSha256':'a','outputSha256':'OLD'} for _ in range(126)],'historicalCases':[]}
        answer=runner.compare(results,reference)
        self.assertFalse(answer['accepted']);self.assertFalse(answer['historicalFailureResolved'])
        self.assertFalse(answer['historicalBaselineParity'][0]['preOpusExact'])
        results[16]['codecExperiment']['renders'][0]['preOpusSha256']='different'
        with self.assertRaises(ValueError):runner.compare(results,reference)

    def test_regression_is_not_hidden_by_count_improvement(self):
        results={g:self.result(g) for g in (1,4,16)}
        results[1]['cases'][0].update(passed=True,classification='passed',filterFailures=[])
        for i in range(1,56):results[4]['cases'][i].update(passed=True,classification='passed',filterFailures=[])
        reference={'historicalRenders':[{'inputSha256':'a','outputSha256':'b'} for _ in range(126)],'historicalCases':[]}
        result=runner.compare(results,reference)['comparisons'][0]
        self.assertEqual(result['regressionCases'],[0]);self.assertFalse(result['candidateQualityPassed'])

    def test_new_failed_criterion_is_reported_even_if_case_already_failed(self):
        results={g:self.result(g) for g in (1,4,16)}
        results[4]['cases'][22]['filterFailures'].append('filtered:speech:part-1')
        reference={'historicalRenders':[{'inputSha256':'a','outputSha256':'b'} for _ in range(126)],'historicalCases':[]}
        result=runner.compare(results,reference)['comparisons'][0]
        self.assertEqual(result['regressionCases'],[22])
        self.assertEqual(result['changes'][0]['newFilterFailures'],['filtered:speech:part-1'])

    def test_acoustic_pass_cannot_hide_decoder_saturation(self):
        results={g:self.result(g) for g in (1,4,16)}
        results[4]['passed']=True
        for row in results[4]['cases']:row.update(passed=True,classification='passed',filterFailures=[])
        results[4]['codecExperiment']['renders'][0]['decodedClippedSamplesBeforeInverse']=1
        reference={'historicalRenders':[{'inputSha256':'a','outputSha256':'b'} for _ in range(126)],'historicalCases':[]}
        result=runner.compare(results,reference)['comparisons'][0]
        self.assertTrue(result['full56Passed']);self.assertFalse(result['normalizationValid']);self.assertFalse(result['candidateQualityPassed'])


if __name__=='__main__':unittest.main()
