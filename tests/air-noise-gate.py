"""Четыре диагностических случая DFN hard-mask gate; никогда не release acceptance."""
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
CASES = (0, 22, 52, 54)
VARIANTS = {'upstream': (-10., True), 'min-db-only': (-100., True),
    'energy-only': (-10., False), 'both': (-100., False)}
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


def frame_energy(values):
    # Rust fold accumulates f32 squares sequentially, unlike pairwise np.sum.
    values = np.asarray(values, dtype=np.float32)
    squares = values * values
    return float(np.cumsum(squares, dtype=np.float32)[-1] / np.float32(480))


def gate_reason(energy, lsnr, zeros, threshold, energy_enabled=True):
    require(all(math.isfinite(v) for v in (energy, lsnr)), 'Nonfinite gate evidence')
    boundary = float(np.float32(1e-7))
    if energy_enabled and abs(energy-boundary) <= boundary*480*np.finfo(np.float32).eps:
        return 'ambiguous-energy-boundary'
    if energy_enabled and energy < boundary:
        require(lsnr == -15. and zeros == 480, 'Energy early-return evidence mismatch')
        return 'energy-early-return'
    return 'inference-zero-mask' if lsnr < threshold else 'inference-model'


class ObservedLibrary:
    """Только числовая наблюдаемость ABI; native payload/state не изменяются."""
    def __init__(self, library, threshold, rows, energy_enabled=True):
        self.library, self.threshold, self.rows = library, threshold, rows
        self.energy_enabled = energy_enabled
        self.current = None
        self.df_create = library.df_create
        self.df_get_frame_length = library.df_get_frame_length
        self.df_free = library.df_free

    def begin(self, case, branch):
        require(len(self.rows) < 8, 'Too many filtered renders')
        self.current = {'case': case, 'branch': branch, 'hopSamples': 480, 'frames': [],
            'reasons': {'energy-early-return': 0, 'inference-zero-mask': 0, 'inference-model': 0, 'ambiguous-energy-boundary': 0}}
        self.rows.append(self.current)

    def df_process_frame(self, state, source, output):
        require(self.current is not None and len(self.current['frames']) < 3600, 'Trace window exceeds render')
        values = np.ctypeslib.as_array(source, shape=(480,))
        energy = frame_energy(values)
        lsnr = float(self.library.df_process_frame(state, source, output))
        zeros = int(np.count_nonzero(np.ctypeslib.as_array(output, shape=(480,)) == 0))
        reason = gate_reason(energy, lsnr, zeros, self.threshold, self.energy_enabled)
        self.current['reasons'][reason] += 1
        # Индекс списка — input hop, 10 мс. Это не timestamp выходного слова.
        self.current['frames'].append([energy, lsnr, zeros])
        return lsnr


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
    reference = json.loads((HERE / 'fixtures/air-noise-gate-reference.json').read_text(encoding='utf-8'))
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
    require(sha(args.model) == driver['MODEL_SHA'], 'Official model changed')
    library = driver['bind_library'](args.library, args.library_sha256)
    trace = report['gateTrace'] = []
    threshold, energy_enabled = VARIANTS[args.variant]
    observer = ObservedLibrary(library, threshold, trace, energy_enabled)
    proof = report['nativeProof'] = {'renders': [], 'hops': 0, 'hopTotalNs': 0,
        'hopMaxNs': 0, 'hopOver10ms': 0, 'preSaturationSamples': 0}

    def render(signal, case, branch, filtered):
        codec = native['Opus'](speech_budget=True)
        mic = driver['DeepFilter'](observer, args.model, proof)
        out, before_opus = bytearray(), hashlib.sha256()
        began = time.monotonic()
        try:
            if filtered:
                observer.begin(case, branch)
            mic.configure('balanced' if filtered else 'off')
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
        clean_opus, _ = render(clean, case, 'clean-opus', False)
        off_delay = calibrate(clean, clean_opus)
        control = analyse(clean_opus, words, starts, off_delay['samples'], clean, 0)
        dry, _ = render(noisy, case, 'noisy-off', False)
        clean_filtered, clean_hash = render(clean, case, 'clean-filter', True)
        delay = calibrate(clean, clean_filtered)
        clean_proof = analyse(clean_filtered, words, starts, delay['samples'], clean_opus, off_delay['samples'])
        filtered, filtered_hash = render(noisy, case, 'filtered', True)
        measured = analyse(filtered, words, starts, delay['samples'], clean_opus, off_delay['samples'])
        windows = core['noise_windows'](noise[::3], clean[::3], starts)
        gains = [r['gainDb'] for r in measured['fixedGains']]
        minimum = min(gains) if gains and all(core['finite'](g) for g in gains) else None
        benefit = core['noise_reduction'](dry[::3], filtered[::3], windows,
            off_delay['samples'], delay['samples'], minimum)
        verdict = core['accept'](source, control, clean_proof, measured, benefit)
        if not off_delay['valid'] or not delay['valid']:
            verdict.update(passed=False, classification='diagnostic-invalid-calibration')
        parity = clean_hash == ref['defaultCleanPreOpusSha256'] and filtered_hash == ref['defaultNoisyPreOpusSha256']
        row = {'case': case, 'voiceScale': scale, 'source': source, 'cleanOpus': control,
            'cleanFilter': clean_proof, 'filtered': measured, 'noise': benefit, 'noiseWindows': windows,
            'delays': {'off': off_delay, 'filtered': delay}, 'defaultParity': parity, **verdict}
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
    valid = (len(report['cases']) == 4 and len(proof['renders']) == 16
        and len(trace) == 8 and all(len(row['frames']) == 3600 for row in trace)
        and proof['hops'] == 28800 and (args.variant != 'upstream' or all(r['defaultParity'] for r in report['cases'])))
    report.update(status='measured', diagnosticValid=valid, accepted=False)
    require(valid, 'Pilot baseline parity or complete numeric evidence failed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--variant', choices=tuple(VARIANTS), required=True)
    for name in ('native', 'probe', 'speech-dir', 'keyboards-dir', 'library', 'model', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--library-sha256', required=True)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    if not args.execute:
        print(json.dumps({'status': 'prepared-not-executed', 'accepted': False, 'cases': CASES}))
        return
    require(not args.output.exists(), 'New private output required')
    args.output.mkdir(mode=0o700)
    report = {'schema': 'altnet-dfn-hardgate-pilot-v1', 'status': 'started', 'accepted': False,
        'diagnosticValid': False, 'variant': args.variant, 'cases': [], 'pcmEvidence': [],
        'driverSha256': sha(__file__), 'minDbThreshold': VARIANTS[args.variant][0],
        'energyEarlyGateEnabled': VARIANTS[args.variant][1],
        'librarySha256': args.library_sha256, 'modelSha256': sha(args.model),
        'energyEarlyThreshold': 1e-7, 'energyEarlyReturnUnchanged': VARIANTS[args.variant][1],
        'full56AcceptanceExecuted': False, 'criterionChange': False,
        'inputEnergyDefinition': 'recomputedInputMeanSquare: sequential float32 squares/480; near-boundary is explicitly ambiguous',
        'traceMeaning': 'Input hop index. Energy early-return excludes inference; zero-mask selection can precede delayed OLA output.'}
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
            json.dump(report, stream, indent=2, allow_nan=False); stream.write('\n')
    print(json.dumps({'status': report['status'], 'diagnosticValid': report['diagnosticValid'], 'accepted': False}))


if __name__ == '__main__':
    main()
