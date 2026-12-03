"""Pure attribution, exact source-scope and non-acceptance regressions."""
from pathlib import Path
import copy
import ctypes as C
import hashlib
import json
import runpy
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

HERE = Path(__file__).resolve().parent
gate = SimpleNamespace(**runpy.run_path(str(HERE/'air-noise-gate.py')))
runner = SimpleNamespace(**runpy.run_path(str(HERE/'air-noise-gate-runner.py')))
base = SimpleNamespace(**runpy.run_path(str(HERE/'air-noise-dfn.py')))


class Energy(unittest.TestCase):
    def test_float32_mean_square_matches_sequential_source_fold(self):
        values = np.linspace(-.001, .001, 480, dtype=np.float32)
        expected = np.float32(0)
        for value in values:
            expected = np.float32(expected + np.float32(value*value))
        expected = np.float32(expected/np.float32(480))
        self.assertEqual(gate.frame_energy(values), float(expected))
        self.assertNotEqual(float(expected), float(np.sqrt(expected)))

    def test_minus15_is_not_inference_when_energy_gate_executed(self):
        self.assertEqual(gate.gate_reason(1e-9, -15., 480, -10., True), 'energy-early-return')
        self.assertEqual(gate.gate_reason(1e-9, -15., 480, -10., False), 'inference-zero-mask')
        self.assertEqual(gate.gate_reason(1e-9, -15., 480, -100., False), 'inference-model')

    def test_model_zero_mask_need_not_immediately_zero_overlap_add_output(self):
        self.assertEqual(gate.gate_reason(1e-5, -15., 0, -10.), 'inference-zero-mask')
        self.assertEqual(gate.gate_reason(1e-5, -15., 0, -100.), 'inference-model')

    def test_boundary_uncertainty_not_forced_into_early_return(self):
        threshold = float(np.float32(1e-7))
        for value in (threshold, threshold*(1-1e-6), threshold*(1+1e-6)):
            self.assertEqual(gate.gate_reason(value, -15., 0, -10.), 'ambiguous-energy-boundary')

    def test_energy_mismatch_or_nonfinite_is_inconclusive(self):
        for args in ((1e-9, -15., 479, -10.), (1e-9, -14., 480, -10.), (float('nan'), -15., 480, -10.)):
            with self.assertRaises(ValueError):
                gate.gate_reason(*args)

    def test_native_float_observer_leaves_buffers_and_return_unchanged(self):
        calls, rows = [], []
        def native(state, source, output):
            values = np.ctypeslib.as_array(source, shape=(480,))
            calls.append(values.copy())
            np.ctypeslib.as_array(output, shape=(480,))[:] = values*.25
            return -12.
        lib = SimpleNamespace(df_process_frame=native, df_create=lambda *_: 1,
            df_get_frame_length=lambda _: 480, df_free=lambda _: None)
        observed = gate.ObservedLibrary(lib, -10., rows)
        observed.begin(22, 'filtered')
        source = np.full(480, .01, np.float32); output = np.empty(480, np.float32)
        value = observed.df_process_frame(1, source.ctypes.data_as(C.POINTER(C.c_float)),
            output.ctypes.data_as(C.POINTER(C.c_float)))
        self.assertEqual(value, -12.)
        self.assertTrue(np.array_equal(source, calls[0]))
        self.assertTrue(np.array_equal(output, source*.25))
        self.assertEqual(rows[0]['reasons']['inference-zero-mask'], 1)
        self.assertEqual(rows[0]['frames'][0][2], 0)

    def test_numeric_trace_is_bounded_before_native_call(self):
        lib = SimpleNamespace(df_process_frame=lambda *_: self.fail('native called beyond quota'),
            df_create=None, df_get_frame_length=None, df_free=None)
        observed = gate.ObservedLibrary(lib, -10., [])
        observed.begin(0, 'filtered')
        observed.current['frames'] = [None]*3600
        with self.assertRaises(ValueError):
            observed.df_process_frame(None, None, None)


