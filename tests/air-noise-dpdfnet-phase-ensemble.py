"""Fixed causal sub-hop phase ensemble; no product acceptance, dry blend or AGC."""
from pathlib import Path
import argparse
import ctypes as C
import hashlib
import json
import math
import os
import runpy
import signal
import time
import wave

import numpy as np

HERE = Path(__file__).resolve().parent
CASES = tuple(range(56))
VARIANT_GAINS = {'rnnoise':1.,'dpdfnet-2':2.,'dpdfnet-phase2':2.}
VARIANTS = tuple(VARIANT_GAINS)
TAIL_SAMPLES = 7680  # fixed160ms zero trailer, same for all branches; never future peak
RATE = 48000
GATE_SHA = '7d8076536614021c255fad446f88e38fddad2ec30197bd64fee767bc1d63c0fd'
DFN_SHA = 'a5406d0a99da52c17f70d0a27d6d2392a24599b0c0a41e2f7fdec8a972e7ead5'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def require(value, message):
    if not value:
        raise ValueError(message)


def shard_cases(index):
    require(type(index) is int and index==0,'Single fixed pilot only')
    return PILOT_CASES


def load_helpers():
    for name, digest in (('air-noise-gate.py', GATE_SHA), ('air-noise-dfn.py', DFN_SHA)):
        require(sha(HERE / name) == digest, 'Frozen native or corpus helper differs')
    return (runpy.run_path(str(HERE / 'air-noise-gate.py')),
        runpy.run_path(str(HERE / 'air-noise-dfn.py')))


class FixedMakeupStream:
    """Current output hop only: fixed multiplier before existing PCM conversion.

    No input normalization, lookahead peak, dry blend, limiter or state change.
    Gain1 returns the original array unchanged. Conversion saturation remains
    observable and excludes any quality acceptance; it is never auto-corrected.
    """
    def __init__(self, stream, gain):
        require(type(gain) in (int,float) and math.isfinite(gain) and gain in (1.,1.5,2.),
            'Only fixed finite makeup gains1/1.5/2 are permitted')
        self.stream, self.gain, self.hops = stream, float(gain), 0
        self.raw_digest = hashlib.sha256()
        self.metrics = {'domain':'native-model-float32-before-pcm16','makeupGain':self.gain,
            'rawFloatPeak':0.,'afterGainFloatPeak':0.,'source36sRawFloatPeak':0.,
            'source36sAfterGainFloatPeak':0.,'rawOutputSamples':0,'gain1ArrayUnchanged':gain==1.}

    def process(self, samples, sample_rate):
        out=self.stream.process(samples,sample_rate=sample_rate)
        require(out.ndim==1 and len(out) in (0,480) and np.isfinite(out).all(), 'Bad model output')
        require(out.dtype==np.dtype('float32'), 'Expected native float32 model output')
        self.hops+=1;require(self.hops<=3616,'Model hop bound exceeded')
        self.raw_digest.update(out.tobytes())
        peak=float(np.max(np.abs(out))) if len(out) else 0.
        result=out if self.gain==1. else out*np.float32(self.gain)
        require(np.isfinite(result).all(),'Nonfinite makeup output')
        after=float(np.max(np.abs(result))) if len(result) else 0.
        self.metrics['rawFloatPeak']=max(self.metrics['rawFloatPeak'],peak)
        self.metrics['afterGainFloatPeak']=max(self.metrics['afterGainFloatPeak'],after)
        if self.hops<=3600:
            self.metrics['source36sRawFloatPeak']=max(self.metrics['source36sRawFloatPeak'],peak)
            self.metrics['source36sAfterGainFloatPeak']=max(self.metrics['source36sAfterGainFloatPeak'],after)
        self.metrics['rawOutputSamples']+=len(out)
        return result

    def reset(self):self.stream.reset()



PHASE_OFFSETS={'rnnoise':(0,),'dpdfnet-2':(0,),'dpdfnet-phase2':(0,240)}
PILOT_CASES=(0,1,22,23,26,27,54,55)


