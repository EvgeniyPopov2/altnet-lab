"""RNNoise VAD observation: four conditions, both modes, unchanged output/criteria."""
from pathlib import Path
import argparse
import ctypes as C
import hashlib
import json
import math
import runpy
import signal
import time
import wave

import numpy as np

HERE = Path(__file__).resolve().parent
DRIVER_SHA = 'a5406d0a99da52c17f70d0a27d6d2392a24599b0c0a41e2f7fdec8a972e7ead5'
CASES = (0, 1, 22, 23, 52, 53, 54, 55)
STATS = ('vad', 'nativeHoldHops', 'gainStart', 'gainEnd', 'sourceRms',
    'modelRms', 'delayedDryRms', 'modelDryCorrelation', 'pcmOutputRms', 'modelDryProjection')
RATE = 48000


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def require(value, message):
    if not value:
        raise ValueError(message)


def signal_hash(signal):
    return hashlib.sha256(np.asarray(signal, dtype='<i2').tobytes()).hexdigest()


def verify_inputs(clean, noisy, reference):
    require(signal_hash(clean) == reference['cleanInputSha256'] and
        signal_hash(noisy) == reference['noisyInputSha256'],
        'Pilot input differs from actual full-corpus run')


def bind_library(path, digest):
    require(sha(path) == digest, 'Observer library SHA differs')
    lib = C.CDLL(str(path))
    for name, result, arguments in (
            ('air_noise_create', C.c_void_p, []), ('air_noise_destroy', None, [C.c_void_p]),
            ('air_noise_process', None, [C.c_void_p, C.c_void_p, C.c_void_p, C.c_int]),
            ('air_noise_last', None, [C.c_void_p, C.POINTER(C.c_double)])):
        function = getattr(lib, name); function.restype = result; function.argtypes = arguments
    return lib


class ObservedLibrary:
    def __init__(self, library, rows):
        self.library, self.rows = library, rows
        self.air_noise_create = library.air_noise_create
        self.air_noise_destroy = library.air_noise_destroy
        self.current = None

    def begin(self, case, branch, mode):
        require(len(self.rows) < 16, 'Too many filtered renders')
        self.current = {'case': case, 'branch': branch, 'mode': mode, 'hopSamples': 480, 'frames': []}
        self.rows.append(self.current)

    def air_noise_process(self, state, source, output, balanced):
        require(self.current is not None and len(self.current['frames']) < 3600, 'VAD trace limit exceeded')
        self.library.air_noise_process(state, source, output, balanced)
        values = (C.c_double*len(STATS))()
        self.library.air_noise_last(state, values)
        require(all(math.isfinite(x) for x in values), 'Nonfinite VAD observation')
        require(0 <= values[0] <= 1 and 0 <= values[1] <= 12, 'Invalid native VAD state')
        self.current['frames'].append(list(values))


class ParityFilter:
    def __init__(self, factory, observer, proof):
        self.original, self.observed = factory(), factory()
        self.observed.library = observer
        self.proof, self.mode = proof, 'off'

    def configure(self, mode):
        self.original.configure(mode); self.observed.configure(mode); self.mode = mode

    def process(self, pcm):
        original = self.original.process(pcm)
        observed = self.observed.process(pcm)
        require(original == observed, 'Observer changed actual MicrophoneFilter PCM')
        if self.mode not in ('off','music'):
            self.proof['parityRecords20ms'] += 1
        return original

    def reset(self):
        try:self.observed.reset()
        finally:self.original.reset()


def map_windows(trace, windows):
    """Fixed source windows mapped to the exact two-hop dry ring, not an optimized lag."""
    frames, ages, age = trace['frames'], [], None
    for frame in frames:
        age = 0 if frame[0] >= .78 else None if age is None else age + 1
        ages.append(age)
    output = []
    for row in windows:
        first = math.floor(row['sourceStartSample']/160)+2
        last = math.ceil((row['sourceStartSample']+row['samples'])/160)+2
        require(0 <= first < last <= len(frames), 'Source diagnostic window outside native trace')
        selected, selected_ages = frames[first:last], ages[first:last]
        output.append({**row, 'nativeDryRingHopStart': first, 'nativeDryRingHopEndExclusive': last,
            'vadMinMeanMax': [min(r[0] for r in selected), sum(r[0] for r in selected)/len(selected), max(r[0] for r in selected)],
            'nativeHoldHopsActive': sum(r[1] > 0 for r in selected),
            'nativeGainMin': min(r[3] for r in selected),
            'sinceExistingConfidenceWithin300msHops': sum(x is not None and x <= 30 for x in selected_ages),
            'sinceExistingConfidenceWithin500msHops': sum(x is not None and x <= 50 for x in selected_ages),
            'totalHops': len(selected)})
    return output


def read_pcm(path):
    with wave.open(str(path), 'rb') as wav:
        require((wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, RATE), 'Speech format differs')
        return np.frombuffer(wav.readframes(wav.getnframes()), '<i2').astype(float)


