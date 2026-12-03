"""Pure, mocked streaming checks; never load ONNX Runtime or native DSP."""
from pathlib import Path
import ast
from types import SimpleNamespace
import copy
import hashlib
import json
import runpy
import tempfile
import sys
import shutil
import unittest
from unittest.mock import patch

import numpy as np

HERE=Path(__file__).resolve().parent
S=runpy.run_path(str(HERE/'air-noise-dpdfnet-stream.py'))
D=runpy.run_path(str(HERE/'air-noise-dpdfnet.py'))
R=runpy.run_path(str(HERE/'air-noise-dpdfnet-runner.py'))


def proof():
    return dict(hops=0,hopTotalNs=0,hopMaxNs=0,hopOver10ms=0,
        preSaturationSamples=0,startupZeroSamples=0)


class IdentitySession:
    def get_inputs(self): return [SimpleNamespace(shape=[1,1,481,2])]
    def run(self,names,feed):
        return feed['spec'].copy(),feed['state']+np.float32(1)


def original_stream():
    scope=S['upstream_scope']()
    runtime=SimpleNamespace(session=IdentitySession(),init_state=np.zeros(56436,np.float32),
        out_spec_name='out',out_state_name='new_state',in_spec_name='spec',in_state_name='state')
    scope.update(resolve_model=lambda **k:SimpleNamespace(onnx_path=Path('fixed.onnx'),info=SimpleNamespace(sample_rate=48000)),
        build_runtime_model=lambda p:runtime)
    return scope['StreamEnhancer']()


def serial(value):
    out=bytearray()
    while value>127:out.append((value&127)|128);value>>=7
    out.append(value);return bytes(out)


def field(number,value):
    return serial(number*8+2)+serial(len(value))+value


def result(variant):
    parity=32 if variant=='rnnoise' else 16
    gain=R['VARIANT_GAINS'][variant]
    rows=[]
    for c in R['shard_cases'](0):
        for b in ('clean-opus','noisy-off','clean-filter','filtered'):
            native=variant!='rnnoise' and b in ('clean-filter','filtered')
            pcm=dict(domain='quantized-pcm16',samples=1735680,source36sSamples=1728000,
                peakPcm16=1000.,source36sPeakPcm16=1000.,clippedSamples=0,source36sClippedSamples=0)
            level=dict(nativeFloatAvailable=native,appliedMakeupGain=gain if native else 1.,
                preConversionSaturationSamples=0,preOpus=pcm.copy(),postOpus=pcm.copy())
            if native:
                level.update(domain='native-model-float32-before-pcm16',makeupGain=gain,
                    rawOutputSamples=1735200,rawModelOutputSha256='a'*64,
                    rawFloatPeak=.1,afterGainFloatPeak=.1*gain,
                    source36sRawFloatPeak=.1,source36sAfterGainFloatPeak=.1*gain)
            rows.append(dict(case=c,branch=b,inputSha256='input',preOpusSha256='pre',outputSha256='post',
                samples=1735680,sourceSamples=1728000,fixedTrailerSamples=7680,numericLevels=level))
    return dict(status='measured',diagnosticValid=True,accepted=False,variant=variant,
        networkIsolated=True,criterionChange=False,full56AcceptanceExecuted=False,numpyVersion='1.26.4',
        shardIndex=0,caseIds=R['shard_cases'](0),qaSourceCommit='a'*40,referenceSha256='same-reference',driverSha256='same-driver',
        fixedMakeupGain=gain,makeupUsesFutureSamples=False,makeupDryBlend=False,makeupAutomaticGain=False,
        makeupLevelValid=True,allEightQualityPassed=False,
        codecGainPositionControl=dict(realNativeOpus=True,exactPreAndPost=True,sourceSeconds=1,
            recordsPerPass=58,nativePasses=2,gain=gain,modelInference=False),
        headroom={'commonScale':.8},fixtures=[],criteriaSha256='same',headroomPlannerSha256='same',
        cases=[dict(case=c,source={'valid':True},cleanOpus={'same':True},classification='filter-failed',
                    passed=False,filterFailures=['parts']) for c in R['shard_cases'](0)],
        nativeProof=dict(renders=rows,originalParityRenders=parity,
            originalParityRecordsPreAndPost=parity*1808*2,hops=57856,startupZeroSamples=7680),
        modelProof=dict(modelSha256=S['MODEL_SHA'],externalData=False,customOperators=False,intraThreads=1,interThreads=1,
            runtime='1.20.1',provider='CPUExecutionProvider'))


