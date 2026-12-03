"""Pure causal/setup regressions; real Opus/RNNoise runs only in the offline job."""
import copy
import ast
import ctypes
import hashlib
import json
from pathlib import Path
import runpy
import tempfile
import types
import unittest
from unittest.mock import patch

import numpy as np

HERE = Path(__file__).resolve().parent
D = runpy.run_path(str(HERE/'air-rnnoise-opus-hint.py'))
R = runpy.run_path(str(HERE/'air-rnnoise-opus-hint-runner.py'))


class Codec:
    made = []
    wrong_policy = False
    oversized = False
    def __init__(self, *, speech_budget):
        assert speech_budget
        self.encoder = 1
        self.signal = -1000
        self.packet_limit = 64
        self.closed = False
        self.writes = []
        self.lib = types.SimpleNamespace(opus_encoder_ctl=self.ctl)
        self.made.append(self)
    def ctl(self, encoder, request, value):
        if request == 4024:
            self.signal = value.value
        else:
            value._obj.value = {4003: 30000 if self.wrong_policy else 20000,
                               4021: 1, 4025: self.signal}[request]
        return 0
    def encode(self, value):
        self.writes.append(value)
        self.pending = value
        return b'\x80'*(65 if self.oversized else 3)
    def decode(self, packet):
        return self.pending
    def close(self):
        self.closed = True


class Filter:
    modes = []
    instances = []
    def __init__(self):
        self.mode = None
        self.closed = False
        self.instances.append(self)
    def configure(self, mode):
        self.mode = mode
        self.modes.append(mode)
    def process(self, data):
        x = np.frombuffer(data, '<i2').copy()
        if self.mode == 'balanced':
            x += 1
        elif self.mode == 'strong':
            x += 2
        return x.tobytes()
    def reset(self):
        self.closed = True


