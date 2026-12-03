"""Pure causal/sample/coverage negatives; no model, device or network."""
from pathlib import Path
import ast,copy,hashlib,json,runpy,unittest
from types import SimpleNamespace
import numpy as np
HERE=Path(__file__).resolve().parent
D=runpy.run_path(str(HERE/'air-noise-dpdfnet-phase-ensemble.py'))
R=runpy.run_path(str(HERE/'air-noise-dpdfnet-phase-ensemble-runner.py'))
S=runpy.run_path(str(HERE/'air-noise-dpdfnet-stream.py'))
OLD=runpy.run_path(str(HERE/'air-noise-dpdfnet-tests.py'))


def result(variant):
    value=OLD['result']('rnnoise' if variant=='rnnoise' else 'dpdfnet-2')
    offsets=R['PHASE_OFFSETS'][variant];count=len(offsets)
    value.update(variant=variant,caseIds=list(D['PILOT_CASES']),phaseOffsets=list(offsets),
        phaseBranches=count,extraDelaySamples=max(offsets),phaseUsesFutureSamples=False,
        phaseDryBlend=False,phaseAutomaticGain=False,phaseAlignmentControl=D['phase_alignment_control'](offsets))
    parity=16 if variant=='dpdfnet-2' else 0
    value['nativeProof'].update(originalDpdf2ParityRenders=parity,originalDpdf2RawModelParityRenders=parity,
        originalDpdf2ParityRecordsPreAndPost=parity*1808*2,originalDpdf2ParitySeconds=.1)
    for row in value['cases']:
        row['case']=D['PILOT_CASES'][row['case']]
        row['sourceControlFailures']=[]
    for row in value['nativeProof']['renders']:
        row['case']=D['PILOT_CASES'][row['case']]
        if variant!='rnnoise' and row['branch'] in ('clean-filter','filtered'):
            n=row['numericLevels']
            n.update(rawModelOutputSha256Domain='after-phase-alignment-average-before-fixed-makeup',
                rawFloatPeakDomain='after-phase-alignment-average-before-fixed-makeup')
            n['phaseEnsemble']={'phaseOffsets':list(offsets),'branches':count,
                'extraDelaySamples':max(offsets),'fifoSamples':count*max(offsets),
                'inputSamples':1735680,'outputSamples':1735200,'branchHops':[3616]*count,
                'branchOutputSamples':[1735200]*count,'allFloatsFinite':True,
                'dryBlend':False,'automaticGain':False,'futureInput':False,
                'inputFloatPeak':.1,'outputFloatPeak':.1,'weights':[1./count]*count,
                'branchOutputSha256':['b'*64]*count,'alignedMeanSha256':n['rawModelOutputSha256']}
    return value


def comparison():
    return {v:result(v) for v in R['VARIANTS']},{v:dict(exitCode=0,terminationReason=None) for v in R['VARIANTS']}


