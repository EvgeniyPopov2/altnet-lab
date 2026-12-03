"""Pure pre/post capture, same-run repeat, fixed alignment and boundary tests."""
from pathlib import Path
import ast
import copy
import hashlib
import json
import runpy
from types import SimpleNamespace
import unittest

import numpy as np

HERE=Path(__file__).resolve().parent
stage=SimpleNamespace(**runpy.run_path(str(HERE/'air-noise-stage.py')))
runner=SimpleNamespace(**runpy.run_path(str(HERE/'air-noise-stage-runner.py')))
vad=runpy.run_path(str(HERE/'air-noise-vad.py'))
core=runpy.run_path(str(HERE/'air-noise-reference.py'))


class Render(unittest.TestCase):
    def fixtures(self,change_filter=False,change_codec=False,raise_encode=False):
        filters=[];codecs=[]
        class Filter:
            def __init__(self):self.library=None;self.closed=False;self.index=len(filters);filters.append(self)
            def configure(self,mode):self.mode=mode
            def process(self,pcm):
                values=np.frombuffer(pcm,'<i2').copy()
                if change_filter and self.index==2:values[0]+=1
                return values.tobytes()
            def reset(self):self.closed=True
        class Codec:
            def __init__(self,*,speech_budget):
                assert speech_budget is True
                self.closed=False;self.index=len(codecs);codecs.append(self)
            def encode(self,pcm):
                if raise_encode:raise ValueError('controlled codec failure')
                return pcm
            def decode(self,pcm):
                values=np.frombuffer(pcm,'<i2').copy();values//=2
                if change_codec and self.index==1:values[1]+=1
                return values.tobytes()
            def close(self):self.closed=True
        return {'MicrophoneFilter':Filter,'Opus':Codec},filters,codecs

    def render(self,**changes):
        native,filters,codecs=self.fixtures(**changes)
        source=np.arange(1920,dtype='<i2')
        proof={'renders':[],'parityRecords20ms':0}
        observer=SimpleNamespace(begin=lambda *_:None)
        values=stage.repeated_render(source,native,observer,proof,vad,22,'filtered',True,'balanced')
        return source,values,proof,filters,codecs

    def test_exact_prepost_retained_and_sequential_original_repeat(self):
        source,(pre,post,repeat_pre,repeat_post),proof,filters,codecs=self.render()
        np.testing.assert_array_equal(pre,source);np.testing.assert_array_equal(post,source//2)
        np.testing.assert_array_equal(repeat_pre,pre);np.testing.assert_array_equal(repeat_post,post)
        self.assertEqual(len(filters),3);self.assertEqual(len(codecs),2)
        self.assertTrue(all(f.closed for f in filters+codecs));self.assertEqual(proof['parityRecords20ms'],2)
        self.assertTrue(proof['renders'][0]['repeatDifferences']['preOpus']['byteEqual'])

    def test_repeat_filter_difference_is_quantified_not_hidden_by_whole_hash(self):
        _,_,proof,_,_=self.render(change_filter=True)
        result=proof['renders'][0]['repeatDifferences']['preOpus']
        self.assertFalse(result['byteEqual']);self.assertEqual(result['differentSamples'],2)
        self.assertEqual(result['differentRecords20ms'],2);self.assertEqual(result['maxAbsDifferenceLsb'],1)

    def test_codec_repeat_can_differ_with_identical_preopus(self):
        _,_,proof,_,_=self.render(change_codec=True)
        result=proof['renders'][0]['repeatDifferences']
        self.assertTrue(result['preOpus']['byteEqual']);self.assertFalse(result['postOpus']['byteEqual'])

    def test_actual_filter_and_codec_always_closed_on_failure(self):
        native,filters,codecs=self.fixtures(raise_encode=True)
        with self.assertRaises(ValueError):
            stage.native_pass(np.zeros(960,dtype='<i2'),native['MicrophoneFilter'],native['Opus'],'strong')
        self.assertTrue(filters[0].closed and codecs[0].closed)

    def test_codec_constructor_failure_still_releases_filter(self):
        native,filters,_=self.fixtures()
        def fail(**_):raise ValueError('controlled constructor failure')
        with self.assertRaises(ValueError):stage.native_pass(np.zeros(960,dtype='<i2'),native['MicrophoneFilter'],fail,'balanced')
        self.assertTrue(filters[0].closed)

    def test_difference_uses_wide_arithmetic_not_wrapping_pcm16(self):
        a=np.full(960,-32768,dtype='<i2');b=np.full(960,32767,dtype='<i2')
        result=stage.pcm_difference(a,b)
        self.assertEqual(result['maxAbsDifferenceLsb'],65535);self.assertEqual(result['rmsDifferenceLsb'],65535.)
        with self.assertRaises(ValueError):stage.pcm_difference(a,b[:-1])


class Alignment(unittest.TestCase):
    def test_source_pre_post_use_two_clean_delays_without_optimizing_parts(self):
        rng=np.random.default_rng(42)
        words=[rng.integers(-3000,3000,4000).astype(float) for _ in range(3)]
        starts=[1.5+4*i for i in range(9)]
        raw=np.zeros(36*16000,dtype='<i2')
        for i,start in enumerate(starts):raw[round(start*16000):round(start*16000)+4000]=words[i%3]
        clean=np.repeat(raw,3);pre_delay=320;codec_delay=101
        pre=np.r_[np.zeros(pre_delay*3,dtype='<i2'),clean[:-pre_delay*3]]
        post=np.r_[np.zeros(codec_delay*3,dtype='<i2'),pre[:-codec_delay*3]]//2
        rows=stage.stage_rows(core,words,starts,clean,clean,pre,pre,post,post,pre_delay,codec_delay)
        self.assertEqual(len(rows['noisyPreToNoisyPostOpus']),36)
        for row in rows['noisyPreToNoisyPostOpus']:
            self.assertAlmostEqual(row['gainDb'],-6.0206,delta=.003)
            self.assertAlmostEqual(row['diagnosticFixedCorrelation'],1.,delta=.00001)
        # A wrong stage delay must damage the metric; there is no per-part rescue search.
        wrong=stage.stage_rows(core,words,starts,clean,clean,pre,pre,post,post,pre_delay,codec_delay+3)
        self.assertLess(wrong['noisyPreToNoisyPostOpus'][0]['diagnosticFixedCorrelation'],.1)

    def test_negative_projection_retained_as_signed_linear_not_loudness_loss(self):
        words=[np.tile(np.arange(-100,100,dtype=float),20)]*3;starts=[1.5+4*i for i in range(9)]
        raw=np.zeros(36*16000,dtype='<i2')
        for start in starts:raw[round(start*16000):round(start*16000)+4000]=words[0]
        clean=np.repeat(raw,3)
        rows=stage.stage_rows(core,words,starts,clean,clean,clean,clean,-clean,-clean,0,0)
        row=rows['noisyPreToNoisyPostOpus'][0]
        self.assertIsNone(row['gainDb']);self.assertEqual(row['signedProjectionLinear'],-1)
        self.assertEqual(row['diagnosticRmsGainDb'],0)


class Evidence(unittest.TestCase):
    def report(self):
        return {'status':'measured','diagnosticValid':True,'accepted':False,'mixingPolicyChanged':False,
            'full56AcceptanceExecuted':False,'sameRunObservationComplete':True,'historicalBaselineParity':True,
            'stageAttributionValid':True,'cases':[{'case':i,'baselineParity':True} for i in stage.CASES],
            'nativeProof':{'parityRecords20ms':28800,'renders':[{'repeatDifferences':{
                'preOpus':{'byteEqual':True},'postOpus':{'byteEqual':True}}} for _ in range(32)]},
            'pcmEvidence':[{}]*80,'vadTrace':[{'frames':[None]*3600} for _ in range(16)]}

    def test_historical_mismatch_is_not_relabelled_success(self):
        report=self.report();child={'exitCode':0,'terminationReason':None}
        self.assertTrue(runner.complete(report,child))
        report['historicalBaselineParity']=False;report['cases'][0]['baselineParity']=False
        self.assertFalse(runner.complete(report,child));self.assertTrue(report['sameRunObservationComplete'])

    def test_no_pass_on_repeat_change_missing_pcm_or_calibration(self):
        for defect in ('repeat','pcm','calibration','capture','exit'):
            with self.subTest(defect=defect):
                report=self.report();child={'exitCode':0,'terminationReason':None}
                if defect=='repeat':report['nativeProof']['renders'][0]['repeatDifferences']['postOpus']['byteEqual']=False
                if defect=='pcm':report['pcmEvidence'].pop()
                if defect=='calibration':report['stageAttributionValid']=False
                if defect=='capture':report['sameRunObservationComplete']=False
                if defect=='exit':child['exitCode']=1
                self.assertFalse(runner.complete(report,child))

    def test_fixed_source_reference_and_original_observer_stay_pinned(self):
        ref=json.loads((HERE/'fixtures/air-noise-stage-reference.json').read_text())
        self.assertEqual([r['case'] for r in ref['cases']],list(stage.CASES))
        self.assertEqual([r['mode'] for r in ref['cases']],['balanced','strong']*4)
        self.assertTrue(all(r['historicalClassification']=='source-control-invalid' for r in ref['cases'] if r['case'] in (26,27)))
        self.assertFalse(ref['previousObservationHistoricalParityPassed'])
        self.assertEqual(stage.sha(HERE/'air-noise-vad.py'),stage.VAD_SHA)
        self.assertEqual(stage.sha(HERE/'fixtures/air-noise-vad.c'),ref['observerSourceSha256'])

    def test_cpu_metadata_includes_capabilities_not_private_fields(self):
        result=stage.cpu_metadata('vendor_id : GenuineIntel\nmodel name : Intel(R) Xeon(R) CPU @ 2.80GHz\nflags : sse2 avx fma\nserial : PRIVATE\nhostname : PRIVATE\n\nprocessor : 1')
        self.assertEqual(result['flags'],['avx','fma','sse2']);self.assertNotIn('PRIVATE',json.dumps(result))
        with self.assertRaises(ValueError):stage.cpu_metadata('flags : a/private/path')

    def test_full_numeric_and_wav_artifact_fit_fixed_caps(self):
        values=[.527345123456789,12.,.9876543210987654,.2345678901234567,32767.98765432109,
            18123.12345678901,29123.98765432109,-.9876543210987654,17123.12345678901,-1234.123456789012]
        report={'vadTrace':[{'frames':[values]*3600} for _ in range(16)],'remainingMetadataEnvelope':'x'*(4<<20)}
        self.assertLess(len(json.dumps(report,separators=(',',':'),allow_nan=False).encode())+1,16<<20)
        maximum=80*(12*48000*2+44)+(16<<20)+4*(4<<20)+(1<<20)+65536
        self.assertLess(maximum,128<<20)
        tree=ast.parse((HERE/'air-noise-stage.py').read_text())
        calls=[n for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='dump']
        self.assertEqual(len(calls),1)
        self.assertEqual({k.arg:ast.literal_eval(k.value) for k in calls[0].keywords},{'separators':(',',':'),'allow_nan':False})


if __name__=='__main__':unittest.main()
