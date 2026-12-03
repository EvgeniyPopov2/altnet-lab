"""Eight fixed cases: original RNNoise versus strictly streaming DPDFNet48k, no product acceptance."""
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
CASES = (0, 1, 22, 23, 26, 27, 54, 55)
VARIANTS = ('rnnoise', 'dpdfnet')
TAIL_SAMPLES = 7680  # fixed160ms zero trailer, same for all branches; never future peak
RATE = 48000
GATE_SHA = '7d8076536614021c255fad446f88e38fddad2ec30197bd64fee767bc1d63c0fd'
DFN_SHA = 'a5406d0a99da52c17f70d0a27d6d2392a24599b0c0a41e2f7fdec8a972e7ead5'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def require(value, message):
    if not value:
        raise ValueError(message)


def load_helpers():
    for name, digest in (('air-noise-gate.py', GATE_SHA), ('air-noise-dfn.py', DFN_SHA)):
        require(sha(HERE / name) == digest, 'Frozen native or corpus helper differs')
    return (runpy.run_path(str(HERE / 'air-noise-gate.py')),
        runpy.run_path(str(HERE / 'air-noise-dfn.py')))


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
    reference = json.loads((HERE / 'fixtures/air-noise-attenuation-reference.json').read_text(encoding='utf-8'))
    require(tuple(x['case'] for x in reference['cases']) == CASES, 'Fixed cases differ')
    report['referenceSha256'] = sha(HERE / 'fixtures/air-noise-attenuation-reference.json')
    report['historicalFailureResolved'] = False
    core = runpy.run_path(str(HERE / 'air-noise-reference.py'))
    headroom = runpy.run_path(str(HERE / 'air-noise-headroom.py'))
    probe = runpy.run_path(str(args.probe))
    originals, noises, plan = gate['corpus'](args, harness, manifest, probe, headroom)
    require(plan['commonScale'] == reference['commonScale'], 'Full56 headroom differs')
    report.update(headroom=plan, criteriaSha256=prepared['criteriaSha256'],
        headroomPlannerSha256=prepared['headroomPlannerSha256'], fixtures=prepared['fixtures'])
    native = runpy.run_path(str(args.native / 'voice_transport.py'))
    proof = report['nativeProof'] = {'renders': [], 'hops': 0, 'hopTotalNs': 0,
        'hopMaxNs': 0, 'hopOver10ms': 0, 'preSaturationSamples': 0, 'startupZeroSamples': 0,
        'originalParityRenders': 0, 'originalParityRecordsPreAndPost': 0}
    factory = None
    if args.variant == 'dpdfnet':
        stream = runpy.run_path(str(HERE/'air-noise-dpdfnet-stream.py'))
        factory = stream['StreamFactory'](args.model)
        report['modelProof'] = factory.proof

    def render(samples, case, branch, filtered):
        mode = ('strong' if case % 2 else 'balanced') if filtered else 'off'
        adapter = stream['FrameAdapter'](factory.create(), proof) if filtered and factory else None
        start, cpu = time.monotonic(), time.process_time()
        before, after = native_render(samples, native, mode, adapter)
        wall, spent = time.monotonic()-start, time.process_time()-cpu
        # All baseline frames and unfiltered controls are checked against original.
        if args.variant == 'rnnoise' or not filtered:
            original_pre, original_post = original_interleaved(samples, native, mode)
            proof['originalParityRecordsPreAndPost'] += exact_records(before,original_pre)+exact_records(after,original_post)
            proof['originalParityRenders'] += 1
        pre, post = (np.frombuffer(raw, '<i2').copy() for raw in (before, after))
        require(len(pre) == len(post) == 36*RATE+TAIL_SAMPLES, 'Incomplete causal drain')
        proof['renders'].append({'case':case,'branch':branch,'inputSha256':gate['signal_hash'](samples),
            'preOpusSha256':gate['signal_hash'](pre),'outputSha256':gate['signal_hash'](post),
            'samples':len(pre),'sourceSamples':len(samples),'fixedTrailerSamples':TAIL_SAMPLES,
            'wallSeconds':wall,'cpuSeconds':spent})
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
    report.update(status='measured',diagnosticValid=bool(valid),accepted=False)
    require(valid,'Incomplete diagnostic evidence')



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--variant', choices=VARIANTS, required=True)
    for name in ('native', 'probe', 'speech-dir', 'keyboards-dir', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    for name in ('model',):
        parser.add_argument('--'+name, type=Path)
    parser.add_argument('--host-network-namespace', type=str, required=True)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    if not args.execute:
        print(json.dumps({'status': 'prepared-not-executed', 'accepted': False, 'cases': CASES}))
        return
    require(not args.output.exists(), 'New owned output required')
    os.umask(0o077); args.output.mkdir(mode=0o700)
    require(os.readlink('/proc/self/ns/net') != args.host_network_namespace, 'Offline network namespace required')
    report = {'schema':'altnet-dpdfnet-streaming-pilot-v1','status':'started','accepted':False,
        'diagnosticValid':False,'variant':args.variant,'cases':[],'pcmEvidence':[],
        'driverSha256':sha(__file__),'modelSha256':sha(args.model) if args.model else None,
        'numpyVersion':np.__version__,
        'full56AcceptanceExecuted':False,'criterionChange':False,
        'networkIsolated':True,'native480HopStreaming':args.variant == 'dpdfnet',
        'sampleScale':32768 if args.variant == 'dpdfnet' else None,
        'sourceDurationSeconds':36,'fixedZeroTrailerSeconds':.160,
        'firstEmptyReturnRepresentedOnTimeAxis':args.variant == 'dpdfnet',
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