class PhaseTests(unittest.TestCase):
    def test_exact_pilot_original_upstream_and_unchanged_acoustic_loop(self):
        self.assertEqual(D['PILOT_CASES'],(0,1,22,23,26,27,54,55))
        for bad in (True,1,-1,'0',0.0):
            for f in (D['shard_cases'],R['shard_cases']):
                with self.assertRaises(ValueError):f(bad)
        self.assertEqual(hashlib.sha256((HERE/'air-noise-dpdfnet-stream.py').read_bytes()).hexdigest(),
            '075913a4120f09cb8e3a6191926aa03fddcbd7f194c2b93441c5d60cbde7345e')
        def guarded(raw):
            nodes={n.name:n for n in ast.parse(raw).body if isinstance(n,(ast.FunctionDef,ast.ClassDef))}
            selected=[nodes[n] for n in ('native_render','original_interleaved','calibrate_with_tail',
                'pre_opus_measurement','write_wave','FixedMakeupStream','pcm_statistics')]
            selected.append(next(n for n in nodes['run'].body if isinstance(n,ast.For)
                and isinstance(n.target,ast.Name) and n.target.id=='ref'))
            return [ast.dump(n,include_attributes=False) for n in selected]
        before=(HERE/'air-noise-dpdfnet-input-scale.py').read_bytes()
        after=(HERE/'air-noise-dpdfnet-phase-ensemble.py').read_bytes()
        self.assertEqual(guarded(before),guarded(after))
        self.assertNotEqual(guarded(before),guarded(after.replace(b'codec.encode(pcm)',b'codec.encode(bytes(1920))')))

    def test_all_samples_causal_alignment_and_reset_for_every_geometry(self):
        for offsets in ((0,),(0,240)):
            value=D['phase_alignment_control'](offsets)
            self.assertTrue(value['sampleExactAlignment']);self.assertTrue(value['resetExact'])
            self.assertEqual(value['fixedExtraDelaySamples'],max(offsets))

    def test_no_output_alignment_mutant_fails_real_control(self):
        scope=D['phase_alignment_control'].__globals__
        original=scope['PhaseEnsembleStream']
        class Bad(original):
            def _reset_fifos(self):
                super()._reset_fifos();self.outputs=[np.empty(0,np.float32) for _ in self.offsets]
        from unittest.mock import patch
        with patch.dict(scope,{'PhaseEnsembleStream':Bad}):
            with self.assertRaises(ValueError):D['phase_alignment_control']((0,240))

    def test_singleton_original_upstream_byte_parity_and_future_is_unseen(self):
        old=OLD['original_stream']();one=D['PhaseEnsembleStream'](OLD['original_stream'],(0,))
        prefix=[]
        for i in range(10):
            x=np.linspace(-.2,.3,480,dtype=np.float32)*(i+1)/10
            y=one.process(x,48000);expected=old.process(x,48000)
            self.assertEqual(y.tobytes(),expected.tobytes());prefix.append(y.copy())
        other=D['PhaseEnsembleStream'](OLD['original_stream'],(0,))
        for i in range(10):
            x=np.linspace(-.2,.3,480,dtype=np.float32)*(i+1)/10
            self.assertEqual(other.process(x,48000).tobytes(),prefix[i].tobytes())
        one.process(np.ones(480,np.float32)*.9,48000)
        self.assertEqual(other.calls,10)

    def test_multiple_independent_states_fifo_bound_and_no_input_mutation(self):
        objects=[]
        class Echo:
            def __init__(self):objects.append(self)
            def process(self,x,sample_rate):return x.copy()
            def reset(self):pass
        p=D['PhaseEnsembleStream'](Echo,(0,240))
        self.assertEqual(len({id(x) for x in objects}),2)
        x=np.linspace(-.7,.7,480,dtype=np.float32);saved=x.copy()
        for _ in range(20):
            p.process(x,48000)
            self.assertEqual(sum(len(x) for x in p.inputs+p.outputs),480)
        np.testing.assert_array_equal(x,saved)

    def test_no_clamp_and_convex_sample_bound(self):
        def model():return SimpleNamespace(process=lambda x,sample_rate:x*2,reset=lambda:None)
        p=D['PhaseEnsembleStream'](model,(0,240))
        for _ in range(3):out=p.process(np.ones(480,np.float32),48000)
        self.assertTrue(np.all(out==2));self.assertEqual(p.metrics['outputFloatPeak'],2)
        proof=OLD['proof']();pcm=S['FrameAdapter'](D['FixedMakeupStream'](p,2.),proof).process(bytes(1920))
        self.assertGreater(proof['preSaturationSamples'],0)

    def test_invalid_geometry_hop_nonfinite_and_empty_branch_fail(self):
        factory=lambda:SimpleNamespace(process=lambda x,sample_rate:x,reset=lambda:None)
        for offsets in ((0,480),(240,0),(0,240,360),(),[0],(False,)):
            with self.assertRaises(ValueError):D['PhaseEnsembleStream'](factory,offsets)
        for bad in (np.zeros(479,np.float32),np.zeros(480,np.float64),np.full(480,np.nan,np.float32)):
            with self.assertRaises(ValueError):D['PhaseEnsembleStream'](factory,(0,)).process(bad,48000)
        for bad in (np.zeros(479,np.float32),np.full(480,np.inf,np.float32),np.zeros(480,np.float64)):
            f=lambda:SimpleNamespace(process=lambda *a,**kw:bad)
            with self.assertRaises(ValueError):D['PhaseEnsembleStream'](f,(0,)).process(np.zeros(480,np.float32),48000)
        f=lambda:SimpleNamespace(process=lambda *a,**kw:np.empty(0,np.float32))
        p=D['PhaseEnsembleStream'](f,(0,));p.process(np.zeros(480,np.float32),48000)
        with self.assertRaises(ValueError):p.process(np.zeros(480,np.float32),48000)

    def test_complete_negative_quality_measurement_is_never_acceptance(self):
        results,runs=comparison();out=R['compare'](results,runs)
        self.assertTrue(out['diagnosticValid']);self.assertFalse(out['accepted'])
        self.assertFalse(any(out['allEightQualityPassed'].values()))
        self.assertFalse(out['rawModelEqualityAcrossPhasesRequired'])

    def test_comparison_can_be_recomputed_from_exact_json_roundtrip(self):
        results,runs=comparison();out=R['compare'](results,runs)
        self.assertEqual(json.loads(json.dumps(out,allow_nan=False)),out)
        mutant=copy.deepcopy(out);mutant['phaseOffsets']['dpdfnet-phase2']=(0,240)
        self.assertNotEqual(json.loads(json.dumps(mutant)),mutant)

    def test_partial_member_startup_or_drop_rejected(self):
        made=[]
        class Inconsistent:
            def __init__(self):self.index=len(made);made.append(self)
            def process(self,x,sample_rate):return x if self.index else np.empty(0,np.float32)
        p=D['PhaseEnsembleStream'](Inconsistent,(0,240))
        with self.assertRaises(ValueError):p.process(np.zeros(480,np.float32),48000)

    def test_actual_native_codec_position_spy_unchanged(self):
        class Codec:
            def __init__(self,**kw):pass
            def encode(self,x):return x
            def decode(self,x):return (np.frombuffer(x,'<i2')//7).astype('<i2').tobytes()
            def close(self):pass
        class Off:
            def configure(self,mode):pass
            def process(self,x):return x
            def reset(self):pass
        control=D['codec_position_control']({'Opus':Codec,'MicrophoneFilter':Off},S,2.)
        self.assertTrue(control['exactPreAndPost']);self.assertEqual(control['recordsPerPass'],58)

    def test_missing_parity_alignment_clock_or_branch_coverage_fails(self):
        changes=[lambda x:x['nativeProof'].update(originalDpdf2ParityRenders=0),
            lambda x:x['phaseAlignmentControl'].update(sampleExactAlignment=False),
            lambda x:x.update(extraDelaySamples=0),
            lambda x:x.update(phaseDryBlend=True),
            lambda x:x['nativeProof']['renders'][2]['numericLevels']['phaseEnsemble'].update(branchHops=[3616]),
            lambda x:x['nativeProof']['renders'][2]['numericLevels']['phaseEnsemble'].update(allFloatsFinite=False),
            lambda x:x['nativeProof']['renders'][2]['numericLevels']['phaseEnsemble'].update(weights=[1.,0.]),
            lambda x:x['nativeProof']['renders'][2]['numericLevels']['phaseEnsemble'].update(inputFloatPeak=float('nan'))]
        for i,change in enumerate(changes):
            results,runs=comparison();change(results['dpdfnet-2' if i==0 else 'dpdfnet-phase2'])
            self.assertFalse(R['compare'](results,runs)['diagnosticValid'],i)

    def test_missing_input_off_source_or_clipping_evidence_fails(self):
        changes=[lambda x:x['nativeProof']['renders'][0].update(inputSha256='bad'),
            lambda x:x['nativeProof']['renders'][1].update(outputSha256='bad'),
            lambda x:x['cases'][0].update(cleanOpus={'bad':True}),
            lambda x:x['cases'].pop(),lambda x:x['cases'][1].update(case=0),
            lambda x:x.update(referenceSha256='bad'),lambda x:x.update(qaSourceCommit='b'*40),
            lambda x:x['nativeProof']['renders'][2]['numericLevels']['postOpus'].pop('clippedSamples')]
        for change in changes:
            results,runs=comparison();change(results['dpdfnet-phase2'])
            self.assertFalse(R['compare'](results,runs)['diagnosticValid'])

    def test_clipped_result_cannot_be_quality_pass(self):
        results,runs=comparison();x=results['dpdfnet-phase2']
        for case in x['cases']:case.update(passed=True,filterFailures=[],classification='passed')
        x['nativeProof']['renders'][2]['numericLevels']['postOpus']['clippedSamples']=1
        x.update(makeupLevelValid=False,allEightQualityPassed=False)
        out=R['compare'](results,runs)
        self.assertTrue(out['diagnosticValid']);self.assertFalse(out['allEightQualityPassed']['dpdfnet-phase2'])
        x['allEightQualityPassed']=True
        self.assertFalse(R['compare'](results,runs)['diagnosticValid'])

    def test_same_deadline_artifact_namespace_and_finite_memory_budget(self):
        self.assertEqual(R['MAX_SECONDS'],1050);self.assertEqual(R['ARTIFACT_LIMIT'],128<<20)
        workflow=(HERE.parent/'.github/workflows/noise-dpdfnet-phase-ensemble.yml').read_text(encoding='utf8')
        self.assertIn('timeout-minutes: 20',workflow)
        self.assertIn('qa/air-noise-dpdfnet-phase-ensemble-retry-20261203',workflow)
        self.assertIn('persist-credentials: false',workflow)
        source=(HERE/'air-noise-dpdfnet-phase-ensemble-runner.py').read_text(encoding='utf8')
        self.assertIn("isolate=['unshare','--user','--map-root-user','--net','--']",source)
        self.assertIn('timeout=420,deadline=deadline,memory_limit=True',source)


if __name__=='__main__':unittest.main()
