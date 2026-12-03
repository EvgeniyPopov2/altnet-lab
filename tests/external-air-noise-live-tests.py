"""Pure lifecycle, source-window and unchanged speech-policy regressions."""
from pathlib import Path
import hashlib
import json
import runpy
import tempfile
import unittest
from unittest.mock import patch
import numpy as np

HERE = Path(__file__).resolve().parent
PROBE = runpy.run_path(str(HERE / 'external-air-noise-probe.py'))
LIVE = runpy.run_path(str(HERE / 'external-air-noise-live.py'))
ANALYSE = runpy.run_path(str(HERE / 'external-air-noise-analyse.py'))
CORPUS = runpy.run_path(str(HERE / 'external-air-noise-corpus.py'))
CORE = runpy.run_path(str(HERE / 'air-noise-reference.py'))


def report():
    rows = [{'index': i, 'preset': ('off', 'balanced', 'strong')[i % 3],
        'sourceExitCode': 0, 'nativeCommandAcknowledged': True, 'uiReadback': True} for i in range(6)]
    return {'completed': True, 'phases': rows, 'mediaCleanup': {'passed': True},
        'noiseCapture': {'stopped': True, 'files': {'noise-received.pcm': {}, 'noise-microphone.pcm': {}}}}


class TestNoiseLive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = np.random.default_rng(42)
        cls.clean = np.zeros(36 * 16000 + 2560)
        for i in range(9):
            at = round((1.505 + 4*i) * 16000)
            cls.clean[at:at+4000] = rng.normal(0, 100, 4000)

    def test_exact_frozen_criteria(self):
        self.assertEqual(hashlib.sha256((HERE / 'air-noise-reference.py').read_bytes()).hexdigest(),
            '48240bd8c90af38f1d325fdfa143df9480f536c33970a7de8473f137ed85509f')
        self.assertEqual(CORE['EXPECTED'], 9)
        self.assertEqual(CORE['MAX_DELAY'], .120)

    def test_clean_anchor_reused_for_noisy(self):
        lag = 37123
        data = np.zeros(lag + 80*16000)
        data[lag:lag+len(self.clean)] = self.clean
        # A noisy timing error must stay present; it must not be re-calibrated.
        shift = 4000
        start = lag + 40*16000 + shift
        data[start:start+len(self.clean)] = self.clean
        clean, noisy, proof = ANALYSE['split_pair'](self.clean, data)
        self.assertEqual(proof['samples16k'], lag)
        self.assertFalse(proof['noisySearch'])
        np.testing.assert_array_equal(clean, self.clean)
        self.assertFalse(np.array_equal(noisy, self.clean))
        self.assertEqual(np.count_nonzero(noisy[:shift]), 0)

    def test_muted_anchor_rejected(self):
        with self.assertRaises(ValueError):
            ANALYSE['anchor'](self.clean, np.zeros(90*16000))

    def test_truncated_pair_rejected(self):
        with self.assertRaises(ValueError):
            ANALYSE['anchor'](self.clean, np.zeros(70*16000))

    def test_six_exact_phases_and_cleanup(self):
        self.assertTrue(LIVE['diagnostic_complete'](report()))
        for key in ('nativeCommandAcknowledged', 'uiReadback'):
            bad = report(); bad['phases'][2][key] = False
            self.assertFalse(LIVE['diagnostic_complete'](bad))
        for mutate in (lambda r: r['phases'].pop(),
                       lambda r: r['phases'][1].update(preset='off'),
                       lambda r: r['noiseCapture'].update(stopped=False),
                       lambda r: r['mediaCleanup'].update(passed=False)):
            bad = report(); mutate(bad)
            self.assertFalse(LIVE['diagnostic_complete'](bad))

    def test_technical_completion_never_quality(self):
        row = LIVE['new_report']('node1', {'SOURCE': 'a'*40, 'DIGEST': 'b'*64})
        self.assertFalse(row['passed'])
        self.assertFalse(row['productAccepted'])
        self.assertTrue(row['qualityAnalysisPending'])

    def test_runner_bool_mailbox_and_order(self):
        r = LIVE['new_report']('github-ubuntu', {'SOURCE': 'a'*40, 'DIGEST': 'b'*64})
        events = []
        def ui(op, **kwargs):
            events.append((op, kwargs.get('index')))
            if op == 'airview': return {'phase': 'connected'}
            if op in ('air_test_tones', 'av_noise_play'): return True
            if op == 'av_noise_listen': return {'privatePulse': True}
            if op == 'av_noise_progress': return {'done': True}
            if op == 'av_noise_finish': return report()['phases'][kwargs['index']]
            if op == 'av_noise_stop': return report()['noiseCapture']
            if op == 'av_noise_export': return {'exported': True}
        exchanges = []
        def exchange(cfg, slot, value=None):
            exchanges.append((slot, value)); return True
        def wait(fn, accept, *args):
            value = fn(); self.assertTrue(accept(value)); return value
        api = {'dependencies': lambda: ({}, {}, {'exchange': exchange, 'wait': wait}),
            'persist': lambda r: None, 'shutdown_media': lambda ui,r: r.update(mediaCleanup={'passed': True})}
        LIVE['runner'](ui, {'duplex_report': r}, api)
        self.assertTrue(r['diagnosticCompleted'])
        self.assertEqual([i for op,i in events if op == 'av_noise_play'], list(range(6)))
        self.assertTrue(all(value is None or value is True for slot,value in exchanges))
        self.assertLess(events.index(('av_noise_stop', None)), events.index(('av_noise_export', None)))

    def test_failed_phase_still_stops_and_exports(self):
        r = LIVE['new_report']('github-ubuntu', {'SOURCE': 'a'*40, 'DIGEST': 'b'*64})
        stopped = []
        def ui(op, **kwargs):
            if op == 'av_noise_prepare': raise RuntimeError('deliberate')
            if op == 'airview': return {'phase': 'connected'}
            if op == 'air_test_tones': return True
            if op == 'av_noise_stop': stopped.append(op); return report()['noiseCapture']
            if op == 'av_noise_export': stopped.append(op); return {'exported': True}
        api = {'dependencies': lambda: ({}, {}, {'exchange': lambda *a: True,
            'wait': lambda fn,accept,*a: fn()}), 'persist': lambda r: None,
            'shutdown_media': lambda ui,r: r.update(mediaCleanup={'passed': True})}
        with self.assertRaises(RuntimeError): LIVE['runner'](ui, {'duplex_report': r}, api)
        self.assertEqual(stopped, ['av_noise_stop', 'av_noise_export'])
        self.assertFalse(r['diagnosticCompleted'])

    def test_capture_sha_and_boundaries(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'noise-received.pcm'
            path.write_bytes(b'\x01\0' * 40)
            proof = {'bytes': 80, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
            data = ANALYSE['read_capture'](folder, path.name, proof)
            self.assertEqual(len(data), 40)
            with self.assertRaises(ValueError):
                ANALYSE['phase_pcm'](data, {'before': {path.name: 0}, 'after': {path.name: 82}}, path.name)
            path.write_bytes(b'\x02\0' * 40)
            with self.assertRaises(ValueError): ANALYSE['read_capture'](folder, path.name, proof)

    def test_microphone_volume_must_not_change_across_modes(self):
        rows = [{'level': i//3, 'microphoneLevels': {'cleanRms': 100., 'noisyRms': 200.}} for i in range(6)]
        self.assertTrue(ANALYSE['input_level_stability'](rows)['passed'])
        rows[1]['microphoneLevels']['noisyRms'] = 100.
        self.assertFalse(ANALYSE['input_level_stability'](rows)['passed'])

    def test_bad_off_anchor_preserves_other_phases_without_false_pass(self):
        # This tests error isolation, not acoustic arithmetic (frozen above).
        corpus = {}
        for speaker in ('node1', 'node2'):
            for level in range(2):
                corpus[speaker, level] = {'pair': np.ones(8, dtype='<i2'),
                    'clean': np.ones(36*48000, dtype='<i2'), 'noisy': np.ones(36*48000, dtype='<i2'),
                    'words': [np.ones(12000)]*3, 'reference': {'case': level, 'offsetSamples': 240}}
        a = report(); a.update(role='node1', sourceCommit='a'*40, archiveSha256='b'*64)
        b = report(); b.update(role='github-ubuntu', sourceCommit='a'*40, archiveSha256='b'*64)
        for item in (a, b):
            for row in item['phases']:
                row.update(level=row['index']//3, source={'case': row['index']//3,
                    'sha256': hashlib.sha256(np.ones(8, dtype='<i2').tobytes()).hexdigest()},
                    before={name: 0 for name in ('noise-received.pcm','noise-microphone.pcm')},
                    after={name: 80*16000*2 for name in ('noise-received.pcm','noise-microphone.pcm')})
        core = {**CORE, 'measure': lambda *a,**k: {'fixedGains': [{'gainDb': 0.}]},
            'speech_failures': lambda *a,**k: [], 'noise_windows': lambda *a: [],
            'noise_reduction': lambda *a: [], 'accept': lambda *a: {'passed': True}}
        load = runpy.run_path
        def loaded(path):
            return core if Path(path).name == 'air-noise-reference.py' else load(path)
        calls = 0
        def split(clean, recording):
            nonlocal calls
            calls += 1
            if calls == 1: raise ValueError('bad clean anchor')
            return clean.copy(), clean.copy(), {'samples16k': 0}
        namespace = ANALYSE['analyse_endpoint'].__globals__
        with patch.dict(namespace, read_capture=lambda *a: np.ones(80*16000), split_pair=split), \
                patch.object(runpy, 'run_path', side_effect=loaded):
            result = ANALYSE['analyse_endpoint'](a, b, Path('.'), corpus, {})
        self.assertEqual(len(result['rows']), 6)
        self.assertEqual([r['passed'] for r in result['rows']], [False,False,False,True,True,True])
        self.assertIn('sourceToNoisyDiagnostic', result['rows'][1])
        self.assertIn('independent-off-control-unavailable', result['rows'][1]['measurementErrors'])
        self.assertFalse(result['passed'])

    def test_force_kill_does_not_claim_cleanup_success(self):
        class Child:
            def poll(self): return None
            def terminate(self): pass
            def kill(self): self.killed = True
            def wait(self, timeout):
                if not getattr(self, 'killed', False):
                    raise PROBE['subprocess'].TimeoutExpired('owned', timeout)
        proc = Child()
        with self.assertRaises(ValueError): PROBE['stop_owned']([proc])
        self.assertTrue(proc.killed)

    def test_pcm_manifest_frozen_selection(self):
        ref = json.loads((HERE / 'fixtures/air-noise-dpdfnet-full56-reference.json').read_text())
        self.assertEqual(ref['commonScale'], .8030179461396065)
        for speaker, ids in CORPUS['CASES'].items():
            rows = [r for r in ref['cases'] if r['case'] in ids]
            self.assertEqual([r['voiceScale'] for r in rows], [.25, .0625])
            self.assertTrue(all(r['speaker'] == speaker and r['keyboard'] == 1 for r in rows))
        self.assertEqual(CORPUS['PHASES'], ((0,'off'),(0,'balanced'),(0,'strong'),(1,'off'),(1,'balanced'),(1,'strong')))


if __name__ == '__main__':
    unittest.main()
