"""Pure C ABI/method/runner guards. No model execution, network or Rust build."""
from pathlib import Path
import ast
import copy
import ctypes as C
import hashlib
import io
import json
import runpy
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

HERE = Path(__file__).resolve().parent
driver = SimpleNamespace(**runpy.run_path(str(HERE / 'air-noise-dfn.py')))
runner = SimpleNamespace(**runpy.run_path(str(HERE / 'air-noise-dfn-runner.py')))


class Function:
    def __init__(self, callback):
        self.callback = callback
    def __call__(self, *args):
        return self.callback(*args)


class Library:
    def __init__(self, hop=480, gain=1., nonfinite=False):
        self.hop, self.gain, self.nonfinite = hop, gain, nonfinite
        self.created, self.freed, self.frames = [], [], []
        self.df_create = Function(self.create)
        self.df_free = Function(self.freed.append)
        self.df_get_frame_length = Function(lambda state: self.hop)
        self.df_process_frame = Function(self.process)
    def create(self, *args):
        self.created.append(args)
        return len(self.created)
    def process(self, state, source, output):
        values = np.ctypeslib.as_array(source, shape=(480,)).copy()
        self.frames.append((state, values))
        np.ctypeslib.as_array(output, shape=(480,))[:] = values * self.gain
        if self.nonfinite:
            np.ctypeslib.as_array(output, shape=(480,))[1] = np.nan
        return 2.5


def proof():
    return {'hops': 0, 'hopTotalNs': 0, 'hopMaxNs': 0, 'hopOver10ms': 0,
        'preSaturationSamples': 0, 'renders': []}


def paired_reports():
    def report(variant):
        return {'status': 'measured', 'passed': True, 'nativeExecuted': True,
            'headroom': {'commonScale': .803}, 'fixtures': {'exact': True},
            'criteriaSha256': 'x', 'headroomPlannerSha256': 'y', 'cleanOpusControls': [1],
            'backendExperiment': {'variant': variant, 'diagnosticValid': True,
                'renders': [{'mode': 'off' if i < 42 else 'balanced', 'records': 1800,
                    'inputSha256': str(i), 'outputSha256': str(i)} for i in range(126)]},
            'cases': [{'case': i, 'passed': True, 'classification': 'passed', 'voiceScale': 1.}
                for i in range(56)]}
    return report('rnnoise'), report('dfn3'), {'exitCode': 0, 'terminationReason': None}


