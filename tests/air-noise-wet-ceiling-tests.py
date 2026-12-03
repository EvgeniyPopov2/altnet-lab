import runpy
from pathlib import Path
import unittest
import numpy as np

API=runpy.run_path(str(Path(__file__).with_name('air-noise-wet-ceiling-core.py')))
Ceiling=API['WetGainCeiling'];HOP=480


def signal(n=48000,amplitude=.1):
    return (np.sin(np.arange(n)*2*np.pi*440/48000)*amplitude).astype(np.float32)


def run(dry,wet):
    c=Ceiling();out=[]
    for x,y in zip(dry.reshape(-1,HOP),wet.reshape(-1,HOP)):
        out.append(c.process(x,y))
    return np.concatenate(out),c


def delayed(x):return np.r_[np.zeros(2400,dtype=np.float32),x[:-2400]]
def held(x):return np.r_[np.zeros(HOP,dtype=np.float32),x[:-HOP]]


class Tests(unittest.TestCase):
    def test_constant_makeup_converges_to_natural_level_without_adding_latency(self):
        x=signal();reference=delayed(x);out,c=run(x,2*reference)
        self.assertLess(float(np.max(np.abs(out[-4800:]-held(reference)[-4800:]))),1e-6)
        self.assertEqual(len(out),len(x));self.assertEqual(c.summary()['algorithmicExtraDelaySamples'],480)
        self.assertGreater(c.metrics['envelopeOvershootDbMaximum'],0)

    def test_wet_below_input_stays_byte_exact_unmodified(self):
        x=signal();wet=delayed(x)*np.float32(.5)
        out,c=run(x,wet)
        self.assertEqual(out.tobytes(),held(wet).tobytes());self.assertEqual(c.summary()['gainMean'],1.)

    def test_no_future_or_full_record_peak_dependency(self):
        x=signal();wet=delayed(x)*2
        a,_=run(x,wet);x2=x.copy();y2=wet.copy();x2[24000:]*=8;y2[24000:]*=.2
        b,_=run(x2,y2)
        self.assertEqual(a[:24000].tobytes(),b[:24000].tobytes())

    def test_zero_reference_does_not_mute_wet_tail(self):
        dry=np.zeros(48000,dtype=np.float32);wet=signal()
        out,c=run(dry,wet)
        self.assertTrue(np.all(np.abs(out)>=np.abs(held(wet))*np.float32(.5)))
        self.assertTrue(np.all(np.abs(out)<=np.abs(held(wet))))
        self.assertGreater(float(np.max(np.abs(out[-4800:]))),.049)

    def test_strong_history_does_not_keep_attenuating_a_currently_weak_part(self):
        c=Ceiling();strong=np.full(HOP,.2,dtype=np.float32)
        for _ in range(100):c.process(strong,strong*2)
        self.assertAlmostEqual(c.gain_db,20*np.log10(.5),places=5)
        # Input still contains the weak signal/noise, but the wet component has
        # already become small. Old slow trailing-only policy stayed near -6dB.
        weak=np.full(HOP,.02,dtype=np.float32)
        c.process(strong,weak) # Emitted old strong block ramps toward unity.
        actual=c.process(strong,weak)
        self.assertEqual(actual.tobytes(),weak.tobytes())
        self.assertEqual(c.gain_db,0.)
        self.assertGreater(c.metrics['currentEnergyProtectedHops'],0)

    def test_step_gain_is_continuous_not_a_frame_switch(self):
        x=signal();wet=delayed(x);wet[12000:]*=2
        c=Ceiling();gains=[]
        for a,b in zip(x.reshape(-1,HOP),wet.reshape(-1,HOP)):
            before=c.gain_db;c.process(a,b);gains.append((before,c.gain_db))
        self.assertTrue(all(gains[i][0]==gains[i-1][1] for i in range(1,len(gains))))
        self.assertTrue(all(abs(b-a)<=20*np.log10(2) for a,b in gains))

    def test_exact_gain_continuity_through_strong_to_weak_change(self):
        c=Ceiling();x=np.full(HOP,.2,dtype=np.float32)
        for _ in range(100):c.process(x,x*2)
        prior=c.gain_db
        first=c.process(x,x*.1)
        gain=first/(x*2)
        expected=np.power(10,np.linspace(prior,0,HOP+1)[1:]/20).astype(np.float32)
        np.testing.assert_array_equal(first,(x*2)*expected)
        self.assertLess(float(np.max(np.abs(np.diff(gain)))),.0015)
        second=c.process(x,x*.1)
        np.testing.assert_array_equal(second,x*.1)

    def test_fixed_held_tail_is_emitted_by_regular_zero_hops(self):
        c=Ceiling();zero=np.zeros(HOP,np.float32);tail=np.full(HOP,.01,np.float32)
        for _ in range(10):c.process(zero,zero)
        self.assertFalse(c.process(zero,tail).any())
        output=c.process(zero,zero)
        self.assertTrue(np.all(output>=tail*.5));self.assertTrue(np.all(output<=tail))
        self.assertFalse(c.process(zero,zero).any())

    def test_peak_never_increases_and_no_hidden_limiter(self):
        x=signal(amplitude=.8);wet=delayed(x)*2
        out,c=run(x,wet)
        self.assertTrue(np.all(np.abs(out)<=np.abs(held(wet))))
        self.assertGreater(float(np.max(np.abs(out))),1.)  # No secret saturation clamp.

    def test_reset_removes_prior_call_history(self):
        c=Ceiling();x=signal(4800)
        for a in x.reshape(-1,HOP):c.process(a,a*2)
        c.reset();fresh=Ceiling()
        z=np.zeros(HOP,dtype=np.float32)
        self.assertEqual(c.process(x[:HOP],z).tobytes(),fresh.process(x[:HOP],z).tobytes())
        self.assertEqual(c.summary(),fresh.summary())

    def test_silence_finite_and_no_inputs_mutated(self):
        x=np.zeros(HOP,dtype=np.float32);y=x.copy();c=Ceiling()
        for _ in range(20):self.assertTrue(np.isfinite(c.process(x,y)).all())
        self.assertEqual(c.summary()['gainMean'],1.);self.assertEqual(x.tobytes(),y.tobytes())

    def test_shape_type_and_nonfinite_rejected(self):
        valid=np.zeros(HOP,dtype=np.float32)
        for bad in (np.zeros(479,dtype=np.float32),np.zeros(HOP,dtype=np.float64),np.full(HOP,np.nan,dtype=np.float32),np.full(HOP,np.inf,dtype=np.float32)):
            with self.assertRaises(ValueError):Ceiling().process(bad,valid)
            with self.assertRaises(ValueError):Ceiling().process(valid,bad)