class SourceAndInputs(unittest.TestCase):
    def test_four_factorial_patches_change_only_two_exact_tokens(self):
        raw = b'prefix\nmin_db_thresh: -10.,\nif rms < 1e-7 {\n enh.fill(0.);\n return Ok(-15.);\n}\nsuffix\n'
        digest = hashlib.sha256(raw).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp); path = source/'libDF/src/tract.rs';path.parent.mkdir(parents=True)
            for name in runner.VARIANTS:
                path.write_bytes(raw)
                with patch.dict(runner.patch_gate_variant.__globals__, TRACT_SHA=digest):
                    result = runner.patch_gate_variant(source, name)
                actual = path.read_bytes()
                self.assertEqual(actual.replace(b'min_db_thresh: -100.,', b'min_db_thresh: -10.,')
                    .replace(b'if false && rms < 1e-7 {', b'if rms < 1e-7 {'), raw)
                self.assertEqual(b'min_db_thresh: -100.,' in actual, name in ('min-db-only', 'both'))
                self.assertEqual(b'if false &&' in actual, name in ('energy-only', 'both'))
                self.assertTrue(result['otherSourceBytesUnchanged'])

    def test_wrong_upstream_and_unknown_variant_rejected_before_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp);path = source/'libDF/src/tract.rs';path.parent.mkdir(parents=True)
            path.write_bytes(b'unknown')
            for name in ('unknown', 'both'):
                with self.assertRaises(ValueError):
                    runner.patch_gate_variant(source, name)
            self.assertEqual(path.read_bytes(), b'unknown')

    def test_input_hash_rejects_even_one_changed_pcm_sample(self):
        clean, noisy = np.zeros(960, '<i2'), np.ones(960, '<i2')
        reference = {'cleanInputSha256': gate.signal_hash(clean), 'noisyInputSha256': gate.signal_hash(noisy)}
        gate.verify_inputs(clean, noisy, reference)
        noisy[123] += 1
        with self.assertRaises(ValueError):
            gate.verify_inputs(clean, noisy, reference)

    def test_headroom_plan_sees_whole_corpus_before_case_selection(self):
        called = []
        originals = np.ones(48000)
        variants = tuple(range(7))
        harness = {'SPEAKERS': {'a': ('a1','a2','a3'), 'b': ('b1','b2','b3')}, 'VARIANTS': variants}
        manifest = {'recordedKeyboards': [{'name': 'one'}, {'name': 'two'}]}
        args = SimpleNamespace(speech_dir=Path('speech'), keyboards_dir=Path('keys'))
        probe = {'pcm': lambda *_: np.ones(4*48000)}
        def plan(speakers, noises, conditions):
            called.append((len(speakers), len(noises), conditions))
            return {'valid': True, 'commonScale': .8}
        with patch.dict(gate.corpus.__globals__, read_pcm=lambda _: originals):
            gate.corpus(args, harness, manifest, probe, {'plan': plan})
        self.assertEqual(called, [(2, 2, variants)])

    def test_original_drivers_and_criteria_remain_frozen(self):
        self.assertEqual(gate.sha(HERE/'air-noise-dfn.py'), gate.DRIVER_SHA)
        base.load_harness()
        reference = json.loads((HERE/'fixtures/air-noise-gate-reference.json').read_text(encoding='utf-8'))
        self.assertEqual(tuple(row['case'] for row in reference['cases']), gate.CASES)
        self.assertEqual(reference['originalDfnReportSha256'],
            '5ff6d16fc03935c282df03ad1a65a1a08b6d023b751a51dd0fd5876362acc5cb')


def reports():
    def make(variant):
        return {'status': 'measured', 'diagnosticValid': True, 'accepted': False,
            'full56AcceptanceExecuted': False, 'variant': variant, 'headroom': {'scale': .8},
            'fixtures': {'same': True}, 'criteriaSha256': 'x', 'headroomPlannerSha256': 'y',
            'nativeProof': {'renders': [{'case': i//4, 'branch': 'clean-opus' if i%4==0 else 'filtered',
                'inputSha256': str(i), 'outputSha256': str(i)} for i in range(16)]},
            'cases': [{'case': n, 'source': {}, 'cleanOpus': {}, 'passed': True, 'classification': 'passed',
                'filtered': {'train': {'threePartMatches': 9}}} for n in gate.CASES]}
    return make('upstream'), make('both'), {'exitCode': 0, 'terminationReason': None}


class BoundedDiagnostic(unittest.TestCase):
    def test_four_good_cases_never_become_full_acceptance(self):
        left, right, run = reports()
        result = runner.compare_results(left, right, run, run)
        self.assertTrue(result['diagnosticValid'])
        self.assertFalse(result['accepted'])
        self.assertFalse(result['passed'])
        self.assertFalse(result['full56AcceptanceExecuted'])

    def test_control_change_missing_case_or_bad_exit_invalidates_diagnostic(self):
        for mutation in ('control', 'case', 'input', 'exit'):
            left, right, run = reports()
            changed_run = run
            if mutation == 'control':right['cases'][0]['cleanOpus'] = {'changed': True}
            if mutation == 'case':right['cases'].pop()
            if mutation == 'input':right['nativeProof']['renders'][0]['inputSha256'] = 'changed'
            if mutation == 'exit':changed_run = {**run, 'exitCode': 1}
            self.assertFalse(runner.compare_results(left, right, run, changed_run)['diagnosticValid'])

    def test_factorial_artifact_quota_covers_80_clips_but_stays_bounded(self):
        self.assertLess(80*(12*48000*2+44) + 24*(1<<20), runner.ARTIFACT_LIMIT)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp);report = {'passed': False, 'accepted': False, 'diagnosticValid': True}
            runner.dump(root/'run.json', report)
            for i in range(100):(root/f'{i}.log').write_bytes(b'x')
            self.assertTrue(runner.stage_artifacts(root, report))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp);report = {'passed': False, 'accepted': False, 'diagnosticValid': True}
            runner.dump(root/'run.json', report)
            for i in range(129):(root/f'{i}.log').write_bytes(b'x')
            self.assertFalse(runner.stage_artifacts(root, report))
            receipt = json.loads((root/'artifact/run.json').read_text(encoding='utf-8'))
            self.assertFalse(receipt['diagnosticValid'])
            self.assertEqual(len(list((root/'artifact').iterdir())), 1)


if __name__ == '__main__':
    unittest.main()