class Abi(unittest.TestCase):
    def test_exact_stable_signatures(self):
        lib = Library()
        scope = driver.bind_library.__globals__
        with patch.dict(scope, sha=lambda _: 'a' * 64), patch.object(driver.C, 'CDLL', return_value=lib):
            self.assertIs(driver.bind_library(Path('test.so'), 'a' * 64), lib)
        self.assertEqual(lib.df_create.argtypes, [C.c_char_p, C.c_float])
        self.assertIs(lib.df_get_frame_length.restype, C.c_size_t)
        self.assertEqual(lib.df_process_frame.argtypes, [C.c_void_p, C.POINTER(C.c_float), C.POINTER(C.c_float)])
        self.assertIsNone(lib.df_free.restype)

    def test_all_pcm16_values_roundtrip_normalization_and_two_hops(self):
        lib, info = Library(), proof()
        filtered = driver.DeepFilter(lib, Path('public-model.tar.gz'), info)
        filtered.configure('balanced')
        values = np.arange(-32768, 32768, dtype='<i2')
        padded = np.pad(values, (0, (-len(values)) % 960))
        actual = b''.join(filtered.process(frame.tobytes()) for frame in padded.reshape(-1, 960))
        self.assertEqual(actual, padded.tobytes())
        self.assertEqual(len(lib.frames), len(padded) // 480)
        self.assertEqual(lib.created, [(b'public-model.tar.gz', 100.)])
        self.assertEqual(float(lib.frames[0][1][0]), np.float32(-32768) / np.float32(32767))
        filtered.reset(); filtered.reset()
        self.assertEqual(lib.freed, [1])
        self.assertEqual(info['preSaturationSamples'], 0)

    def test_bypass_does_not_create_model_or_change_pcm(self):
        lib, info = Library(), proof()
        filtered = driver.DeepFilter(lib, Path('model'), info)
        raw = bytes(1920)
        for mode in ('off', 'music'):
            filtered.configure(mode)
            self.assertIs(filtered.process(raw), raw)
        self.assertFalse(lib.created)
        self.assertEqual(info['hops'], 0)

    def test_wrong_hop_frees_state_and_rejects_before_process(self):
        lib = Library(hop=960)
        filtered = driver.DeepFilter(lib, Path('model'), proof())
        with self.assertRaises(ValueError):
            filtered.configure('strong')
        self.assertEqual(lib.freed, [1])
        self.assertFalse(lib.frames)

    def test_new_mode_resets_state_and_both_labels_same_parameters(self):
        lib = Library()
        filtered = driver.DeepFilter(lib, Path('model'), proof())
        filtered.configure('balanced'); filtered.configure('strong')
        self.assertEqual(lib.freed, [1])
        self.assertEqual(lib.created, [(b'model', 100.), (b'model', 100.)])
        filtered.reset()
        self.assertEqual(lib.freed, [1, 2])

    def test_nonfinite_and_bad_record_are_never_converted_to_quiet_pass(self):
        lib = Library(nonfinite=True)
        filtered = driver.DeepFilter(lib, Path('model'), proof())
        filtered.configure('strong')
        for raw in (bytes(1920), bytes(1918)):
            with self.assertRaises(ValueError):
                filtered.process(raw)
        filtered.reset()

    def test_saturation_before_conversion_is_counted(self):
        info = proof()
        filtered = driver.DeepFilter(Library(gain=2.), Path('model'), info)
        filtered.configure('balanced')
        result = np.frombuffer(filtered.process(np.full(960, 20000, dtype='<i2').tobytes()), '<i2')
        self.assertTrue(np.all(result == 32767))
        self.assertEqual(info['preSaturationSamples'], 960)
        filtered.reset()

    def test_observer_records_every_input_and_frees_once(self):
        info, calls = proof(), []
        wrapped = SimpleNamespace(configure=lambda m: calls.append(m), process=lambda pcm: pcm,
            reset=lambda: calls.append('reset'))
        filtered = driver.ObservedFilter(wrapped, info)
        raw = bytes(1920)
        filtered.configure('off')
        filtered.process(raw)
        filtered.reset(); filtered.reset()
        self.assertEqual(info['renders'], [{'mode': 'off', 'records': 1,
            'inputSha256': hashlib.sha256(raw).hexdigest(), 'outputSha256': hashlib.sha256(raw).hexdigest()}])
        self.assertEqual(calls, ['off', 'reset', 'reset'])


class Acceptance(unittest.TestCase):
    def test_complete_comparison_and_unchanged_method(self):
        left, right, run = paired_reports()
        self.assertTrue(runner.compare_results(left, right, run, run)['passed'])
        driver.load_harness()

    def test_changed_input_or_clean_controls_never_paired(self):
        for mutation in ('input', 'off', 'clean', 'headroom', 'criteria'):
            left, right, run = paired_reports()
            if mutation in ('input', 'off'):
                key = 'inputSha256' if mutation == 'input' else 'outputSha256'
                right['backendExperiment']['renders'][0][key] = 'changed'
            else:
                right[{'clean': 'cleanOpusControls', 'headroom': 'headroom', 'criteria': 'criteriaSha256'}[mutation]] = None
            with self.subTest(mutation=mutation):
                value = runner.compare_results(left, right, run, run)
                self.assertFalse(value['passed'])
                self.assertEqual(value['status'], 'inconclusive')

    def test_failed_controls_not_excluded_from_all_56_acceptance(self):
        left, right, run = paired_reports()
        right['cases'][26].update(passed=False, classification='source-control-invalid')
        # Даже противоречивый summary passed=True не спасает невалидную строку.
        value = runner.compare_results(left, right, run, run)
        self.assertFalse(value['passed'])
        self.assertEqual(value['dfnCounts']['source-control-invalid'], 1)

    def test_child_failure_missing_cases_or_stale_backend_never_pass(self):
        left, right, run = paired_reports()
        for code in (-9, 1, 2):
            failed = {**run, 'exitCode': code}
            self.assertFalse(runner.compare_results(left, right, run, failed)['passed'])
        for field in ('cases', 'backend'):
            changed = copy.deepcopy(right)
            if field == 'cases':
                changed['cases'].pop()
            else:
                changed['backendExperiment']['variant'] = 'rnnoise'
            self.assertFalse(runner.compare_results(left, changed, run, run)['passed'])

    def test_quality_failure_still_returns_honest_complete_comparison(self):
        left, right, run = paired_reports()
        left.update(passed=False)
        left['cases'][3].update(passed=False, classification='filter-failed')
        value = runner.compare_results(left, right, {**run, 'exitCode': 1}, run)
        self.assertTrue(value['passed'])
        self.assertEqual(value['classificationChanges'][0]['case'], 3)


class BuildGuards(unittest.TestCase):
    def test_isolated_toolchain_install_disables_only_automatic_self_update(self):
        tree = ast.parse((HERE / 'air-noise-dfn-runner.py').read_text(encoding='utf-8'))
        commands = [node.args[0] for node in ast.walk(tree) if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name) and node.func.id == 'child'
            and node.args and isinstance(node.args[0], ast.List)
            and any(isinstance(item, ast.Constant) and item.value == 'toolchain'
                for item in node.args[0].elts)]
        self.assertEqual(len(commands), 1)
        actual = eval(compile(ast.Expression(commands[0]), '<actual-install-command>', 'eval'),
            {'rustup': '/public/installed/rustup', 'TOOLCHAIN': runner.TOOLCHAIN})
        self.assertEqual(actual, ['/public/installed/rustup', 'toolchain', 'install',
            '1.79.0', '--profile', 'minimal', '--no-self-update'])
        # Исходный инцидент: toolchain installed, затем self-update ищет binary
        # в изолированном CARGO_HOME. Запрещаем именно этот последующий шаг.
        self.assertEqual(actual.count('--no-self-update'), 1)
        self.assertNotIn('--force', actual)

    def test_toolchain_fix_is_exact_one_flag_against_failed_published_runner(self):
        raw = (HERE / 'air-noise-dfn-runner.py').read_bytes()
        token = b", '--no-self-update'"
        self.assertEqual(raw.count(token), 1)
        restored = raw.replace(token, b'')
        self.assertEqual(hashlib.sha256(restored).hexdigest(),
            '81bcfe2e473c3ac457d8f664a7a532083dfba56492d2e2a2568c032017c434f4')
        self.assertNotEqual(hashlib.sha256(raw).digest(), hashlib.sha256(restored).digest())

    def test_artifact_overflow_persists_failed_gate_and_only_small_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = {'passed': True, 'status': 'complete'}
            runner.dump(root / 'run.json', report)
            (root / 'too-large.log').write_bytes(b'x' * 1000)
            with patch.dict(runner.stage_artifacts.__globals__, ARTIFACT_LIMIT=66000):
                self.assertFalse(runner.stage_artifacts(root, report))
            saved = json.loads((root / 'artifact/run.json').read_text(encoding='utf-8'))
            self.assertFalse(saved['passed'])
            self.assertFalse(saved['artifactWithinBudget'])
            self.assertEqual(list((root / 'artifact').iterdir()), [root / 'artifact/run.json'])

    def test_artifact_valid_copies_exact_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = {'passed': False, 'status': 'complete'}
            runner.dump(root / 'run.json', report)
            (root / 'result.json').write_bytes(b'{}\n')
            self.assertTrue(runner.stage_artifacts(root, report))
            self.assertEqual((root / 'artifact/result.json').read_bytes(), b'{}\n')
            self.assertFalse(json.loads((root / 'artifact/run.json').read_text(encoding='utf-8'))['passed'])

    def test_manifest_changes_only_library_output_kind(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / 'libDF/Cargo.toml'
            path.parent.mkdir()
            raw = b'[package]\nversion="0.5.6"\n[lib]\nname = "df"\npath = "src/lib.rs"\n'
            path.write_bytes(raw)
            runner.patch_manifest(root, hashlib.sha256(raw).hexdigest())
            self.assertEqual(path.read_bytes().replace(b'crate-type = ["cdylib"]\n', b''), raw)
            with self.assertRaises(ValueError):
                runner.patch_manifest(root, hashlib.sha256(raw).hexdigest())

    def test_official_manifest_sha_pins_and_rust_time_compatibility(self):
        manifest = json.loads((HERE / 'fixtures/air-noise-dfn-upstream.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['sourceCommit'], driver.UPSTREAM)
        self.assertEqual(manifest['files'][1]['sha256'], driver.MODEL_SHA)
        self.assertEqual(manifest['rustToolchain'], runner.TOOLCHAIN)
        self.assertEqual(runner.TOOLCHAIN, '1.79.0')
        self.assertTrue(all(len(item['sha256']) == 64 for item in manifest['files']))

    def test_download_digest_failure_and_unapproved_url(self):
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / 'source'
            row = {'url': 'https://raw.githubusercontent.com/project/public/file', 'sha256': '0' * 64, 'bytes': 3}
            reply = io.BytesIO(b'abc'); reply.url = row['url']
            with patch.object(runner.urllib.request, 'urlopen', return_value=reply):
                with self.assertRaises(ValueError):
                    runner.download(row, out, float('inf'))
            with self.assertRaises(ValueError):
                runner.download({**row, 'url': 'https://other.invalid/file'}, Path(temporary) / 'other', float('inf'))

    def test_source_links_and_traversal_rejected_before_extraction(self):
        def member(name):
            return SimpleNamespace(name=name, size=0, issym=lambda: False, isdir=lambda: True, isfile=lambda: False)
        for bad in ('../escape', '/absolute', runner.SOURCE_ROOT + '/../../escape'):
            members = [member(bad)] + [member(runner.SOURCE_ROOT + '/' + str(i)) for i in range(184)]
            fake = SimpleNamespace(getmembers=lambda: members)
            with tempfile.TemporaryDirectory() as temporary, patch.object(runner.tarfile, 'open') as op:
                op.return_value.__enter__.return_value = fake
                target = Path(temporary) / 'source'
                with self.assertRaises(ValueError):
                    runner.extract_source(Path('unused'), target)
                self.assertFalse(target.exists())

    def test_git_baseline_refuses_altered_payload(self):
        manifest = {'baselineCommit': 'b' * 40, 'baselineFiles': {'known': {'destination': 'native/known', 'sha256': '0' * 64}}}
        with tempfile.TemporaryDirectory() as temporary, patch.object(runner.subprocess, 'run',
                return_value=SimpleNamespace(stdout=b'unexpected')):
            with self.assertRaises(ValueError):
                runner.git_baseline(Path('unused'), Path(temporary), manifest)
            self.assertFalse((Path(temporary) / 'native').exists())


if __name__ == '__main__':
    unittest.main()
