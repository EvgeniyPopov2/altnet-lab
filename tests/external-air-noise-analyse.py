"""Сохранённые два выхода: один clean-only якорь на пару, прежние критерии речи."""
from pathlib import Path
import hashlib
import json
import math
import runpy
import numpy as np

HERE = Path(__file__).resolve().parent
RATE = 16000
BODY = 36 * RATE
TAIL = 2560
NOISY_DISTANCE = 40 * RATE
MAX_FILE = 64 * 1024 * 1024


def require(value, message):
    if not value:
        raise ValueError(message)


def anchor(clean, recording):
    """Только начало захвата/сети; не one-way delay и не новый акустический порог.

    Максимум ищется по всей отдельной чистой 36.16s ветке, один раз. Тот же
    отсчёт +40s применяется к noisy. Слова и шумовые окна не переравниваются.
    """
    a = np.asarray(clean, dtype=float)
    b = np.asarray(recording, dtype=float)
    require(len(a) == BODY + TAIL and len(a) + NOISY_DISTANCE <= len(b) <= 480 * RATE,
            'Incomplete paired capture window')
    require(np.isfinite(a).all() and np.isfinite(b).all() and np.dot(a, a) > 0, 'Invalid clean reference')
    n = 1 << (len(a) + len(b) - 1).bit_length()
    dots = np.fft.irfft(np.conj(np.fft.rfft(a, n)) * np.fft.rfft(b, n), n)
    limit = len(b) - len(a) - NOISY_DISTANCE
    lag = int(np.argmax(dots[:limit + 1]))
    segment = b[lag:lag + len(a)]
    denominator = math.sqrt(float(np.dot(a, a) * np.dot(segment, segment)))
    corr = float(np.dot(a, segment) / max(1., denominator))
    require(math.isfinite(corr) and corr >= .55, 'Unvalidated live clean capture anchor')
    return {'samples16k': lag, 'correlation': corr, 'source': 'whole-independent-clean-branch',
            'perPartRealignment': False, 'noisySearch': False, 'oneWayLatencyClaimed': False}


def split_pair(clean, recording):
    calibration = anchor(clean, recording)
    lag = calibration['samples16k']
    return (np.asarray(recording[lag:lag + BODY + TAIL], dtype=float),
            np.asarray(recording[lag + NOISY_DISTANCE:lag + NOISY_DISTANCE + BODY + TAIL], dtype=float), calibration)


def read_capture(folder, name, proof):
    path = Path(folder) / name
    require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= MAX_FILE,
            'Capture file missing or oversized')
    data = path.read_bytes()
    require(len(data) % 2 == 0 and len(data) == proof['bytes'] and hashlib.sha256(data).hexdigest() == proof['sha256'],
            'Closed capture SHA differs')
    return np.frombuffer(data, '<i2')