import ast,copy,hashlib,json
T=Path(__file__).resolve().parent
D=runpy.run_path(str(T/'air-noise-wet-ceiling.py'))
R=runpy.run_path(str(T/'air-noise-wet-ceiling-runner.py'))
S=runpy.run_path(str(T/'air-noise-dpdfnet-stream.py'))
OLD=runpy.run_path(str(T/'air-noise-dpdfnet-tests.py'))


def result(variant):
    value=OLD['result']('rnnoise' if variant=='rnnoise' else 'dpdfnet-2')
    value.update(variant=variant,wetCeilingEnabled=variant=='dpdfnet-ceiling',
        fixedExtraDelaySamples=480 if variant=='dpdfnet-ceiling' else 0,
        ceilingSourceSha256=R['CEILING_SHA'],ceilingCodecControl={'realNativeOpus':True,'exactPreAndPost':True,
            'sourceSeconds':1,'records':58,'fixedExtraDelaySamples':480,'sourceDelaySamples':2400,'modelInference':False})
    if variant=='dpdfnet-ceiling':
        for row in value['nativeProof']['renders']:
            if row['branch'] not in ('clean-filter','filtered'):continue
            row['numericLevels']['wetCeiling']={'hops':3616,'samples':1735680,'referenceDelaySamples':2400,
                'algorithmicExtraDelaySamples':480,'usesFutureSamples':False,'dryBlend':False,'minimumGain':.5,
                'energyWindowMs':100,'attackMs':20,'gainMinimum':.5,'gainMaximum':1.,'gainMean':.8,
                'inputPeak':.1,'alignedInputPeak':.1,'rawWetPeak':.2,'outputPeak':.15,'envelopeOvershootDbMaximum':1.}
    return value


def comparison():
    return {v:result(v) for v in R['VARIANTS']},{v:dict(exitCode=0,terminationReason=None) for v in R['VARIANTS']}