class PhaseEnsembleStream:
    """Fixed sub-hop offsets; equal-weight aligned outputs, never a dry blend.

    Each member receives all input samples in order through its own short FIFO.
    An output FIFO adds max(offsets)-offset, so every path has identical total
    delay. The original model's hidden delay is common and remains measured by
    the separate clean calibration. No source/word IDs, future peaks or VAD.
    """
    def __init__(self, factory, offsets):
        require(type(offsets) is tuple and all(type(x) is int for x in offsets)
            and offsets in ((0,), (0,240)), 'Unsupported phase geometry')
        self.offsets=offsets
        self.streams=[factory() for _ in offsets]
        self.raw_digest=hashlib.sha256()
        self.branch_digests=[hashlib.sha256() for _ in offsets]
        self.metrics={'phaseOffsets':list(offsets),'branches':len(offsets),
            'extraDelaySamples':max(offsets),'fifoSamples':len(offsets)*max(offsets),
            'inputSamples':0,'outputSamples':0,'branchHops':[0]*len(offsets),
            'branchOutputSamples':[0]*len(offsets),'allFloatsFinite':True,
            'dryBlend':False,'automaticGain':False,'futureInput':False,
            'inputFloatPeak':0.,'outputFloatPeak':0.,'weights':[1./len(offsets)]*len(offsets)}
        self._reset_fifos()

    def _reset_fifos(self):
        self.inputs=[np.zeros(n,dtype=np.float32) for n in self.offsets]
        self.outputs=[np.zeros(max(self.offsets)-n,dtype=np.float32) for n in self.offsets]
        self.calls=0

    @staticmethod
    def fifo(previous, current):
        if not len(previous):return current.copy(),previous
        combined=np.concatenate((previous,current))
        return combined[:480].copy(),combined[480:].copy()

    def process(self,samples,sample_rate):
        require(sample_rate==48000 and isinstance(samples,np.ndarray)
            and samples.dtype==np.float32 and samples.shape==(480,)
            and np.isfinite(samples).all(),'Expected finite one-hop input')
        outs=[]
        self.metrics['inputSamples']+=480
        self.metrics['inputFloatPeak']=max(self.metrics['inputFloatPeak'],float(np.max(np.abs(samples))))
        for i,stream in enumerate(self.streams):
            x,self.inputs[i]=self.fifo(self.inputs[i],samples)
            y=stream.process(x,sample_rate=48000)
            require(isinstance(y,np.ndarray) and y.dtype==np.float32 and y.ndim==1
                and len(y) in (0,480) and np.isfinite(y).all(),'Invalid phase output')
            require(len(y)==480 or self.calls==0,'Unexpected empty phase output')
            self.branch_digests[i].update(y.astype('<f4').tobytes())
            self.metrics['branchHops'][i]+=1
            self.metrics['branchOutputSamples'][i]+=len(y)
            if len(y):y,self.outputs[i]=self.fifo(self.outputs[i],y)
            outs.append(y)
        self.calls+=1
        require(self.calls<=3616 and len({len(y) for y in outs})==1,'Phase coverage differs')
        if not len(outs[0]):return outs[0]
        # Singleton must be bit-exact to the frozen original path. For multiple
        # paths use a bounded float64 accumulator, then one float32 rounding.
        y=outs[0].copy() if len(outs)==1 else (np.sum(outs,axis=0,dtype=np.float64)/len(outs)).astype(np.float32)
        require(np.isfinite(y).all(),'Nonfinite ensemble output')
        self.raw_digest.update(y.astype('<f4').tobytes())
        self.metrics['outputSamples']+=len(y)
        self.metrics['outputFloatPeak']=max(self.metrics['outputFloatPeak'],float(np.max(np.abs(y))))
        return y

    def reset(self):
        for stream in self.streams:stream.reset()
        self._reset_fifos()


