"""Eight fixed diagnostic cases: original RNNoise and DFN attenuation, never product acceptance."""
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
VARIANTS = ('rnnoise', 'dfn100', 'dfn35', 'dfn20', 'dfn12')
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


def attenuation_mix(limit):
    require(type(limit) in (float, int) and limit in (100, 35, 20, 12), 'Unexpected attenuation')
    return None if limit >= 100 else 10 ** (-float(limit) / 20)


def bind_attenuation(library):
    # Exact upstream v0.5.6: void df_set_atten_lim(DFState*, float).
    library.df_set_atten_lim.restype = None
    library.df_set_atten_lim.argtypes = [C.c_void_p, C.c_float]
    return library


class ConfiguredLibrary:
    """Use the typed original constructor; setter is bound but not needed to mutate a live stream."""
    def __init__(self, library, limit):
        attenuation_mix(limit)
        self.library, self.limit = library, float(limit)
        self.df_get_frame_length = library.df_get_frame_length
        self.df_free = library.df_free
        self.df_process_frame = library.df_process_frame

    def df_create(self, model, original_default):
        require(original_default == 100., 'Frozen DeepFilter constructor contract changed')
        return self.library.df_create(model, self.limit)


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
    trace = report['gateTrace'] = []
    proof = report['nativeProof'] = {'renders': [], 'hops': 0, 'hopTotalNs': 0,
        'hopMaxNs': 0, 'hopOver10ms': 0, 'preSaturationSamples': 0}
    observer = None
    if args.variant != 'rnnoise':
        require(sha(args.model) == driver['MODEL_SHA'], 'Official model changed')
        library = bind_attenuation(driver['bind_library'](args.library, args.library_sha256))
        configured = ConfiguredLibrary(library, int(args.variant[3:]))
        class Observer(gate['ObservedLibrary']):
            def begin(self, case, branch):
                require(len(self.rows) < 16, 'Filtered render bound exceeded')
                self.current = {'case': case, 'branch': branch, 'hopSamples': 480, 'frames': [],
                    'reasons': {'energy-early-return': 0, 'inference-zero-mask': 0,
                        'inference-model': 0, 'ambiguous-energy-boundary': 0}}
                self.rows.append(self.current)
        observer = Observer(configured, -10., trace, energy_enabled=False)

    def render(samples, case, branch, filtered):
        codec = native['Opus'](speech_budget=True)
        mic = None
        before, after = bytearray(), bytearray()
        start = time.monotonic()
        try:
            mic = (native['MicrophoneFilter']() if observer is None
                else driver['DeepFilter'](observer, args.model, proof))
            if filtered and observer is not None:
                observer.begin(case, branch)
            mic.configure(('strong' if case % 2 else 'balanced') if filtered else 'off')
            for frame in samples.reshape(-1, 960):
                pcm = mic.process(frame.tobytes())
                require(type(pcm) is bytes and len(pcm) == 1920, 'Native duration changed')
                before.extend(pcm)
                after.extend(codec.decode(codec.encode(pcm)))
        finally:
            try:
                if mic is not None:
                    mic.reset()
            finally:
                codec.close()
        require(len(before) == len(after) == 36*RATE*2, 'Incomplete render')
        pre, post = (np.frombuffer(raw, '<i2').copy() for raw in (before, after))
        proof['renders'].append({'case': case, 'branch': branch, 'inputSha256': gate['signal_hash'](samples),
            'preOpusSha256': gate['signal_hash'](pre), 'outputSha256': gate['signal_hash'](post),
            'wallSeconds': time.monotonic()-start})
        return pre, post

    def analyse(samples, words, starts, delay, ref=None, ref_delay=0):
        measured = core['measure'](samples[::3].astype(float), words, starts, probe, delay,
            reference=None if ref is None else ref[::3].astype(float), reference_delay=ref_delay)
        measured.update(clippedSamples=harness['full_rate_clipped'](samples), clippingCheckRate=RATE)
        return measured

    def calibrate(source, output):
        try:
            return {'valid': True, **core['calibrate_delay'](source[::3], output[::3])}
        except ValueError:
            return {'valid': False, 'samples': 0, 'seconds': None, 'provisionalAlignmentOnly': True}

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
            'historicalRnnoisePreExact': ({'clean': gate['signal_hash'](clean_pre) == ref['historicalRnnoiseCleanPreSha256'],
                'noisy': gate['signal_hash'](filtered_pre) == ref['historicalRnnoiseNoisyPreSha256']}
                if args.variant == 'rnnoise' else None), **verdict})
        # Keep all eight RNNoise modes. DFN mode labels repeat identical settings;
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
    if observer is not None:
        for left, right in zip(proof['renders'][::8], proof['renders'][4::8]):
            require(left['inputSha256'] == right['inputSha256'], 'Paired diagnostic inputs differ')
        for i in range(0, 32, 8):
            for left, right in zip(proof['renders'][i:i+4], proof['renders'][i+4:i+8]):
                require(all(left[k] == right[k] for k in ('branch', 'inputSha256', 'preOpusSha256', 'outputSha256')),
                    'Identical DFN mode labels did not repeat exactly')
    valid = len(report['cases']) == 8 and len(proof['renders']) == 32
    valid = valid and (observer is None or (len(trace) == 16 and proof['hops'] == 57600
        and all(len(row['frames']) == 3600 for row in trace)))
    report.update(status='measured', diagnosticValid=bool(valid), accepted=False)
    require(valid, 'Incomplete diagnostic evidence')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--variant', choices=VARIANTS, required=True)
    for name in ('native', 'probe', 'speech-dir', 'keyboards-dir', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    for name in ('library', 'model'):
        parser.add_argument('--'+name, type=Path)
    parser.add_argument('--library-sha256')
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    if not args.execute:
        print(json.dumps({'status': 'prepared-not-executed', 'accepted': False, 'cases': CASES}))
        return
    require(not args.output.exists(), 'New owned output required')
    os.umask(0o077); args.output.mkdir(mode=0o700)
    limit = None if args.variant == 'rnnoise' else int(args.variant[3:])
    report = {'schema': 'altnet-dfn-attenuation-pilot-v1', 'status': 'started', 'accepted': False,
        'diagnosticValid': False, 'variant': args.variant, 'cases': [], 'pcmEvidence': [],
        'driverSha256': sha(__file__), 'minDbThreshold': None if limit is None else -10,
        'energyEarlyReturnEnabled': None if limit is None else False, 'attenuationLimitDb': limit,
        'alignedSpectralDryMix': None if limit is None else attenuation_mix(limit),
        'librarySha256': args.library_sha256, 'modelSha256': sha(args.model) if args.model else None,
        'full56AcceptanceExecuted': False, 'criterionChange': False,
        'traceMeaning': 'Input hop. Energy branch is disabled; LSNR=-15 is not classified as an early-return sentinel.',
        'limitation': 'Eight fixed cases only; no universal quality or physical microphone acceptance.'}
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