class IntegrationTests(unittest.TestCase):
    def test_exact_frozen_codec_and_acoustic_body(self):
        self.assertEqual(hashlib.sha256((T/'air-noise-dpdfnet.py').read_bytes()).hexdigest(),
            '21f43c21dac26fcb89a51ec7afd21f9b4922f4163cebd3a83ec2af771ffb75e0')
        def guarded(raw):
            nodes={n.name:n for n in ast.parse(raw).body if isinstance(n,(ast.FunctionDef,ast.ClassDef))}
            selection=[nodes[n] for n in ('native_render','original_interleaved','calibrate_with_tail',
                'pre_opus_measurement','write_wave','FixedMakeupStream','pcm_statistics','codec_position_control')]
            selection.append(next(n for n in nodes['run'].body if isinstance(n,ast.For)
                and isinstance(n.target,ast.Name) and n.target.id=='ref'))
            return [ast.dump(n,include_attributes=False) for n in selection]
        before=(T/'air-noise-dpdfnet.py').read_bytes();after=(T/'air-noise-wet-ceiling.py').read_bytes()
        self.assertEqual(guarded(before),guarded(after))
        self.assertNotEqual(guarded(before),guarded(after.replace(b'codec.encode(pcm)',b'codec.encode(bytes(1920))')))
        self.assertEqual(R['CEILING_SHA'],D['CEILING_SHA'])
        self.assertEqual(hashlib.sha256((T/'air-noise-wet-ceiling-core.py').read_bytes()).hexdigest(),D['CEILING_SHA'])

    def test_all56_ids_exact_shards_and_original_scale(self):
        self.assertEqual([x for s in range(7) for x in D['shard_cases'](s)],list(range(56)))
        self.assertEqual(hashlib.sha256((T/'fixtures/air-noise-dpdfnet-full56-reference.json').read_bytes()).hexdigest(),
            '3ec6532be9dbd16ab285967705538903686caf1b6d7cdfa85814f994158056f0')
        for bad in (True,-1,7,'0',0.0):
            with self.assertRaises(ValueError):D['shard_cases'](bad)

    def test_raw_model_unchanged_and_empty_first_arrival_preserved(self):
        old=OLD['original_stream']();one=OLD['original_stream']()
        base=D['FixedMakeupStream'](old,2.)
        wrapped=D['CeilingStream'](D['FixedMakeupStream'](one,2.),D['load_ceiling']())
        for i in range(30):
            x=np.linspace(-.2,.3,480,dtype=np.float32)*(i+1)/30
            a=base.process(x,48000);b=wrapped.process(x,48000)
            self.assertEqual(len(a),len(b))
            self.assertEqual(len(b),0 if i==0 else 480)
            self.assertEqual(base.raw_digest.hexdigest(),wrapped.raw_digest.hexdigest())
        self.assertEqual(wrapped.summary()['hops'],30)
        saved=wrapped.summary();wrapped.reset();self.assertEqual(wrapped.summary(),saved)
        fresh=D['CeilingStream'](D['FixedMakeupStream'](OLD['original_stream'](),2.),D['load_ceiling']())
        for i in range(20):
            x=np.linspace(-.1,.2,480,dtype=np.float32)
            self.assertEqual(wrapped.process(x,48000).tobytes(),fresh.process(x,48000).tobytes())

    def test_actual_frame_adapter_control_before_codec_not_after(self):
        class Codec:
            def __init__(self,**kw):pass
            def encode(self,x):return x
            def decode(self,x):return (np.frombuffer(x,'<i2')//7).astype('<i2').tobytes()
            def close(self):pass
        class Off:
            def configure(self,mode):pass
            def process(self,x):return x
            def reset(self):pass
        control=D['ceiling_codec_control']({'Opus':Codec,'MicrophoneFilter':Off},S,D['load_ceiling']())
        self.assertTrue(control['exactPreAndPost'])
        # If the integration bypasses the controller, codec input and decoded
        # waveform cannot equal the independent causal sample reference.
        from unittest.mock import patch
        original=D['CeilingStream']
        class Bad(original):
            def process(self,x,sample_rate):return self.stream.process(x,sample_rate)
        scope=D['ceiling_codec_control'].__globals__
        with patch.dict(scope,{'CeilingStream':Bad}):
            with self.assertRaises(ValueError):D['ceiling_codec_control']({'Opus':Codec,'MicrophoneFilter':Off},S,D['load_ceiling']())

    def test_no_hidden_limiter_full_native_adapter_saturation_visible(self):
        class Loud:
            def process(self,x,sample_rate):return np.ones(480,np.float32)*4
            def reset(self):pass
        proof=OLD['proof']();wrapped=D['CeilingStream'](D['FixedMakeupStream'](Loud(),2.),D['load_ceiling']())
        adapter=S['FrameAdapter'](wrapped,proof)
        for _ in range(5):adapter.process(bytes(1920))
        self.assertGreater(proof['preSaturationSamples'],0)
        self.assertGreater(wrapped.summary()['outputPeak'],1.)

    def test_complete_comparison_is_not_acoustic_acceptance(self):
        results,runs=comparison();out=R['compare'](results,runs)
        self.assertTrue(out['diagnosticValid']);self.assertFalse(out['accepted'])
        self.assertFalse(any(out['allEightQualityPassed'].values()))
        self.assertEqual(out,json.loads(json.dumps(out,allow_nan=False)))

    def test_missing_current_floor_delays_finite_or_scope_evidence_rejects(self):
        changes=[lambda x:x.update(fixedExtraDelaySamples=0),
            lambda x:x.update(ceilingSourceSha256='bad'),lambda x:x['ceilingCodecControl'].update(exactPreAndPost=False),
            lambda x:x['nativeProof']['renders'][2]['numericLevels']['wetCeiling'].update(gainMinimum=.2),
            lambda x:x['nativeProof']['renders'][2]['numericLevels']['wetCeiling'].update(gainMaximum=1.1),
            lambda x:x['nativeProof']['renders'][2]['numericLevels']['wetCeiling'].update(gainMean=float('nan')),
            lambda x:x['nativeProof']['renders'][2]['numericLevels']['wetCeiling'].update(outputPeak=.3),
            lambda x:x['nativeProof']['renders'][2]['numericLevels']['wetCeiling'].update(usesFutureSamples=True),
            lambda x:x['nativeProof']['renders'][2]['numericLevels']['wetCeiling'].update(samples=1200),
            lambda x:x['nativeProof']['renders'][2]['numericLevels'].pop('wetCeiling')]
        for i,change in enumerate(changes):
            results,runs=comparison();change(results['dpdfnet-ceiling'])
            self.assertFalse(R['compare'](results,runs)['diagnosticValid'],i)

    def test_raw_model_input_or_original_off_mismatch_rejects(self):
        changes=[lambda x:x['nativeProof']['renders'][2]['numericLevels'].update(rawModelOutputSha256='c'*64),
            lambda x:x['nativeProof']['renders'][0].update(inputSha256='bad'),
            lambda x:x['nativeProof']['renders'][1].update(outputSha256='bad'),
            lambda x:x['cases'][0].update(cleanOpus={'bad':True}),lambda x:x['cases'].pop()]
        for i,change in enumerate(changes):
            results,runs=comparison();change(results['dpdfnet-ceiling'])
            self.assertFalse(R['compare'](results,runs)['diagnosticValid'],i)

    def test_clipping_is_separate_from_acoustic_quality_and_never_accepted(self):
        results,runs=comparison();x=results['dpdfnet-ceiling']
        for case in x['cases']:case.update(passed=True,filterFailures=[],classification='passed')
        x['nativeProof']['renders'][2]['numericLevels']['postOpus']['clippedSamples']=1
        x.update(makeupLevelValid=False,allEightQualityPassed=False)
        out=R['compare'](results,runs)
        self.assertTrue(out['diagnosticValid']);self.assertFalse(out['allEightQualityPassed']['dpdfnet-ceiling'])
        x['allEightQualityPassed']=True
        self.assertFalse(R['compare'](results,runs)['diagnosticValid'])

    def test_fullsize_pcm_quota_and_timeout_unchanged(self):
        self.assertEqual(R['MAX_SECONDS'],1050);self.assertEqual(R['ARTIFACT_LIMIT'],128<<20)
        self.assertLess(76*1152044+8*1024*1024,128<<20)
        w=(T.parent/'.github/workflows/noise-wet-ceiling.yml').read_text(encoding='utf-8')
        self.assertIn('timeout-minutes: 20',w);self.assertIn('max-parallel: 2',w)
        self.assertIn('persist-credentials: false',w)


if __name__=='__main__':unittest.main()