def phase_alignment_control(offsets):
    """All samples, not only an impulse or final RMS, on the real FIFO path."""
    class DelayedEcho:
        def __init__(self):self.reset()
        def reset(self):self.previous=None
        def process(self,x,sample_rate):
            out=np.empty(0,dtype=np.float32) if self.previous is None else self.previous
            self.previous=x.copy()
            return out
    source=(np.arange(9600,dtype=np.float32)-4800)/8192
    instance=PhaseEnsembleStream(DelayedEcho,offsets)
    def render():
        result=[]
        for x in source.reshape(-1,480):
            y=instance.process(x,48000)
            result.append(y if len(y) else np.zeros(480,dtype=np.float32))
        return np.concatenate(result)
    first=render();instance.reset();second=render()
    delay=480+max(offsets)
    expected=np.r_[np.zeros(delay,dtype=np.float32),source[:-delay]]
    require(np.array_equal(first,expected) and np.array_equal(first,second),'Causal phase alignment failed')
    return {'offsets':list(offsets),'sourceSamples':len(source),'fixedExtraDelaySamples':max(offsets),
        'sampleExactAlignment':True,'resetExact':True,'nativeModelInference':False,
        'futureInput':False,'dryBlend':False}





def pcm_statistics(raw):
    values=np.frombuffer(raw,'<i2').astype(np.float64)
    require(len(values)==36*RATE+TAIL_SAMPLES,'Incomplete numeric observation')
    main=values[:36*RATE]
    return {'domain':'quantized-pcm16','samples':len(values),'source36sSamples':len(main),
        'peakPcm16':float(np.max(np.abs(values))),'source36sPeakPcm16':float(np.max(np.abs(main))),
        'clippedSamples':int(np.count_nonzero((values>=32767)|(values<=-32768))),
        'source36sClippedSamples':int(np.count_nonzero((main>=32767)|(main<=-32768)))}


def native_render(samples, native, mode, adapter=None):
    """Exactly one source record then filter then actual Opus; fixed zero tail."""
    codec = native['Opus'](speech_budget=True)
    mic = None
    before, after = bytearray(), bytearray()
    try:
        mic = adapter if adapter is not None else native['MicrophoneFilter']()
        if adapter is None:
            mic.configure(mode)
        padded = np.concatenate((samples, np.zeros(TAIL_SAMPLES, dtype='<i2')))
        for frame in padded.reshape(-1, 960):
            pcm = mic.process(frame.tobytes())
            require(type(pcm) is bytes and len(pcm) == 1920, 'Native duration changed')
            before.extend(pcm)
            decoded = codec.decode(codec.encode(pcm))
            require(type(decoded) is bytes and len(decoded) == 1920, 'Codec duration changed')
            after.extend(decoded)
    finally:
        try:
            if mic is not None: mic.reset()
        finally: codec.close()
    return bytes(before), bytes(after)


def original_interleaved(samples, native, mode):
    """Independent uninstrumented original filter/Opus sequence for byte parity."""
    codec, mic = native['Opus'](speech_budget=True), None
    original_pre, original_post = [], []
    try:
        mic = native['MicrophoneFilter']()
        mic.configure(mode)
        for chunk in (samples, np.zeros(TAIL_SAMPLES, dtype='<i2')):
            for record in chunk.reshape(-1,960):
                pcm = mic.process(record.tobytes())
                original_pre.append(pcm)
                original_post.append(codec.decode(codec.encode(pcm)))
    finally:
        try:
            if mic is not None: mic.reset()
        finally: codec.close()
    return b''.join(original_pre), b''.join(original_post)


def exact_records(left, right):
    require(len(left) == len(right) == (36*RATE+TAIL_SAMPLES)*2, 'Incomplete render')
    require(all(left[i:i+1920] == right[i:i+1920] for i in range(0,len(left),1920)),
        'Same-run original interleaved byte parity failed')
    return len(left)//1920


def codec_position_control(native, stream, gain):
    """One-second synthetic control through actual native Opus, no neural model.

    Compare post-model gain with the independently pre-multiplied off input.
    This verifies placement before encode; scaling decoded bytes cannot satisfy
    the same exact codec-input and codec-output comparisons.
    """
    class Echo:
        def process(self,samples,sample_rate):return samples.copy()
        def reset(self):pass
    values=((np.arange(RATE,dtype=np.int64)*31)%4096-2048).astype('<i2')
    p={'hops':0,'hopTotalNs':0,'hopMaxNs':0,'hopOver10ms':0,
        'preSaturationSamples':0,'startupZeroSamples':0}
    model=FixedMakeupStream(Echo(),gain)
    actual=native_render(values,native,'off',stream['FrameAdapter'](model,p))
    # Safe integer-range control; no clipping or peak-selected coefficient.
    expected_source=np.rint(values.astype(np.float32)*np.float32(gain)).astype('<i2')
    expected=original_interleaved(expected_source,native,'off')
    require(len(actual[0])==len(actual[1])==(RATE+TAIL_SAMPLES)*2,'Codec control duration differs')
    require(actual==expected and p['preSaturationSamples']==0,'Actual Opus gain-position control failed')
    return {'realNativeOpus':True,'exactPreAndPost':True,'sourceSeconds':1,
        'recordsPerPass':58,'nativePasses':2,'gain':gain,'modelInference':False}