def phase_pcm(recording, phase, name):
    first, last = phase['before'][name], phase['after'][name]
    require(type(first) is int and type(last) is int and first % 2 == last % 2 == 0
        and 0 <= first < last <= len(recording) * 2, 'Malformed capture phase boundary')
    return recording[first // 2:last // 2]


def input_level_stability(rows):
    groups = []
    for level in range(2):
        phases = [row for row in rows if row['level'] == level]
        require(len(phases) == 3, 'Incomplete microphone level controls')
        for branch in ('cleanRms', 'noisyRms'):
            values = [row.get('microphoneLevels', {}).get(branch) for row in phases]
            valid = all(isinstance(value, (int, float)) and math.isfinite(value) and value > 0 for value in values)
            spread = 20 * math.log10(max(values) / min(values)) if valid else None
            groups.append({'level': level, 'branch': branch, 'rangeDb': spread,
                           'passed': valid and spread <= .25})
    return {'passed': all(row['passed'] for row in groups), 'groups': groups,
        'measurementToleranceDb': .25, 'purpose': 'reject unequal actual source volume; no output normalization',
        'qualityThresholdsChanged': False}


def analyse_endpoint(report, peer, folder, corpus, probe):
    core = runpy.run_path(str(HERE / 'air-noise-reference.py'))
    scenario = runpy.run_path(str(HERE / 'external-air-noise-live.py'))
    require(scenario['diagnostic_complete'](report) and scenario['diagnostic_complete'](peer),
            'Both endpoints must finish playback and cleanup')
    require(report['sourceCommit'] == peer['sourceCommit'] and report['archiveSha256'] == peer['archiveSha256'],
            'Endpoints used different installed releases')
    local = 'node1' if report['role'] == 'node1' else 'node2'
    remote = 'node2' if local == 'node1' else 'node1'
    captures = {name: read_capture(folder, name, proof) for name, proof in report['noiseCapture']['files'].items()}
    result, observed = [], {}
    for phase in report['phases']:
        index, level, preset = phase['index'], phase['level'], phase['preset']
        require(level == index // 3 and preset == ('off', 'balanced', 'strong')[index % 3], 'Phase metadata differs')
        partner = peer['phases'][index]
        require(partner['preset'] == preset and partner['level'] == level, 'Peer preset ordering differs')
        for speaker, source in ((local, phase['source']), (remote, partner['source'])):
            row = corpus[speaker, level]
            require(source['sha256'] == hashlib.sha256(row['pair'].tobytes()).hexdigest()
                and source['case'] == row['reference']['case'], 'Actual public source playback differs')
        row = corpus[remote, level]
        source = np.r_[row['clean'][::3].astype(float), np.zeros(TAIL)]
        original_noisy = np.r_[row['noisy'][::3].astype(float), np.zeros(TAIL)]
        words = [word[::3] for word in row['words']]
        starts = [1.5 + row['reference']['offsetSamples'] / 48000 + 4*i for i in range(9)]
        measured = {'index': index, 'level': level, 'preset': preset, 'receivedCase': row['reference']['case'],
            'measurementErrors': [], 'measurementValid': False, 'passed': False}
        result.append(measured)
        clean_out = noisy_out = None
        try:
            output = phase_pcm(captures['noise-received.pcm'], phase, 'noise-received.pcm')
            clean_out, noisy_out, measured['outputAnchor'] = split_pair(source, output)
        except ValueError:
            measured['measurementErrors'].append('output-clean-anchor-invalid')
        local_row = corpus[local, level]
        local_source = np.r_[local_row['clean'][::3].astype(float), np.zeros(TAIL)]
        local_words = [word[::3] for word in local_row['words']]
        mic_failures = ['microphone-anchor-invalid']
        try:
            microphone = phase_pcm(captures['noise-microphone.pcm'], phase, 'noise-microphone.pcm')
            clean_mic, noisy_mic, measured['microphoneAnchor'] = split_pair(local_source, microphone)
            mic_measurement = core['measure'](clean_mic, local_words, starts, probe, 0, reference=local_source)
            mic_failures = core['speech_failures'](mic_measurement, require_gains=True)
            measured['microphoneControl'] = mic_measurement
            measured['microphoneLevels'] = {'cleanRms': float(np.sqrt(np.mean(clean_mic**2))),
                'noisyRms': float(np.sqrt(np.mean(noisy_mic**2))),
                'clippedSamples': int(np.count_nonzero((clean_mic>=32767)|(clean_mic<=-32768))) +
                    int(np.count_nonzero((noisy_mic>=32767)|(noisy_mic<=-32768)))}
        except ValueError:
            measured['measurementErrors'].append('microphone-clean-anchor-invalid')
        measured['microphoneFailures'] = mic_failures
        source_measurement = core['measure'](source, words, starts, probe, 0)
        measured['sourceControl'] = source_measurement
        if clean_out is None:
            measured['acoustic'] = {'passed': False, 'classification': 'measurement-invalid'}
            continue
        measured['sourceToCleanDiagnostic'] = core['measure'](clean_out, words, starts, probe, 0, reference=source)
        measured['sourceToNoisyDiagnostic'] = core['measure'](noisy_out, words, starts, probe, 0, reference=source)
        if preset == 'off':
            observed[level] = (clean_out, noisy_out, mic_failures)
        if level not in observed:
            measured['measurementErrors'].append('independent-off-control-unavailable')
            measured['acoustic'] = {'passed': False, 'classification': 'measurement-invalid'}
            continue
        off_clean, off_noisy, off_mic_failures = observed[level]
        clean_control = core['measure'](off_clean, words, starts, probe, 0, reference=source)
        clean_measurement = core['measure'](clean_out, words, starts, probe, 0, reference=off_clean)
        noisy_measurement = core['measure'](noisy_out, words, starts, probe, 0, reference=off_clean)
        dry_measurement = core['measure'](off_noisy, words, starts, probe, 0, reference=off_clean)
        windows = core['noise_windows'](original_noisy, source, starts)
        gains = [r['gainDb'] for r in noisy_measurement['fixedGains']]
        minimum_gain = min(gains) if all(core['finite'](v) for v in gains) else None
        noise = core['noise_reduction'](off_noisy, noisy_out, windows, 0, 0, minimum_gain)
        acoustic = core['accept'](source_measurement, clean_control, clean_measurement, noisy_measurement, noise)
        if preset == 'off':
            acoustic = {'passed': not core['speech_failures'](clean_control, require_gains=True),
                'classification': 'unfiltered-control', 'noiseSuppressionPassClaimed': False,
                'cleanControlFailures': core['speech_failures'](clean_control, require_gains=True)}
        measured.update({'cleanOpusAndNetworkControl': clean_control,
            'cleanFiltered': clean_measurement, 'filtered': noisy_measurement, 'noisyOff': dry_measurement,
            'noiseWindows': windows, 'noiseReduction': noise, 'acoustic': acoustic,
            'offMicrophoneFailures': off_mic_failures,
            'measurementValid': not mic_failures and not off_mic_failures,
            'passed': not mic_failures and not off_mic_failures and acoustic['passed']})
    stability = input_level_stability(result)
    return {'role': report['role'], 'rows': result, 'inputLevelStability': stability,
        'passed': all(r['passed'] and r.get('microphoneLevels', {}).get('clippedSamples') == 0 for r in result) and stability['passed'],
        'calibration': 'One whole clean capture anchor per phase; same +40s for noisy; no per-word search.',
        'networkOneWayLatencyClaimed': False, 'offline120msDSPDelayClaimed': False,
        'speechSpacingAndPart120msLimitsUnchanged': True, 'physicalAcceptanceClaimed': False}
