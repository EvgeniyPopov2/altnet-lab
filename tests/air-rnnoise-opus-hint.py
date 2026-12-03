"""Offline paired installed RNNoise/Opus experiment; no product modification."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import runpy
import sys
import time
import wave
from types import SimpleNamespace

import numpy as np

HERE = Path(__file__).resolve().parent
RATE, SOURCE_SAMPLES, TAIL = 48000, 36*48000, 7680
TOTAL = SOURCE_SAMPLES + TAIL
SIGNALS = {'auto': None, 'music-hint': 3002}


def require(value, message):
    if not value:
        raise ValueError(message)


def digest(value):
    return hashlib.sha256(value).hexdigest()


def load(name):
    return runpy.run_path(str(HERE/name))


def shard_cases(shard):
    require(type(shard) is int and 0 <= shard < 7, 'Expected shard 0..6')
    return list(range(shard*8, shard*8+8))


def codec_open(codec_type, signal):
    require(signal in (None, 3002), 'Only automatic or MUSIC signal is allowed')
    codec = codec_type(speech_budget=True)
    try:
        if signal is not None:
            require(codec.lib.opus_encoder_ctl(codec.encoder, 4024, ctypes.c_int(signal)) == 0,
                    'Opus rejected signal hint')
        readback = {}
        for key, request in (('bitrate', 4003), ('constrainedVbr', 4021), ('signal', 4025)):
            value = ctypes.c_int()
            require(codec.lib.opus_encoder_ctl(codec.encoder, request, ctypes.byref(value)) == 0,
                    'Opus readback failed')
            readback[key] = value.value
        require(readback == {'bitrate': 20000, 'constrainedVbr': 1,
                            'signal': -1000 if signal is None else 3002}, 'Codec policy changed')
        require(codec.packet_limit == 64, 'Packet budget changed')
        return codec, readback
    except BaseException:
        codec.close()
        raise


def pcm_stats(data):
    values = np.frombuffer(data, '<i2')
    return {'samples': len(values), 'sha256': digest(data),
            'peakPcm16': int(np.max(np.abs(values.astype(np.int32)), initial=0)),
            'clippedSamples': int(np.count_nonzero((values >= 32767) | (values <= -32768)))}


def process_records(source, native, mode, signal=None, filtered_input=False):
    """One actual 960-sample filter/codec record; only signal ctl differs."""
    require(type(source) is bytes and len(source) > 0 and len(source) % 1920 == 0,
            'Expected complete 20 ms records')
    codec, readback = codec_open(native['Opus'], signal)
    mic = None
    before, after = bytearray(), bytearray()
    modes = {'silk': 0, 'hybrid': 0, 'celt': 0}
    count = encoded_bytes = largest = 0
    began_cpu, began = time.process_time(), time.monotonic()
    try:
        if not filtered_input:
            mic = native['MicrophoneFilter']()
            mic.configure(mode)
        for offset in range(0, len(source), 1920):
            frame = source[offset:offset+1920]
            pcm = frame if filtered_input else mic.process(frame)
            require(type(pcm) is bytes and len(pcm) == 1920, 'Filter duration changed')
            before.extend(pcm)
            packet = codec.encode(pcm)
            require(type(packet) is bytes and 0 < len(packet) <= 64, 'Packet exceeds policy')
            config = packet[0] >> 3
            modes['silk' if config < 12 else 'hybrid' if config < 16 else 'celt'] += 1
            decoded = codec.decode(packet)
            require(type(decoded) is bytes and len(decoded) == 1920, 'Codec duration changed')
            after.extend(decoded)
            count += 1
            encoded_bytes += len(packet)
            largest = max(largest, len(packet))
    finally:
        try:
            if mic is not None:
                mic.reset()
        finally:
            codec.close()
    seconds = len(source)/96000
    return bytes(before), bytes(after), {
        'codecReadback': readback, 'recordSamples': 960, 'packetLimit': 64,
        'records': count, 'packetModes': modes, 'encodedBytes': encoded_bytes,
        'maximumPacketBytes': largest, 'meanKbps': encoded_bytes*8/seconds/1000,
        'cpuSeconds': time.process_time()-began_cpu, 'wallSeconds': time.monotonic()-began,
        'preOpus': pcm_stats(before), 'postOpus': pcm_stats(after)}


def paired(source, native, mode):
    pre, auto, stats = process_records(source, native, mode)
    buffered_pre, repeated, repeated_stats = process_records(pre, native, mode, filtered_input=True)
    require(buffered_pre == pre and repeated == auto, 'Same-run original/buffered parity failed')
    music_pre, music, music_stats = process_records(pre, native, mode, 3002, True)
    require(music_pre == pre, 'Hint changed filter input')
    return {'pre': pre, 'auto': auto, 'music-hint': music,
            'stats': {'auto': stats, 'music-hint': music_stats},
            'parity': {'originalInterleavedEqualsBuffered': True,
                       'preBytes': len(pre), 'postBytes': len(auto),
                       'repeatedPostSha256': repeated_stats['postOpus']['sha256']}}


def calibrate(core, source, output):
    require(len(source) == SOURCE_SAMPLES and len(output) == TOTAL, 'Calibration duration changed')
    clean = np.pad(source, (0, TAIL))
    try:
        return {'valid': True, **core['calibrate_delay'](clean[::3].astype(float), output[::3].astype(float))}
    except ValueError as error:
        return {'valid': False, 'samples': None, 'reason': str(error), 'perPartRealignment': False}


def verdict(core, source, clean, filtered_clean, filtered, noise, delays):
    result = core['accept'](source, clean, filtered_clean, filtered, noise)
    if not all(row['valid'] for row in delays):
        result['passed'] = False
        result['classification'] = 'source-control-invalid'
        result['sourceControlFailures'] = [*result['sourceControlFailures'], 'unvalidated-clean-delay']
    return result


def save_wav(out, name, data):
    path = out/name
    require(not path.exists(), 'Refuse PCM overwrite')
    with wave.open(str(path), 'wb') as wav:
        wav.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
        wav.writeframes(data[:12*RATE*2])
    return {'name': name, 'sha256': digest(path.read_bytes()), 'bytes': path.stat().st_size,
            'retainedSeconds': 12, 'fullMeasurementSeconds': 36.16}


def execute(work, shard, out):
    require(sys.platform == 'linux' and sys.version_info[:2] == (3, 10), 'Expected pinned Ubuntu Python')
    require(np.__version__ == '1.26.4', 'NumPy version changed')
    require(os.readlink('/proc/self/ns/net') != (work/'original-namespace').read_text(), 'Network must be isolated')
    pins = json.loads((HERE/'fixtures/air-rnnoise-opus-pins.json').read_bytes())
    for path, row in pins['inheritedFiles'].items():
        require(digest((HERE.parent/path).read_bytes()) == row['sha256'], 'Inherited source changed')
    require(digest((work/'native/voice_transport.py').read_bytes()) == pins['installedVoiceSha256'], 'Native source changed')
    require(digest((work/'native/rnnoise/librnnoise.so').read_bytes()) == pins['rnnoiseSha256'], 'RNNoise binary changed')
    require(not out.exists(), 'Refuse result overwrite')
    out.mkdir(mode=0o700)
    native = runpy.run_path(str(work/'native/voice_transport.py'))
    core, harness, gate, head, probe = [load(n) for n in ('air-noise-reference.py', 'air-noise-offline.py',
        'air-noise-gate.py', 'air-noise-headroom.py', 'external-air-av-probe.py')]
    manifest = json.loads((HERE/'fixtures/air-noise-manifest.json').read_bytes())
    refs = json.loads((HERE/'fixtures/air-noise-dpdfnet-full56-reference.json').read_bytes())
    speakers, noises, plan = gate['corpus'](SimpleNamespace(speech_dir=Path('/usr/share/sounds/alsa'),
        keyboards_dir=work/'keyboards'), harness, manifest, probe, head)
    require(plan['commonScale'] == refs['commonScale'], 'Whole-corpus normalization changed')
    report = {'schema': 'altnet-rnnoise-opus-hint-v1', 'status': 'running', 'accepted': False,
        'diagnosticValid': False, 'criterionChange': False, 'modelDownloaded': False,
        'networkIsolated': True, 'qaSourceCommit': os.environ['GITHUB_SHA'], 'shardIndex': shard,
        'caseIds': shard_cases(shard), 'headroom': plan, 'nativePins': pins,
        'criteriaSha256': digest((HERE/'air-noise-reference.py').read_bytes()),
        'cases': [], 'pcm': [], 'originalParityRenders': 0, 'inputPreParityRenders': 0}
    for ref in refs['cases']:
        case = ref['case']
        if case not in report['caseIds']:
            continue
        raw_words = speakers[ref['speaker']]
        words = [w[::3] for w in raw_words]
        starts = [1.5+ref['offsetSamples']/RATE+j*4 for j in range(9)]
        raw_clean = head['clean_source'](raw_words, ref['voiceScale'], ref['offsetSamples'])*plan['commonScale']
        noise = head['repeated_noise'](noises[ref['keyboard']], ref['offsetSamples'])*plan['commonScale']
        clean, noisy = raw_clean.astype('<i2'), (raw_clean+noise).astype('<i2')
        gate['verify_inputs'](clean, noisy, ref)
        windows = core['noise_windows'](noise[::3], clean[::3], starts)
        branch_inputs = {'clean-opus': (clean, 'off'), 'noisy-off': (noisy, 'off'),
                         'clean-filter': (clean, ref['mode']), 'filtered': (noisy, ref['mode'])}
        data = {name: paired(np.pad(samples, (0, TAIL)).astype('<i2').tobytes(), native, mode)
                for name, (samples, mode) in branch_inputs.items()}
        report['originalParityRenders'] += 4
        report['inputPreParityRenders'] += 4
        def measure(samples, lag, reference=None, ref_lag=0):
            m = core['measure'](samples[::3].astype(float), words, starts, probe, lag,
                reference=reference[::3].astype(float) if reference is not None else None,
                reference_delay=ref_lag)
            m['clippedSamples'] = harness['full_rate_clipped'](samples)
            return m
        source = measure(clean, 0)
        runs = []
        for hint in SIGNALS:
            arrays = {name: np.frombuffer(row[hint], '<i2') for name, row in data.items()}
            off_delay = calibrate(core, clean, arrays['clean-opus'])
            wet_delay = calibrate(core, clean, arrays['clean-filter'])
            off_lag, wet_lag = off_delay['samples'] or 0, wet_delay['samples'] or 0
            control = measure(arrays['clean-opus'], off_lag, clean)
            pristine = measure(arrays['clean-filter'], wet_lag, arrays['clean-opus'], off_lag)
            filtered = measure(arrays['filtered'], wet_lag, arrays['clean-opus'], off_lag)
            gains = [r['gainDb'] for r in filtered['fixedGains']]
            benefit = core['noise_reduction'](arrays['noisy-off'][::3], arrays['filtered'][::3],
                windows, off_lag, wet_lag, min(gains) if all(core['finite'](g) for g in gains) else None)
            runs.append({'hint': hint, **verdict(core, source, control, pristine, filtered, benefit,
                [off_delay, wet_delay]), 'source': source, 'cleanReference': control,
                'cleanFiltered': pristine, 'noisyFiltered': filtered, 'keyboard': benefit,
                'offDelay': off_delay, 'filterDelay': wet_delay,
                'transport': {name: row['stats'][hint] for name, row in data.items()}})
        report['cases'].append({**ref, 'runs': runs, 'noiseWindows': windows,
            'branchParity': {name: row['parity'] for name, row in data.items()}})
        if case % 2 == 0:
            for name in ('clean-opus', 'noisy-off', 'clean-filter', 'filtered'):
                for hint in SIGNALS:
                    report['pcm'].append(save_wav(out, f'case-{case:02}-{name}-{hint}.wav', data[name][hint]))
            for name in ('clean-filter', 'filtered'):
                report['pcm'].append(save_wav(out, f'case-{case:02}-{name}-pre.wav', data[name]['pre']))
        print(case, [r['classification'] for r in runs], flush=True)
    require([x['case'] for x in report['cases']] == report['caseIds'], 'Incomplete cases')
    report.update(status='measured', diagnosticValid=True)
    report['opusLibrarySha256'] = digest(Path('/usr/lib/x86_64-linux-gnu/libopus.so.0').resolve().read_bytes())
    report['originalParityRecordsPreAndPost'] = report['originalParityRenders']*1808*2
    (out/'result.json').write_text(json.dumps(report, allow_nan=False, separators=(',', ':'))+'\n', encoding='utf8')
    require(len(list(out.iterdir())) == 41 and sum(p.stat().st_size for p in out.iterdir()) < 128 << 20,
            'Artifact exceeds bounded quota')
    return report


if __name__ == '__main__':
    execute(Path(sys.argv[1]), int(sys.argv[2]), Path(sys.argv[3]))