def write_wave(directory, case, branch, samples):
    path = directory / f'case-{case:03d}-{branch}-first12s.wav'
    with path.open('xb') as stream, wave.open(stream, 'wb') as wav:
        wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(RATE)
        wav.writeframes(np.asarray(samples[:12*RATE], dtype='<i2').tobytes())
    return {'case': case, 'branch': branch, 'name': path.name, 'bytes': path.stat().st_size,
        'sha256': sha(path), 'startSeconds': 0, 'seconds': 12, 'playbackGain': 1.}


def pre_opus_measurement(alignment, measure):
    if alignment.get('valid') is not True:
        return {'measurementValid': False, 'notAssessed': True,
            'reason': 'Independent clean preOpus delay calibration failed; no zero-lag metric inferred.'}
    return {**measure(), 'measurementValid': True}


def calibrate_with_tail(source, output, core):
    """The clean reference includes the identical fixed trailer actually rendered."""
    try:
        require(source.ndim == output.ndim == 1 and len(source) == 36*RATE
            and len(output) == len(source)+TAIL_SAMPLES, 'Unexpected calibration duration')
        padded = np.concatenate((source, np.zeros(TAIL_SAMPLES, dtype=source.dtype)))
        return {'valid': True, **core['calibrate_delay'](padded[::3], output[::3])}
    except ValueError:
        return {'valid': False, 'samples': 0, 'seconds': None, 'provisionalAlignmentOnly': True}


