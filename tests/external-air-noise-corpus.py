"""Публичный исходный корпус для живого звонка; никакого DSP или изменения SNR."""
from pathlib import Path
import argparse
import hashlib
import json
import runpy
import subprocess
import wave
from urllib.parse import urlparse
from urllib.request import urlopen
import numpy as np

HERE = Path(__file__).resolve().parent
RATE = 48000
BODY = 36 * RATE
TAIL = 7680
PAIR_SECONDS = 80
CLEAN_AT = 2
NOISY_AT = 42
SPEAKERS = {'node1': ('Front_Left', 'Side_Right', 'Rear_Center'),
            'node2': ('Rear_Right', 'Front_Center', 'Side_Left')}
VARIANTS = ((0, 1.), (120, 1.), (240, 1.), (360, 1.), (479, 1.), (240, .25), (240, .0625))
CASES = {'node1': (22, 26), 'node2': (50, 54)}
PRESETS = ('off', 'balanced', 'strong')
PHASES = tuple((level, preset) for level in range(2) for preset in PRESETS)


def require(value, message):
    if not value:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pcm(path, ffmpeg):
    data = subprocess.check_output([ffmpeg, '-nostdin', '-v', 'error', '-i', str(path),
        '-t', '4', '-ac', '1', '-ar', str(RATE), '-f', 's16le', '-'], timeout=30)
    require(len(data) == 4 * RATE * 2, 'Recorded keyboard duration differs')
    return np.frombuffer(data, '<i2').astype(float)


def download_recorded(output):
    manifest = json.loads((HERE / 'fixtures/air-noise-manifest.json').read_text(encoding='utf-8'))
    output = Path(output)
    require(not output.exists(), 'Preserve prior downloaded fixtures')
    output.mkdir(mode=0o700, parents=True)
    for row in manifest['recordedKeyboards']:
        require(urlparse(row['url']).scheme == 'https' and urlparse(row['url']).hostname == 'raw.githubusercontent.com', 'Unexpected public source')
        with urlopen(row['url'], timeout=60) as response:
            require(urlparse(response.url).hostname == 'raw.githubusercontent.com', 'Unexpected public source redirect')
            data = response.read(12 * 1024 * 1024 + 1)
        require(len(data) <= 12 * 1024 * 1024 and sha(data) == row['sha256'], 'Public keyboard integrity differs')
        with (output / row['name']).open('xb') as f:
            f.write(data)


def load(speech_dir, keyboard_dir, ffmpeg='ffmpeg'):
    manifest = json.loads((HERE / 'fixtures/air-noise-manifest.json').read_text(encoding='utf-8'))
    reference = json.loads((HERE / 'fixtures/air-noise-dpdfnet-full56-reference.json').read_text(encoding='utf-8'))
    originals = {}
    for speaker, names in SPEAKERS.items():
        originals[speaker] = []
        for name in names:
            path = Path(speech_dir) / (name + '.wav')
            require(sha(path.read_bytes()) == manifest['speech'][path.name], 'Public speech SHA differs')
            with wave.open(str(path), 'rb') as wav:
                require((wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, RATE), 'Speech format differs')
                originals[speaker].append(np.frombuffer(wav.readframes(wav.getnframes()), '<i2').astype(float))
    noises = []
    for row in manifest['recordedKeyboards']:
        path = Path(keyboard_dir) / row['name']
        require(sha(path.read_bytes()) == row['sha256'], 'Recorded keyboard SHA differs')
        noise = pcm(path, ffmpeg)
        energy = (noise.reshape(-1, 480) ** 2).mean(axis=1)
        peak = int(np.argmax(np.convolve(energy, np.ones(35), 'same')))
        noise = np.roll(noise, RATE - peak * 480)
        noise *= 850 / max(1., np.sqrt(np.mean(noise ** 2)))
        noises.append(noise)
    head = runpy.run_path(str(HERE / 'air-noise-headroom.py'))
    plan = head['plan'](originals, noises, VARIANTS)
    require(plan['valid'] and plan['commonScale'] == reference['commonScale'], 'Frozen full56 headroom differs')
    result = {}
    for speaker, ids in CASES.items():
        for level, case in enumerate(ids):
            ref = next(row for row in reference['cases'] if row['case'] == case)
            clean_float = head['clean_source'](originals[speaker], ref['voiceScale'], ref['offsetSamples']) * plan['commonScale']
            noise = head['repeated_noise'](noises[ref['keyboard']], ref['offsetSamples']) * plan['commonScale']
            clean = clean_float.astype('<i2')
            noisy = (clean_float + noise).astype('<i2')
            require(sha(clean.tobytes()) == ref['cleanInputSha256'] and sha(noisy.tobytes()) == ref['noisyInputSha256'], 'Full36 source SHA differs')
            pair = np.zeros(PAIR_SECONDS * RATE, dtype='<i2')
            pair[CLEAN_AT*RATE:CLEAN_AT*RATE+BODY] = clean
            pair[NOISY_AT*RATE:NOISY_AT*RATE+BODY] = noisy
            require(not np.any((pair >= 32767) | (pair <= -32768)), 'Source clipping')
            result[speaker, level] = {'reference': ref, 'clean': clean, 'noisy': noisy,
                'words': originals[speaker], 'noise': noise, 'pair': pair}
    return result, plan


def build(speech_dir, keyboard_dir, output, ffmpeg='ffmpeg'):
    corpus, plan = load(speech_dir, keyboard_dir, ffmpeg)
    output = Path(output)
    require(not output.exists(), 'Preserve prior source evidence')
    output.mkdir(mode=0o700, parents=True)
    rows = {}
    for (speaker, level), row in corpus.items():
        name = f'noise-source-{speaker}-{level}.pcm'
        data = row['pair'].tobytes()
        with (output / name).open('xb') as f:
            f.write(data)
        rows[name] = {'sha256': sha(data), 'bytes': len(data), 'case': row['reference']['case'],
            'cleanInputSha256': row['reference']['cleanInputSha256'], 'noisyInputSha256': row['reference']['noisyInputSha256']}
    proof = {'schema': 'altnet-live-noise-source-v1', 'files': rows,
        'commonScale': plan['commonScale'], 'headroomFromAll56': True,
        'sampleRate': RATE, 'pairSeconds': PAIR_SECONDS, 'cleanAtSeconds': CLEAN_AT,
        'noisyAtSeconds': NOISY_AT, 'originalBodySeconds': 36, 'zeroTrailerSamples': TAIL,
        'productChanged': False, 'nativeExecuted': False}
    with (output / 'noise-sources.json').open('x', encoding='utf-8') as f:
        json.dump(proof, f, indent=2, allow_nan=False)
    return proof


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--speech-dir', type=Path, default=Path('/usr/share/sounds/alsa'))
    parser.add_argument('--keyboard-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--ffmpeg', default='ffmpeg')
    parser.add_argument('--download-recorded', action='store_true')
    args = parser.parse_args()
    if args.download_recorded:
        download_recorded(args.keyboard_dir)
    print(json.dumps(build(args.speech_dir, args.keyboard_dir, args.output, args.ffmpeg)))