class Tests(unittest.TestCase):
    def setUp(self):
        Codec.made = []
        Codec.wrong_policy = Codec.oversized = False
        Filter.modes = []
        Filter.instances = []
        self.native = {'Opus': Codec, 'MicrophoneFilter': Filter}
        self.source = np.arange(1920, dtype='<i2').tobytes()

    def test_balanced_strong_are_really_distinct_and_hint_keeps_pre(self):
        a = D['paired'](self.source, self.native, 'balanced')
        b = D['paired'](self.source, self.native, 'strong')
        self.assertNotEqual(a['pre'], b['pre'])
        self.assertEqual(Filter.modes, ['balanced', 'strong'])
        for result in (a, b):
            self.assertEqual(result['pre'], result['auto'])
            self.assertEqual(result['pre'], result['music-hint'])
            self.assertTrue(result['parity']['originalInterleavedEqualsBuffered'])
        self.assertEqual([x.signal for x in Codec.made], [-1000, -1000, 3002]*2)
        self.assertTrue(all(x.closed for x in Codec.made+Filter.instances))

    def test_only_one_mutating_ctl_and_existing_policy_readback(self):
        codec, policy = D['codec_open'](Codec, 3002)
        self.assertEqual(policy, {'signal': 3002, 'bitrate': 20000, 'constrainedVbr': 1})
        self.assertEqual(codec.packet_limit, 64)
        codec.close()
        with self.assertRaises(ValueError):
            D['codec_open'](Codec, 3001)

    def test_readback_and_packet_regressions_fail_closed(self):
        Codec.wrong_policy = True
        with self.assertRaises(ValueError):
            D['codec_open'](Codec, None)
        self.assertTrue(Codec.made[-1].closed)
        Codec.wrong_policy = False
        Codec.oversized = True
        with self.assertRaises(ValueError):
            D['process_records'](self.source, self.native, 'balanced')
        self.assertTrue(Codec.made[-1].closed and Filter.instances[-1].closed)

    def test_packet_budget_and_mean_rate_count_every_record(self):
        _, _, stats = D['process_records'](self.source, self.native, 'off')
        self.assertEqual(stats['records'], 2)
        self.assertEqual(stats['encodedBytes'], 6)
        self.assertAlmostEqual(stats['meanKbps'], 1.2)
        self.assertEqual(sum(stats['packetModes'].values()), 2)

    def test_original_parity_is_not_just_sha_metadata(self):
        original = Codec.decode
        def altered(codec, packet):
            out = original(codec, packet)
            return b'\x01\x00'+out[2:] if len(Codec.made) == 2 else out
        with patch.object(Codec, 'decode', altered), self.assertRaisesRegex(ValueError, 'parity'):
            D['paired'](self.source, self.native, 'off')

    def test_full_rate_clipping_not_decimated(self):
        x = np.zeros(960, dtype='<i2')
        x[1], x[2] = 32767, -32768
        self.assertEqual(D['pcm_stats'](x.tobytes())['clippedSamples'], 2)

    def test_frozen_real_calibration_equal_tail_no_new_search(self):
        core = runpy.run_path(str(HERE/'air-noise-reference.py'))
        rng = np.random.default_rng(42)
        x = rng.integers(-1000, 1000, 36*48000, dtype=np.int16)
        y = np.pad(x, (2400, 7680-2400))
        out = D['calibrate'](core, x, y)
        self.assertTrue(out['valid'])
        self.assertEqual(out['samples'], 800)
        self.assertFalse(D['calibrate'](core, x, np.zeros_like(y))['valid'])
        with self.assertRaises(ValueError):
            D['calibrate'](core, x, y[:-1])

    def test_invalid_delay_cannot_become_quality_pass(self):
        stub = {'accept': lambda *args: {'passed': True, 'classification': 'passed',
                                       'sourceControlFailures': [], 'filterFailures': []}}
        result = D['verdict'](stub, {}, {}, {}, {}, [], [{'valid': False}])
        self.assertFalse(result['passed'])
        self.assertEqual(result['classification'], 'source-control-invalid')

    def test_all_shards_exact_once(self):
        self.assertEqual([x for s in range(7) for x in D['shard_cases'](s)], list(range(56)))
        for value in (True, -1, 7, .5):
            with self.assertRaises(ValueError):
                D['shard_cases'](value)

    def test_pins_exact_current_voice_and_unchanged_criteria(self):
        pins = json.loads((HERE/'fixtures/air-rnnoise-opus-pins.json').read_bytes())
        for path, row in pins['inheritedFiles'].items():
            self.assertEqual(hashlib.sha256((HERE.parent/path).read_bytes()).hexdigest(), row['sha256'])
        tree = ast.parse((HERE.parent/pins['fixtureVoicePath']).read_bytes())
        node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'MicrophoneFilter')
        native = {'C': ctypes, 'Path': Path, 'SAMPLES': 960, 'VoiceError': RuntimeError}
        exec(compile(ast.Module(body=[node], type_ignores=[]), '<actual MicrophoneFilter>', 'exec'), native)
        pcm = self.source
        mic = native['MicrophoneFilter']()
        for mode in ('off', 'music'):
            mic.configure(mode)
            self.assertEqual(mic.process(pcm), pcm)
        mic.reset()

    def test_prepare_full_contract_downloads_only_numpy_and_keyboards(self):
        prepare = R['prepare']
        calls = []
        actual_sha = prepare.__globals__['sha']
        speech = json.loads((HERE/'fixtures/air-noise-manifest.json').read_bytes())['speech']
        def fake_sha(path):
            if str(path).replace('\\', '/').startswith('/usr/share/sounds/alsa/'):
                return speech[path.name]
            return actual_sha(path)
        def fake_download(row, dest, deadline):
            calls.append(row)
            dest.write_bytes(b'public-input-test')
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)/'new'
            with patch.dict(prepare.__globals__, sha=fake_sha, download=fake_download), \
                 patch.object(prepare.__globals__['subprocess'], 'run') as command, \
                 patch.object(prepare.__globals__['os'], 'readlink', return_value='net:[123]'):
                python, proof = prepare(work, 1e30)
            self.assertEqual(len(calls), 3)
            self.assertEqual(sum(r['name'].startswith('numpy-') for r in calls), 1)
            self.assertFalse(proof['downloadedModel'] or proof['downloadedOrt'])
            self.assertTrue((work/'native/rnnoise/librnnoise.so').is_file())
            self.assertTrue((work/'native/voice_transport.py').is_file())
            self.assertEqual((work/'original-namespace').read_text(), 'net:[123]')
            self.assertEqual(command.call_count, 2)
            self.assertEqual(python, work/'venv/bin/python')

    def test_no_hidden_model_or_ort_import(self):
        source = (HERE/'air-rnnoise-opus-hint.py').read_text()
        self.assertNotIn('import air_dpdf', source)
        self.assertNotIn('import onnxruntime', source)
        self.assertNotIn('FrameAdapter', source)

    def test_completion_requires_each_native_pair_policy_and_success(self):
        result = {'shardIndex': 0, 'caseIds': list(range(8)), 'status': 'measured',
            'diagnosticValid': True, 'accepted': False, 'criterionChange': False,
            'networkIsolated': True, 'modelDownloaded': False, 'originalParityRenders': 32,
            'inputPreParityRenders': 32, 'originalParityRecordsPreAndPost': 32*1808*2, 'cases': []}
        stats = {'records': 1808, 'recordSamples': 960, 'packetLimit': 64,
                 'maximumPacketBytes': 64, 'packetModes': {'silk': 1808},
                 'preOpus': {'samples': 1735680, 'sha256': 'a'*64},
                 'postOpus': {'samples': 1735680, 'sha256': 'b'*64}}
        branches = ('clean-opus', 'noisy-off', 'clean-filter', 'filtered')
        for case in range(8):
            row = {'case': case, 'mode': 'strong' if case % 2 else 'balanced', 'runs': [],
                'branchParity': {b: {'originalInterleavedEqualsBuffered': True,
                    'preBytes': 3471360, 'postBytes': 3471360, 'repeatedPostSha256': 'b'*64} for b in branches}}
            for hint, signal in (('auto', -1000), ('music-hint', 3002)):
                row['runs'].append({'hint': hint, 'passed': False, 'transport': {b: {**copy.deepcopy(stats),
                    'codecReadback': {'bitrate': 20000, 'constrainedVbr': 1, 'signal': signal}} for b in branches}})
            result['cases'].append(row)
        child = {'exitCode': 0, 'terminationReason': None}
        self.assertTrue(R['complete'](result, child))  # Acoustic failure remains diagnostic evidence.
        self.assertFalse(R['complete'](result, {'exitCode': 1, 'terminationReason': None}))
        mutations = [lambda x: x['cases'].pop(),
            lambda x: x['cases'][0].update(mode='strong'),
            lambda x: x['cases'][0]['branchParity']['filtered'].update(originalInterleavedEqualsBuffered=False),
            lambda x: x['cases'][0]['runs'][1]['transport']['filtered']['preOpus'].update(sha256='c'*64),
            lambda x: x['cases'][0]['runs'][1]['transport']['filtered']['codecReadback'].update(bitrate=30000),
            lambda x: x['cases'][0]['runs'][1]['transport']['filtered'].update(maximumPacketBytes=65)]
        for mutate in mutations:
            changed = copy.deepcopy(result)
            mutate(changed)
            self.assertFalse(R['complete'](changed, child))


if __name__ == '__main__':
    unittest.main()