def run(args, report):
    gate, driver = load_helpers()
    harness = driver['load_harness']()
    args.corpus = 'recorded'
    manifest, prepared = harness['prepare'](args)
    reference = json.loads((HERE / 'fixtures/air-noise-dpdfnet-full56-reference.json').read_text(encoding='utf-8'))
    require(tuple(x['case'] for x in reference['cases']) == CASES, 'Fixed cases differ')
    selected=shard_cases(args.shard)
    reference={**reference,'cases':[x for x in reference['cases'] if x['case'] in selected]}
    report.update(shardIndex=args.shard,caseIds=list(selected),qaSourceCommit=args.source_commit)
    report['referenceSha256'] = sha(HERE / 'fixtures/air-noise-dpdfnet-full56-reference.json')
    report['historicalFailureResolved'] = False
    core = runpy.run_path(str(HERE / 'air-noise-reference.py'))
    headroom = runpy.run_path(str(HERE / 'air-noise-headroom.py'))
    probe = runpy.run_path(str(args.probe))
    originals, noises, plan = gate['corpus'](args, harness, manifest, probe, headroom)
    require(plan['commonScale'] == reference['commonScale'], 'Full56 headroom differs')
    report.update(headroom=plan, criteriaSha256=prepared['criteriaSha256'],
        headroomPlannerSha256=prepared['headroomPlannerSha256'], fixtures=prepared['fixtures'])
    native = runpy.run_path(str(args.native / 'voice_transport.py'))
    stream = runpy.run_path(str(HERE/'air-noise-dpdfnet-stream.py'))
    offsets=PHASE_OFFSETS[args.variant]
    report['phaseAlignmentControl']=phase_alignment_control(offsets)
    report['codecGainPositionControl']=codec_position_control(native,stream,VARIANT_GAINS[args.variant])
    proof = report['nativeProof'] = {'renders': [], 'hops': 0, 'hopTotalNs': 0,
        'hopMaxNs': 0, 'hopOver10ms': 0, 'preSaturationSamples': 0, 'startupZeroSamples': 0,
        'originalParityRenders': 0, 'originalParityRecordsPreAndPost': 0,
        'originalDpdf2ParityRenders':0,'originalDpdf2ParityRecordsPreAndPost':0,
        'originalDpdf2RawModelParityRenders':0,'originalDpdf2ParitySeconds':0.}
    factory = None
    makeup_gain=VARIANT_GAINS[args.variant]
    report.update(fixedMakeupGain=makeup_gain,makeupPosition='after-model-before-existing-pcm16-before-Opus',
        makeupUsesFutureSamples=False,makeupDryBlend=False,makeupAutomaticGain=False,
        phaseOffsets=list(offsets),phaseBranches=len(offsets),extraDelaySamples=max(offsets),
        phaseUsesFutureSamples=False,phaseDryBlend=False,phaseAutomaticGain=False)
    if args.variant != 'rnnoise':
        factory = stream['StreamFactory'](args.model)
        report['modelProof'] = factory.proof

    def render(samples, case, branch, filtered):
        mode = ('strong' if case % 2 else 'balanced') if filtered else 'off'
        scaled_model=PhaseEnsembleStream(factory.create,offsets) if filtered and factory else None
        model=FixedMakeupStream(scaled_model,makeup_gain) if scaled_model else None
        adapter = stream['FrameAdapter'](model, proof) if model else None
        saturation_before=proof['preSaturationSamples']
        start, cpu = time.monotonic(), time.process_time()
        before, after = native_render(samples, native, mode, adapter)
        wall, spent = time.monotonic()-start, time.process_time()-cpu
        # All baseline frames and unfiltered controls are checked against original.
        if args.variant == 'rnnoise' or not filtered:
            original_pre, original_post = original_interleaved(samples, native, mode)
            proof['originalParityRecordsPreAndPost'] += exact_records(before,original_pre)+exact_records(after,original_post)
            proof['originalParityRenders'] += 1
        # Gain1 must exactly reproduce the original DPDF2 path in this same process.
        if args.variant=='dpdfnet-2' and filtered:
            parity_began=time.monotonic()
            original=FixedMakeupStream(factory.create(),2.)
            old_proof={'hops':0,'hopTotalNs':0,'hopMaxNs':0,'hopOver10ms':0,
                'preSaturationSamples':0,'startupZeroSamples':0}
            original_pre,original_post=native_render(samples,native,mode,stream['FrameAdapter'](original,old_proof))
            proof['originalDpdf2ParityRecordsPreAndPost']+=exact_records(before,original_pre)+exact_records(after,original_post)
            require(original.raw_digest.hexdigest()==scaled_model.raw_digest.hexdigest(),
                'Original DPDF2 raw model parity failed')
            proof['originalDpdf2ParityRenders']+=1;proof['originalDpdf2RawModelParityRenders']+=1
            proof['originalDpdf2ParitySeconds']+=time.monotonic()-parity_began
        pre, post = (np.frombuffer(raw, '<i2').copy() for raw in (before, after))
        require(len(pre) == len(post) == 36*RATE+TAIL_SAMPLES, 'Incomplete causal drain')
        numeric={'preOpus':pcm_statistics(before),'postOpus':pcm_statistics(after),
            'nativeFloatAvailable':model is not None,'appliedMakeupGain':makeup_gain if model else 1.,
            'preConversionSaturationSamples':proof['preSaturationSamples']-saturation_before,
            'scope':'Complete36s source plus fixed160ms causal trailer; first36s counters are separate.'}
        if model:
            numeric.update(model.metrics,rawModelOutputSha256=model.raw_digest.hexdigest(),
                rawModelOutputSha256Domain='after-phase-alignment-average-before-fixed-makeup',
                rawFloatPeakDomain='after-phase-alignment-average-before-fixed-makeup',
                phaseEnsemble={**scaled_model.metrics,'branchOutputSha256':[h.hexdigest() for h in scaled_model.branch_digests],
                    'alignedMeanSha256':scaled_model.raw_digest.hexdigest()})
        proof['renders'].append({'case':case,'branch':branch,'inputSha256':gate['signal_hash'](samples),
            'preOpusSha256':gate['signal_hash'](pre),'outputSha256':gate['signal_hash'](post),
            'samples':len(pre),'sourceSamples':len(samples),'fixedTrailerSamples':TAIL_SAMPLES,
            'wallSeconds':wall,'cpuSeconds':spent,'numericLevels':numeric})
        return pre, post

    def analyse(samples, words, starts, delay, ref=None, ref_delay=0):
        measured = core['measure'](samples[::3].astype(float), words, starts, probe, delay,
            reference=None if ref is None else ref[::3].astype(float), reference_delay=ref_delay)
        measured.update(clippedSamples=harness['full_rate_clipped'](samples), clippingCheckRate=RATE)
        return measured

    def calibrate(source, output):
        return calibrate_with_tail(source, output, core)

    for ref in reference['cases']:
        case, offset, scale = ref['case'], ref['offsetSamples'], ref['voiceScale']
        words48 = originals[ref['speaker']]
        words = [x[::3] for x in words48]
        clean_float = headroom['clean_source'](words48, scale, offset)*plan['commonScale']
        clean = clean_float.astype('<i2')
        noise = headroom['repeated_noise'](noises[ref['keyboard']], offset)*plan['commonScale']
        mixture = clean_float+noise
        require(np.max(np.abs(mixture)) <= headroom['CEILING']+1e-6, 'Input clips')
        noisy = mixture.astype('<i2')
        gate['verify_inputs'](clean, noisy, ref)
        starts = [1.5+offset/RATE+4*i for i in range(9)]
        source = analyse(clean, words, starts, 0)
        _, clean_opus = render(clean, case, 'clean-opus', False)
        off_delay = calibrate(clean, clean_opus)
        control = analyse(clean_opus, words, starts, off_delay['samples'], clean, 0)
        _, dry = render(noisy, case, 'noisy-off', False)
        clean_pre, clean_filtered = render(clean, case, 'clean-filter', True)
        pre_delay, delay = calibrate(clean, clean_pre), calibrate(clean, clean_filtered)
        clean_proof = analyse(clean_filtered, words, starts, delay['samples'], clean_opus, off_delay['samples'])
        filtered_pre, filtered = render(noisy, case, 'filtered', True)
        measured = analyse(filtered, words, starts, delay['samples'], clean_opus, off_delay['samples'])
        before_codec = pre_opus_measurement(pre_delay,
            lambda: analyse(filtered_pre, words, starts, pre_delay['samples'], clean, 0))
        windows = core['noise_windows'](noise[::3], clean[::3], starts)
        gains = [r['gainDb'] for r in measured['fixedGains']]
        minimum = min(gains) if gains and all(core['finite'](g) for g in gains) else None
        benefit = core['noise_reduction'](dry[::3], filtered[::3], windows,
            off_delay['samples'], delay['samples'], minimum)
        verdict = core['accept'](source, control, clean_proof, measured, benefit)
        if not off_delay['valid'] or not delay['valid']:
            verdict.update(passed=False, classification='diagnostic-invalid-calibration')
        report['cases'].append({'case': case, 'voiceScale': scale, 'mode': ref['mode'],
            'source': source, 'cleanOpus': control, 'cleanFilter': clean_proof,
            'filtered': measured, 'filteredPreOpus': before_codec, 'noise': benefit, 'noiseWindows': windows,
            'delays': {'off': off_delay, 'filtered': delay, 'preOpusDiagnostic': pre_delay},
            'firstPhraseAfterSilence':measured['fixedGains'][:4],
            'laterPhrases':measured['fixedGains'][4:],
            'historicalRnnoisePreExact': ({'clean': gate['signal_hash'](clean_pre[:36*RATE]) == ref['historicalRnnoiseCleanPreSha256'],
                'noisy': gate['signal_hash'](filtered_pre[:36*RATE]) == ref['historicalRnnoiseNoisyPreSha256']}
                if args.variant == 'rnnoise' else None), **verdict})
        # Keep all eight RNNoise modes. DPDFNet labels repeat identical settings;
        # keep each input once and verify paired hashes rather than duplicate WAVs.
        keep = args.variant == 'rnnoise' or case % 2 == 0
        clips = {}
        if keep:
            clips.update({'clean-filter-pre': clean_pre, 'clean-filter': clean_filtered,
                'filtered-pre': filtered_pre, 'filtered': filtered})
        if args.variant == 'rnnoise' and case % 2 == 0:
            clips.update({'clean-source': clean, 'clean-opus': clean_opus, 'noisy-off': dry})
        for branch, samples in clips.items():
            report['pcmEvidence'].append(write_wave(args.output, case, branch, samples))
    if factory is not None:
        for i in range(0,32,8):
            for left,right in zip(proof['renders'][i:i+4],proof['renders'][i+4:i+8]):
                require(all(left[k] == right[k] for k in ('branch','inputSha256','preOpusSha256','outputSha256')),
                    'Identical DPDFNet mode labels did not repeat exactly')
    valid = len(report['cases']) == 8 and len(proof['renders']) == 32
    valid = valid and proof['originalParityRenders'] == (32 if factory is None else 16)
    valid = valid and proof['originalParityRecordsPreAndPost'] == (32 if factory is None else 16)*1808*2
    valid = valid and (factory is None or (proof['hops'] == 16*3616 and proof['startupZeroSamples'] == 16*480))
    expected_parity=16 if args.variant=='dpdfnet-2' else 0
    valid=valid and proof['originalDpdf2ParityRenders']==proof['originalDpdf2RawModelParityRenders']==expected_parity
    valid=valid and proof['originalDpdf2ParityRecordsPreAndPost']==expected_parity*1808*2
    level_valid=all(r['numericLevels']['preConversionSaturationSamples']==0
        and r['numericLevels']['preOpus']['clippedSamples']==0
        and r['numericLevels']['postOpus']['clippedSamples']==0 for r in proof['renders'])
    report.update(status='measured',diagnosticValid=bool(valid),accepted=False,
        makeupLevelValid=level_valid,allEightQualityPassed=level_valid and all(c['passed'] for c in report['cases']))
    require(valid,'Incomplete diagnostic evidence')



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--variant', choices=VARIANTS, required=True)
    parser.add_argument('--shard',type=int,choices=(0,),default=0)
    parser.add_argument('--source-commit',required=True)
    for name in ('native', 'probe', 'speech-dir', 'keyboards-dir', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    for name in ('model',):
        parser.add_argument('--'+name, type=Path)
    parser.add_argument('--host-network-namespace', type=str, required=True)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    if not args.execute:
        print(json.dumps({'status': 'prepared-not-executed', 'accepted': False, 'cases': shard_cases(args.shard)}))
        return
    require(not args.output.exists(), 'New owned output required')
    os.umask(0o077); args.output.mkdir(mode=0o700)
    require(os.readlink('/proc/self/ns/net') != args.host_network_namespace, 'Offline network namespace required')
    report = {'schema':'altnet-dpdfnet-phase-ensemble-pilot-v1','status':'started','accepted':False,
        'diagnosticValid':False,'variant':args.variant,'cases':[],'pcmEvidence':[],
        'driverSha256':sha(__file__),'modelSha256':sha(args.model) if args.model else None,
        'numpyVersion':np.__version__,
        'full56AcceptanceExecuted':False,'criterionChange':False,
        'networkIsolated':True,'native480HopStreaming':args.variant != 'rnnoise',
        'sampleScale':32768 if args.variant != 'rnnoise' else None,
        'sourceDurationSeconds':36,'fixedZeroTrailerSeconds':.160,
        'firstEmptyReturnRepresentedOnTimeAxis':args.variant != 'rnnoise',
        'alignmentPolicy':'One global clean-only delay per branch/level; no per-word or noisy best lag. Invalid clean calibration stays invalid.',
        'limitation':'Eight fixed cases only; no universal quality or physical microphone acceptance.'}
    def terminate(*_):
        raise TimeoutError('Diagnostic wall budget expired')
    signal.signal(signal.SIGTERM, terminate)
    try:
        run(args, report)
    except Exception as error:
        report.update(status='failed-or-inconclusive', diagnosticValid=False, failureClass=type(error).__name__)
        raise
    finally:
        with (args.output/'result.json').open('x', encoding='utf-8') as stream:
            json.dump(report, stream, separators=(',', ':'), allow_nan=False)
    print(json.dumps({'status': report['status'], 'diagnosticValid': report['diagnosticValid'], 'accepted': False}))


if __name__ == '__main__':
    main()