def corpus(args, harness, manifest, probe, headroom):
    originals = {speaker: [read_pcm(args.speech_dir / (name + '.wav')) for name in names]
        for speaker, names in harness['SPEAKERS'].items()}
    noises = []
    for row in manifest['recordedKeyboards']:
        noise = probe['pcm'](args.keyboards_dir / row['name'], RATE, 4)
        require(len(noise) == 4*RATE, 'Keyboard source duration differs')
        energy = (noise.reshape(-1, 480)**2).mean(axis=1)
        peak = int(np.argmax(np.convolve(energy, np.ones(35), 'same')))
        noise = np.roll(noise, RATE-peak*480)
        noise *= 850/max(1., np.sqrt(np.mean(noise**2)))
        noises.append(noise)
    # ВАЖНО: общий scale вычислен по ВСЕМ56 условиям, не четырём выбранным.
    plan = headroom['plan'](originals, noises, harness['VARIANTS'])
    require(plan['valid'], 'Whole-corpus source preflight failed')
    return originals, noises, plan


def run(args, report):
    require(sha(HERE / 'air-noise-dfn.py') == DRIVER_SHA, 'Frozen native driver differs')
    driver = runpy.run_path(str(HERE / 'air-noise-dfn.py'))
    harness = driver['load_harness']()
    args.corpus = 'recorded'
    manifest, prepared = harness['prepare'](args)
    reference = json.loads((HERE / 'fixtures/air-noise-vad-reference.json').read_text(encoding='utf-8'))
    require(tuple(row['case'] for row in reference['cases']) == CASES, 'Pilot selection differs')
    core = runpy.run_path(str(HERE / 'air-noise-reference.py'))
    headroom = runpy.run_path(str(HERE / 'air-noise-headroom.py'))
    probe = runpy.run_path(str(args.probe))
    originals, noises, plan = corpus(args, harness, manifest, probe, headroom)
    require(plan['commonScale'] == reference['commonScale'], 'Whole-corpus scale differs from frozen run')
    report.update(headroom=plan, criteriaSha256=prepared['criteriaSha256'],
        headroomPlannerSha256=prepared['headroomPlannerSha256'], fixtures=prepared['fixtures'])
    # Native импорт и state только ПОСЛЕ общего source preflight.
    native = runpy.run_path(str(args.native / 'voice_transport.py'))
    library = bind_library(args.library, args.library_sha256)
    trace = report['vadTrace'] = []
    observer = ObservedLibrary(library, trace)
    proof = report['nativeProof'] = {'renders': [], 'parityRecords20ms': 0}

    def render(signal, case, branch, filtered, mode):
        codec = native['Opus'](speech_budget=True)
        mic = ParityFilter(native['MicrophoneFilter'], observer, proof)
        out, before_opus = bytearray(), hashlib.sha256()
        began = time.monotonic()
        try:
            if filtered:
                observer.begin(case, branch, mode)
            mic.configure(mode if filtered else 'off')
            for frame in signal.reshape(-1, 960):
                payload = mic.process(frame.tobytes())
                before_opus.update(payload)
                out.extend(codec.decode(codec.encode(payload)))
        finally:
            try:
                mic.reset()
            finally:
                codec.close()
        require(len(out) == 36*RATE*2, 'Native render duration differs')
        raw = np.frombuffer(out, '<i2').copy()
        proof['renders'].append({'case': case, 'branch': branch, 'inputSha256': signal_hash(signal),
            'preOpusSha256': before_opus.hexdigest(), 'outputSha256': signal_hash(raw),
            'wallSeconds': time.monotonic()-began})
        return raw, before_opus.hexdigest()

    def analyse(signal, words, starts, delay, ref=None, ref_delay=0):
        result = core['measure'](signal[::3].astype(float), words, starts, probe, delay,
            reference=None if ref is None else ref[::3].astype(float), reference_delay=ref_delay)
        result['clippedSamples'] = harness['full_rate_clipped'](signal)
        result['clippingCheckRate'] = RATE
        return result

    def calibrate(source, output):
        try:
            return {'valid': True, **core['calibrate_delay'](source[::3], output[::3])}
        except ValueError:
            return {'valid': False, 'samples': 0, 'seconds': None, 'provisionalAlignmentOnly': True}

    for ref in reference['cases']:
        case, offset, scale = ref['case'], ref['offsetSamples'], ref['voiceScale']
        mode = ref['mode']
        words48 = originals[ref['speaker']]
        words = [word[::3] for word in words48]
        clean_float = headroom['clean_source'](words48, scale, offset)*plan['commonScale']
        clean = clean_float.astype('<i2')
        noise = headroom['repeated_noise'](noises[ref['keyboard']], offset)*plan['commonScale']
        mixture = clean_float+noise
        require(np.max(np.abs(mixture)) <= headroom['CEILING']+1e-6, 'Input clips')
        noisy = mixture.astype('<i2')
        verify_inputs(clean, noisy, ref)
        starts = [1.5+offset/RATE+4*i for i in range(9)]
        source = analyse(clean, words, starts, 0)
        clean_opus, _ = render(clean, case, 'clean-opus', False, mode)
        off_delay = calibrate(clean, clean_opus)
        control = analyse(clean_opus, words, starts, off_delay['samples'], clean, 0)
        dry, _ = render(noisy, case, 'noisy-off', False, mode)
        clean_filtered, clean_hash = render(clean, case, 'clean-filter', True, mode)
        delay = calibrate(clean, clean_filtered)
        clean_proof = analyse(clean_filtered, words, starts, delay['samples'], clean_opus, off_delay['samples'])
        filtered, filtered_hash = render(noisy, case, 'filtered', True, mode)
        measured = analyse(filtered, words, starts, delay['samples'], clean_opus, off_delay['samples'])
        windows = core['noise_windows'](noise[::3], clean[::3], starts)
        gains = [r['gainDb'] for r in measured['fixedGains']]
        minimum = min(gains) if gains and all(core['finite'](g) for g in gains) else None
        benefit = core['noise_reduction'](dry[::3], filtered[::3], windows,
            off_delay['samples'], delay['samples'], minimum)
        verdict = core['accept'](source, control, clean_proof, measured, benefit)
        if not off_delay['valid'] or not delay['valid']:
            verdict.update(passed=False, classification='diagnostic-invalid-calibration')
        parity = clean_hash == ref['baselineCleanPreOpusSha256'] and filtered_hash == ref['baselineNoisyPreOpusSha256']
        row = {'case': case, 'mode': mode, 'voiceScale': scale, 'source': source, 'cleanOpus': control,
            'cleanFilter': clean_proof, 'filtered': measured, 'noise': benefit, 'noiseWindows': windows,
            'delays': {'off': off_delay, 'filtered': delay}, 'baselineParity': parity, **verdict}
        report['cases'].append(row)
        # Первый полный цикл из трёх слов, без усиления/нормализации просмотра.
        for branch, samples in {'clean-source': clean, 'clean-opus': clean_opus, 'noisy-off': dry,
            'clean-filter': clean_filtered, 'filtered': filtered}.items():
            path = args.output / f'case-{case:03d}-{branch}-first12s.wav'
            with path.open('xb') as stream, wave.open(stream, 'wb') as wav:
                wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(RATE)
                wav.writeframes(samples[:12*RATE].tobytes())
            report['pcmEvidence'].append({'case': case, 'branch': branch, 'name': path.name,
                'sha256': sha(path), 'bytes': path.stat().st_size, 'startSeconds': 0, 'seconds': 12,
                'playbackGain': 1.})
    valid = (len(report['cases']) == 8 and len(proof['renders']) == 32
        and len(trace) == 16 and all(len(row['frames']) == 3600 for row in trace)
        and proof['parityRecords20ms'] == 28800 and all(r['baselineParity'] for r in report['cases']))
    for row in report['cases']:
        row['vadWindows'] = {}
        for branch, key in (('clean-filter', 'cleanFilter'), ('filtered', 'filtered')):
            series = next(t for t in trace if t['case'] == row['case'] and t['branch'] == branch)
            row['vadWindows'][branch] = map_windows(series, row[key]['fixedGains'])
        noise_windows = [{'occurrence': w['occurrence'], 'sourceStartSample': start, 'samples': w['samples']}
            for w in row['noiseWindows'] for start in w['sourceStarts']]
        series = next(t for t in trace if t['case'] == row['case'] and t['branch'] == 'filtered')
        row['vadNoiseWindows'] = map_windows(series, noise_windows)
    report.update(status='measured', diagnosticValid=valid, accepted=False)
    require(valid, 'Pilot baseline parity or complete numeric evidence failed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('native', 'probe', 'speech-dir', 'keyboards-dir', 'library', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--library-sha256', required=True)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    if not args.execute:
        print(json.dumps({'status': 'prepared-not-executed', 'accepted': False, 'cases': CASES}))
        return
    require(not args.output.exists(), 'New private output required')
    args.output.mkdir(mode=0o700)
    report = {'schema': 'altnet-rnnoise-vad-observation-v1', 'status': 'started', 'accepted': False,
        'diagnosticValid': False, 'cases': [], 'pcmEvidence': [],
        'driverSha256': sha(__file__), 'librarySha256': args.library_sha256,
        'full56AcceptanceExecuted': False, 'criterionChange': False, 'mixingPolicyChanged': False,
        'traceFields': STATS, 'nominalNativeDryDelayHops': 2,
        'traceMeaning': 'Each input hop10ms; dry ring references input2hops earlier. VAD timing is not claimed to be an independent ground-truth speech detector.'}
    def terminate(*_):
        raise TimeoutError('Pilot wall budget expired')
    signal.signal(signal.SIGTERM, terminate)
    try:
        run(args, report)
    except Exception as error:
        report.update(status='failed-or-inconclusive', diagnosticValid=False, failureClass=type(error).__name__)
        raise
    finally:
        with (args.output/'result.json').open('x', encoding='utf-8', newline='\n') as stream:
            json.dump(report, stream, separators=(',', ':'), allow_nan=False); stream.write('\n')
    print(json.dumps({'status': report['status'], 'diagnosticValid': report['diagnosticValid'], 'accepted': False}))


if __name__ == '__main__':
    main()