class Streaming(unittest.TestCase):
    def test_exact_full56_shards_and_reference_order(self):
        self.assertEqual([x for i in range(7) for x in R['shard_cases'](i)],list(range(56)))
        for i in range(7):self.assertEqual(tuple(R['shard_cases'](i)),D['shard_cases'](i))
        for bad in (-1,7,True,0.0,'0'):
            for fn in (D['shard_cases'],R['shard_cases']):
                with self.assertRaises(ValueError):fn(bad)
        ref=json.loads((HERE/'fixtures/air-noise-dpdfnet-full56-reference.json').read_bytes())
        self.assertEqual([r['case'] for r in ref['cases']],list(range(56)))
        self.assertEqual(ref['commonScale'],0.8030179461396065)
        self.assertEqual(ref['referenceInputHashesChecked'],56)
        harness=runpy.run_path(str(HERE/'air-noise-offline.py'))
        expected=[]
        for speaker in harness['SPEAKERS']:
            for offset,scale in harness['VARIANTS']:
                for keyboard in (0,1):
                    for mode in ('balanced','strong'):
                        expected.append((speaker,keyboard,mode,offset,scale))
        self.assertEqual([(r['speaker'],r['keyboard'],r['mode'],r['offsetSamples'],r['voiceScale']) for r in ref['cases']],expected)
        old=json.loads((HERE/'fixtures/air-noise-attenuation-reference.json').read_bytes())
        for row in old['cases']:
            for key in ('cleanInputSha256','noisyInputSha256'):
                self.assertEqual(ref['cases'][row['case']][key],row[key])
        self.assertEqual(R['VARIANTS'],('rnnoise','dpdfnet','dpdfnet-2'))

    def test_cross_shard_and_source_mix_rejected(self):
        results={v:result(v) for v in R['VARIANTS']}
        runs={v:dict(exitCode=0,terminationReason=None) for v in R['VARIANTS']}
        for change in (lambda r:r['dpdfnet-2'].update(shardIndex=1),
                lambda r:r['dpdfnet-2'].update(qaSourceCommit='b'*40),
                lambda r:r['dpdfnet-2'].update(referenceSha256='foreign'),
                lambda r:r['dpdfnet-2'].update(driverSha256='foreign')):
            mutated=copy.deepcopy(results);change(mutated)
            self.assertFalse(R['compare'](mutated,runs)['diagnosticValid'])

    def test_exact_native_codec_calibration_and_acoustic_loop_unchanged(self):
        # Both parse with the same interpreter; no cross-version AST digest.
        raw=(HERE/'fixtures/dpdfnet-makeup-baseline.py').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
            'f553d32b5e5e741a0ad211d37686d81484aced770917fa8ff96301cb575c89c4')
        self.assertEqual(hashlib.sha256((HERE/'air-noise-dpdfnet-stream.py').read_bytes()).hexdigest(),
            '075913a4120f09cb8e3a6191926aa03fddcbd7f194c2b93441c5d60cbde7345e')
        baseline=ast.parse(raw);current=ast.parse((HERE/'air-noise-dpdfnet.py').read_bytes())
        def guarded(tree):
            nodes={n.name:n for n in tree.body if isinstance(n,ast.FunctionDef)}
            selected=[nodes[n] for n in ('native_render','original_interleaved','calibrate_with_tail',
                'pre_opus_measurement','write_wave')]
            selected.append(next(n for n in nodes['run'].body if isinstance(n,ast.For)
                and isinstance(n.target,ast.Name) and n.target.id=='ref'))
            return [ast.dump(n,include_attributes=False) for n in selected]
        self.assertEqual(guarded(current),guarded(baseline))
        mutant=copy.deepcopy(current)
        native=next(n for n in mutant.body if isinstance(n,ast.FunctionDef) and n.name=='native_render')
        call=next(n for n in ast.walk(native) if isinstance(n,ast.Call)
            and isinstance(n.func,ast.Attribute) and n.func.attr=='encode')
        call.args=[ast.Constant(value=b'wrong-frame')]
        self.assertNotEqual(guarded(mutant),guarded(baseline))

    def test_fixed_makeup_is_current_hop_only_and_gain1_exact(self):
        class Output:
            def __init__(self):self.current=np.linspace(-.2,.2,480,dtype=np.float32)
            def process(self,samples,sample_rate):return self.current
            def reset(self):pass
        stream=Output();one=D['FixedMakeupStream'](stream,1.)
        self.assertIs(one.process(np.zeros(480,np.float32),48000),stream.current)
        for gain in (1.5,2.):
            wrapped=D['FixedMakeupStream'](stream,gain)
            before=stream.current.copy()
            actual=wrapped.process(np.zeros(480,np.float32),48000)
            np.testing.assert_array_equal(actual,before*np.float32(gain))
            np.testing.assert_array_equal(stream.current,before)
            self.assertEqual(wrapped.metrics['rawFloatPeak'],float(np.max(np.abs(before))))
            self.assertEqual(one.raw_digest.hexdigest(),wrapped.raw_digest.hexdigest())
        # A future extreme cannot influence an already emitted prefix.
        a,b=original_stream(),original_stream()
        x,y=D['FixedMakeupStream'](a,1.5),D['FixedMakeupStream'](b,1.5)
        prefix=np.full(480,.02,np.float32)
        for _ in range(3):np.testing.assert_array_equal(x.process(prefix,48000),y.process(prefix,48000))
        x.process(np.ones(480,np.float32),48000)
        self.assertEqual(y.hops,3)

    def test_makeup_invalid_gain_and_nonfinite_output_rejected(self):
        for gain in (0,-1,1.2,True,False,float('nan'),float('inf'),'1.5'):
            with self.assertRaises(ValueError):D['FixedMakeupStream'](None,gain)
        for bad in (float('nan'),float('inf')):
            stream=SimpleNamespace(process=lambda *a,**k:np.full(480,bad,np.float32))
            with self.assertRaisesRegex(ValueError,'Bad model'):
                D['FixedMakeupStream'](stream,1.5).process(np.zeros(480,np.float32),48000)

    def test_makeup_no_hidden_limiter_and_full_duration_clipping_counters(self):
        stream=SimpleNamespace(process=lambda *a,**k:np.full(480,.75,np.float32),reset=lambda:None)
        wrapped=D['FixedMakeupStream'](stream,2.);p=proof()
        out=S['FrameAdapter'](wrapped,p).process(bytes(1920))
        self.assertEqual(wrapped.metrics['rawFloatPeak'],.75)
        self.assertEqual(wrapped.metrics['afterGainFloatPeak'],1.5)
        self.assertEqual(wrapped.metrics['source36sAfterGainFloatPeak'],1.5)
        self.assertEqual(p['preSaturationSamples'],960)
        self.assertTrue(np.all(np.frombuffer(out,'<i2')==32767))
        # A reported saturation invalidates quality; it is not gain-capped away.
        data=np.zeros(1735680,dtype='<i2');data[1727999]=-32768;data[-1]=32767
        stats=D['pcm_statistics'](data.tobytes())
        self.assertEqual(stats['peakPcm16'],32768)
        self.assertEqual(stats['clippedSamples'],2)
        self.assertEqual(stats['source36sClippedSamples'],1)
        with self.assertRaises(ValueError):D['pcm_statistics'](data[:-1].tobytes())

    def test_real_native_codec_control_algorithm_with_nonlinear_spy(self):
        events=[]
        class Codec:
            def __init__(self,**k):pass
            def encode(self,x):events.append(x);return x
            def decode(self,x):return (np.frombuffer(x,'<i2')//7).astype('<i2').tobytes()
            def close(self):pass
        class Off:
            def configure(self,mode):self.mode=mode;self.assert_off=mode=='off'
            def process(self,x):return x
            def reset(self):pass
        for gain in (1.,1.5,2.):
            result=D['codec_position_control']({'Opus':Codec,'MicrophoneFilter':Off},S,gain)
            self.assertTrue(result['exactPreAndPost'])
            self.assertEqual(events[-116:-58],events[-58:])
            self.assertEqual(result['recordsPerPass'],58)

    def test_three_variant_raw_model_and_saturation_validity_gates(self):
        results={v:result(v) for v in R['VARIANTS']}
        runs={v:dict(exitCode=0,terminationReason=None) for v in R['VARIANTS']}
        self.assertTrue(R['compare'](results,runs)['sameRawModelOutputBeforeFixedGain'])
        for change in (
            lambda x:x['dpdfnet-2']['nativeProof']['renders'][2]['numericLevels'].update(rawModelOutputSha256='b'*64),
            lambda x:x['dpdfnet-2']['nativeProof']['renders'][2]['numericLevels'].update(afterGainFloatPeak=float('nan')),
            lambda x:x['dpdfnet-2'].update(makeupUsesFutureSamples=True),
            lambda x:x['dpdfnet-2']['codecGainPositionControl'].update(exactPreAndPost=False)):
            mutant=copy.deepcopy(results);change(mutant)
            self.assertFalse(R['compare'](mutant,runs)['diagnosticValid'])
        for row in results['dpdfnet-2']['cases']:row.update(passed=True,classification='passed',filterFailures=[])
        clipped=results['dpdfnet-2']['nativeProof']['renders'][3]['numericLevels']
        clipped['postOpus']['clippedSamples']=1
        results['dpdfnet-2'].update(makeupLevelValid=False,allEightQualityPassed=False)
        answer=R['compare'](results,runs)
        self.assertTrue(answer['diagnosticValid']);self.assertFalse(answer['allEightQualityPassed']['dpdfnet-2'])
        results['dpdfnet-2']['allEightQualityPassed']=True
        self.assertFalse(R['compare'](results,runs)['diagnosticValid'])

    def test_upstream_pins_and_class_loading(self):
        scope=S['upstream_scope']()
        self.assertIn('StreamEnhancer',scope)
        manifest=json.loads((HERE/'fixtures/air-noise-dpdfnet-upstream.json').read_bytes())
        for row in manifest['sourceFiles']:
            raw=(HERE/'fixtures/air-noise-dpdfnet'/row['name']).read_bytes()
            self.assertEqual(len(raw),row['bytes'])
            self.assertEqual(hashlib.sha256(raw).hexdigest(),row['sha256'])
        self.assertLess(sum(x['bytes'] for x in manifest['wheels']),48<<20)

    def test_exact_upstream_causal_identity(self):
        stream=original_stream()
        a=np.arange(480,dtype=np.float32)/1000
        self.assertEqual(len(stream.process(a,48000)),0)
        b=stream.process(a,48000)
        c=stream.process(a,48000)
        self.assertEqual(len(b),480)
        np.testing.assert_allclose(c,a,atol=1e-7)
        self.assertEqual(stream._state[0],2)

    def test_fresh_state_and_no_future_dependency(self):
        a,b=original_stream(),original_stream()
        prefix=np.linspace(-.2,.2,960,dtype=np.float32)
        np.testing.assert_array_equal(a.process(prefix,48000),b.process(prefix,48000))
        self.assertFalse(np.shares_memory(a._state,b._state))
        a.process(np.ones(480,np.float32),48000)
        self.assertEqual(b._state[0],1)
        a.reset();self.assertEqual(a._state[0],0)
        self.assertEqual(len(a.process(np.zeros(480,np.float32),48000)),0)

    def test_adapter_arrival_axis_and_exact_duration(self):
        p=proof();adapter=S['FrameAdapter'](original_stream(),p)
        source=np.full(960,1000,dtype='<i2').tobytes()
        first=np.frombuffer(adapter.process(source),'<i2')
        self.assertTrue(np.all(first[:480]==0))
        self.assertEqual(p['startupZeroSamples'],480)
        self.assertEqual(p['hops'],2)
        second=np.frombuffer(adapter.process(source),'<i2')
        np.testing.assert_array_equal(second,np.full(960,1000))

    def test_frame_shape_nan_missing_and_saturation(self):
        class Output:
            def __init__(self,value):self.value=value
            def process(self,*a,**k):return self.value
        for output in (np.full(480,np.nan),np.zeros(479)):
            with self.assertRaises(ValueError):S['FrameAdapter'](Output(output),proof()).process(bytes(1920))
        adapter=S['FrameAdapter'](Output(np.zeros(0)),proof())
        with self.assertRaises(ValueError):adapter.process(bytes(1920))
        with self.assertRaises(ValueError):adapter.process(bytes(960))
        p=proof();out=S['FrameAdapter'](Output(np.full(480,2.,np.float32)),p).process(bytes(1920))
        self.assertEqual(p['preSaturationSamples'],960)
        self.assertTrue(np.all(np.frombuffer(out,'<i2')==32767))

    def test_bounded_hops(self):
        adapter=S['FrameAdapter'](original_stream(),proof());adapter.hops=3616
        # A nonempty mock output makes the upper bound itself fail, not startup.
        adapter.stream=SimpleNamespace(process=lambda *a,**k:np.zeros(480,np.float32))
        with self.assertRaisesRegex(ValueError,'bound'):adapter.process(bytes(1920))

    def test_resampling_prohibited(self):
        with self.assertRaisesRegex(ValueError,'Resampling'):
            original_stream().process(np.zeros(480,np.float32),16000)

    def test_fixed_tail_keeps_delayed_last_word_on_original_time_axis(self):
        class Delayed(IdentitySession):
            def __init__(self):self.queue=[]
            def run(self,names,feed):
                self.queue.append(feed['spec'].copy())
                spec=self.queue.pop(0) if len(self.queue)>4 else np.zeros_like(feed['spec'])
                return spec,feed['state']+np.float32(1)
        stream=original_stream();stream._runtime.session=Delayed()
        adapter=S['FrameAdapter'](stream,proof())
        source=np.zeros(6*960,dtype='<i2');source[-960:]=1000
        padded=np.concatenate((source,np.zeros(D['TAIL_SAMPLES'],dtype='<i2')))
        output=np.frombuffer(b''.join(adapter.process(f.tobytes()) for f in padded.reshape(-1,960)),'<i2')
        self.assertEqual(len(output),len(padded))
        self.assertTrue(np.all(output[:len(source)]==0))
        self.assertGreater(np.max(output[len(source):]),990)

    def test_external_data_and_custom_ops_rejected(self):
        for graph in (field(5,field(13,b'path')),field(1,field(7,b'evil.remote')),
                      field(1,field(5,field(6,field(5,field(13,b'file')))))):
            with self.assertRaises(ValueError):S['inspect_graph'](graph,{'nodes':0,'tensors':0})
        p={'nodes':0,'tensors':0};S['inspect_graph'](field(5,b'')+field(1,field(7,b'ai.onnx')),p)
        self.assertEqual(p,{'nodes':1,'tensors':1})

    def test_bad_wire_and_model_pin_fail_closed(self):
        with self.assertRaises(ValueError):list(S['fields'](b'\x0a\x7fA'))
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'fake.onnx';path.write_bytes(b'not-model')
            with self.assertRaisesRegex(ValueError,'Pinned model'):S['inspect_model'](path)

    def test_actual_render_parity_tail_and_cleanup(self):
        events=[]
        class Codec:
            def __init__(self,**k):pass
            def encode(self,x):return x
            def decode(self,x):return x
            def close(self):events.append('close')
        class Mic:
            def configure(self,mode):self.mode=mode
            def process(self,x):return x
            def reset(self):events.append('reset')
        native={'Opus':Codec,'MicrophoneFilter':Mic}
        source=np.zeros(36*48000,dtype='<i2');source[-480:]=123
        actual=D['native_render'](source,native,'balanced')
        original=D['original_interleaved'](source,native,'balanced')
        for a,b in zip(actual,original):self.assertEqual(D['exact_records'](a,b),1808)
        self.assertEqual(events,['reset','close','reset','close'])
        self.assertEqual(actual[0][-15360:],bytes(15360))
        self.assertIn(np.full(480,123,dtype='<i2').tobytes(),actual[0])
        mutant=bytearray(actual[0]);mutant[-1]=1
        with self.assertRaises(ValueError):D['exact_records'](actual[0],mutant)
        class Broken:
            def __init__(self):raise RuntimeError('init')
        for fn in ('native_render','original_interleaved'):
            with self.assertRaises(RuntimeError):D[fn](source,{'Opus':Codec,'MicrophoneFilter':Broken},'off')
            self.assertEqual(events[-1],'close')

    def test_invalid_pre_delay_never_measured_as_zero(self):
        def forbidden():raise AssertionError('must not measure')
        self.assertTrue(D['pre_opus_measurement']({'valid':False},forbidden)['notAssessed'])

    def test_real_frozen_calibrator_matches_exact_fixed_trailer(self):
        path=HERE/'air-noise-reference.py'
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),
            '48240bd8c90af38f1d325fdfa143df9480f536c33970a7de8473f137ed85509f')
        core=runpy.run_path(str(path))
        source=np.zeros(36*48000,dtype='<i2')
        source[48000:48000*3]=np.random.default_rng(42).integers(-1000,1001,96000,dtype='<i2')
        original=hashlib.sha256(source.tobytes()).hexdigest()
        padded=np.concatenate((source,np.zeros(7680,dtype='<i2')))
        delay=2400  # Known50ms at48k; no native inference or noisy alignment.
        output=np.concatenate((np.zeros(delay,dtype='<i2'),padded[:-delay]))
        with self.assertRaisesRegex(ValueError,'Invalid delay calibration source'):
            core['calibrate_delay'](source[::3],output[::3])
        measured=D['calibrate_with_tail'](source,output,core)
        self.assertTrue(measured['valid']);self.assertEqual(measured['samples'],800)
        self.assertEqual(measured['seconds'],.05);self.assertAlmostEqual(measured['correlation'],1.)
        self.assertFalse(measured['perPartRealignment'])
        self.assertEqual(hashlib.sha256(source.tobytes()).hexdigest(),original)
        for malformed in (output[:-3],np.r_[output,np.zeros(3,dtype='<i2')],np.zeros_like(output)):
            self.assertFalse(D['calibrate_with_tail'](source,malformed,core)['valid'])
        self.assertFalse(D['calibrate_with_tail'](source[:-3],output[:-3],core)['valid'])
        for seconds in (.120,.150):
            lag=round(seconds*48000)
            late=np.concatenate((np.zeros(lag,dtype='<i2'),padded[:-lag]))
            self.assertFalse(D['calibrate_with_tail'](source,late,core)['valid'])

    def test_complete_comparison_and_failure_gates(self):
        results={v:result(v) for v in R['VARIANTS']}
        runs={v:dict(exitCode=0,terminationReason=None) for v in R['VARIANTS']}
        answer=R['compare'](results,runs)
        self.assertTrue(answer['diagnosticValid']);self.assertFalse(answer['accepted'])
        for mutate in (
            lambda x:x['dpdfnet']['nativeProof']['renders'][0].update(outputSha256='changed'),
            lambda x:x['dpdfnet']['cases'][0]['cleanOpus'].update(same=False),
            lambda x:x['dpdfnet']['nativeProof'].update(originalParityRenders=0),
            lambda x:x['dpdfnet']['modelProof'].update(externalData=True),
            lambda x:x['rnnoise'].update(networkIsolated=False)):
            modified=copy.deepcopy(results);mutate(modified)
            self.assertFalse(R['compare'](modified,runs)['diagnosticValid'])
        runs['rnnoise']['exitCode']=1
        self.assertFalse(R['compare'](results,runs)['diagnosticValid'])

    def test_quota_failure_overrides_stale_diagnostic_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            output=Path(tmp);(output/'payload').write_bytes(bytes(100))
            report=dict(diagnosticValid=True,status='complete',accepted=False)
            with patch.dict(R['stage'].__globals__,ARTIFACT_LIMIT=100):
                self.assertFalse(R['stage'](output,report))
            retained=json.loads((output/'artifact/run.json').read_text())
            self.assertFalse(retained['diagnosticValid'])
            self.assertEqual([p.name for p in (output/'artifact').iterdir()],['run.json'])

    def test_download_hosts_and_no_model_remote_code(self):
        for url in ('http://huggingface.co/x','https://huggingface.co.attacker/x','file:///x'):
            self.assertFalse(R['approved'](url))
        self.assertTrue(R['approved']('https://cas-bridge.xethub.hf.co/x'))
        self.assertTrue(R['approved']('https://us.aws.cdn.hf.co/pinned-model'))
        self.assertFalse(R['approved']('https://us.aws.cdn.hf.co.attacker/pinned-model'))
        self.assertFalse(R['approved']('https://other.aws.cdn.hf.co/pinned-model'))
        self.assertFalse(R['approved']('http://us.aws.cdn.hf.co/pinned-model'))
        source=(HERE/'air-noise-dpdfnet-stream.py').read_text()
        self.assertNotIn('trust_remote_code',source)
        self.assertNotIn('InferenceSession(',source)  # only exact upstream definition owns session

    def test_actual_preparation_reaches_offline_preflight_with_frozen_manifests(self):
        # Run the real main through every preparation stage with external actions mocked.
        # The old strict-download call for SHA-only keyboard rows fails this test.
        manifest=json.loads((HERE/'fixtures/air-noise-dpdfnet-upstream.json').read_bytes())
        fixtures=json.loads((HERE/'fixtures/air-noise-manifest.json').read_bytes())
        self.assertTrue(all('bytes' not in row for row in fixtures['recordedKeyboards']))
        strict,legacy,children,copies=[],[],[],[]
        original_copy=shutil.copyfile
        def exact_download(row,destination,deadline):
            self.assertIs(type(row['bytes']),int)  # Real strict model/runtime contract.
            self.assertGreater(row['bytes'],0)
            self.assertEqual(len(row['sha256']),64)
            strict.append(row['url']);destination.write_bytes(b'verified-public-data')
        def keyboard_download(row,destination,deadline):
            self.assertIn(row,fixtures['recordedKeyboards'])
            self.assertNotIn('bytes',row)
            legacy.append(row);destination.write_bytes(b'verified-keyboard')
        def copy_file(source,destination,*,follow_symlinks=True):
            copies.append(Path(source).name)
            if str(source)=='/usr/share/doc/alsa-utils/copyright':Path(destination).write_bytes(b'license')
            else:original_copy(source,destination,follow_symlinks=follow_symlinks)
        def child(command,**kwargs):
            label=kwargs['label'];children.append(label)
            if label=='runtime-install':
                self.assertIn('--no-index',command);self.assertIn('--no-deps',command)
                self.assertEqual(len([v for v in command if v.endswith('.whl')]),9)
                return {'exitCode':0,'terminationReason':None}
            self.assertEqual(label,'offline-preflight')
            self.assertEqual(command[:5],['unshare','--user','--map-root-user','--net','--'])
            self.assertTrue(kwargs['memory_limit']);self.assertEqual(kwargs['timeout'],15)
            self.assertEqual(kwargs['env']['ALTNET_AIR_TRACE'],'0')
            self.assertIn('numpy.__version__=="1.26.4"',command[-1])
            self.assertIn('onnxruntime.__version__=="1.20.1"',command[-1])
            # Stop before every native render; the production main retains this failure.
            return {'exitCode':7,'terminationReason':None}
        old_sha=R['sha']
        def sha(path):
            return fixtures['speech'].get(Path(path).name) or old_sha(path)
        parent=dict(system_inventory=lambda:{'mock':True},git_baseline=lambda *a:{'mock':True},
            child=child,download=keyboard_download)
        with tempfile.TemporaryDirectory() as tmp:
            work,output=Path(tmp)/'work',Path(tmp)/'out'
            # Python3.10 copy2 forwards this keyword; exercise it on every host.
            explicit_copy=Path(tmp)/'keyword-copy'
            copy_file(HERE/'fixtures/air-noise-dpdfnet/LICENSE',explicit_copy,follow_symlinks=False)
            self.assertEqual(explicit_copy.read_bytes(),(HERE/'fixtures/air-noise-dpdfnet/LICENSE').read_bytes())
            argv=['runner','--execute','--work',str(work),'--output',str(output),'--repository',str(HERE),
                '--shard','0','--source-commit','a'*40]
            with (patch.object(sys,'argv',argv), patch.dict(R['main'].__globals__,
                sys=SimpleNamespace(platform='linux',version_info=(3,10),executable='/usr/bin/python3'),
                runpy=SimpleNamespace(run_path=lambda p:parent),subprocess=SimpleNamespace(run=lambda *a,**k:SimpleNamespace(stdout='a'*40+'\n')),
                download=exact_download,sha=sha), patch('os.readlink',return_value='net:[123]'),
                patch('shutil.copyfile',side_effect=copy_file)):
                with self.assertRaises(SystemExit) as stopped:R['main']()
            self.assertEqual(stopped.exception.code,1)
            saved=json.loads((output/'run.json').read_bytes())
            self.assertFalse(saved['diagnosticValid']);self.assertFalse(saved['accepted'])
            self.assertEqual(saved['failureReason'],'Offline runtime preflight failed')
            self.assertTrue((output/'artifact/run.json').is_file())
            self.assertEqual(json.loads((output/'artifact/run.json').read_bytes()),saved)
        self.assertEqual(strict,[manifest['model']['url'],*[r['url'] for r in manifest['wheels']],manifest['keyboardsLicense']['url']])
        self.assertEqual(legacy,fixtures['recordedKeyboards'])
        self.assertEqual(children,['runtime-install','offline-preflight'])
        self.assertTrue({'LICENSE','model-card.md','copyright'} <= set(copies))


if __name__=='__main__':unittest.main()
