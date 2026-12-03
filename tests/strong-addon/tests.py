"""Pure integration-contract guards; no optional native backend is run here."""
import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

HERE=Path(__file__).absolute().parent


def load(name):
    spec=importlib.util.spec_from_file_location('addon_'+name,HERE/(name+'.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


class Contracts(unittest.TestCase):
    def test_exact_native_prerequisite(self):
        module=load('prepare');builder=module.load_builder()
        proof=module.checked_proof(builder)
        self.assertTrue(proof['accepted'])
        for field in ('accepted','nativeReadyForSeparateAddonIntegrationTest','allSelectedSpeechPassed','selectedNoisePassed'):
            bad=dict(proof);bad[field]=False
            with mock.patch.object(builder,'pinned',return_value=json.dumps(bad).encode()):
                with self.assertRaises(AssertionError):module.checked_proof(builder)

    def test_each_call_uses_default_session_without_factory_argument(self):
        tree=ast.parse((HERE/'native.py').read_bytes())
        calls=[n for n in ast.walk(tree) if isinstance(n,ast.Call) and ast.unparse(n.func)=="api['Session']"]
        self.assertEqual(len(calls),3)
        self.assertTrue(all(not c.args and not c.keywords for c in calls))

    def test_pending_input_capture_is_confirmed_before_cancel(self):
        tree=ast.parse((HERE/'native.py').read_bytes())
        method=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='send_case')
        text=ast.unparse(method)
        self.assertIn('pending_read.set()',text)
        self.assertIn('await asyncio.wait_for(pending_read.wait(), 1)',text)
        self.assertIn('await asyncio.gather(*tasks, waiter, return_exceptions=True)',text)
        self.assertIn('room.broadcast()',text)
        self.assertIn('room.transmit(Writer(), queue, meter)',text)

    def test_clean_controls_and_fixed_lags_are_saved(self):
        text=(HERE/'native.py').read_text(encoding='utf-8')
        self.assertIn("clean-off-auto-decoded.pcm",text)
        self.assertIn("noisy-off-auto-decoded.pcm",text)
        self.assertIn("wet_lag=lag+960",text)
        self.assertIn("starts=[1.5+ref['offsetSamples']/48000+i*4",text)
        self.assertIn("require_gains=True",text)
        self.assertIn("x['rawReductionDb']>=6 and x['gainCompensatedReductionDb']>=6",text)

    def test_generation_scope_is_refreshed_per_record(self):
        tree=ast.parse((HERE/'native.py').read_bytes())
        calls=[n for n in ast.walk(tree) if isinstance(n,ast.Call) and ast.unparse(n.func)=='session.filter_microphone']
        self.assertEqual(len(calls),2)
        self.assertTrue(all(isinstance(c.args[-1],ast.Call) and ast.unparse(c.args[-1].func)=='session.noise_scope' for c in calls))

    def test_loader_and_worker_are_still_source_exact(self):
        b=load('prepare').load_builder()
        prep=json.loads(b.pinned(HERE/'pilot-preparation.json',b.PREP_SHA))
        proof=load('prepare').checked_proof(b)
        for name in (*b.MODULES,'voice_transport.py'):
            self.assertEqual(proof['runtimeSha256'][name],prep['files']['tests/fixtures/strong-pilot/'+name]['sha256'])
        for name in ('loader.py','voice_hook.py'):
            ast.parse((HERE/'templates'/name).read_bytes(),feature_version=(3,10))

    def test_python310_syntax_every_file(self):
        for path in HERE.rglob('*.py'):
            ast.parse(path.read_bytes(),feature_version=(3,10))

    def test_guard_diagnostic_has_finite_error_and_keeps_strict_loader(self):
        tree=ast.parse((HERE/'native.py').read_bytes())
        fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='loader_probe')
        text=ast.unparse(fn)
        self.assertIn("'guardCode'",text)
        self.assertIn("'parent'",text)
        self.assertIn("assert SHA(raw) == expected_sha",text)
        loader=(HERE/'templates/loader.py').read_bytes()
        self.assertEqual(hashlib.sha256(loader).hexdigest(),'f55bcaa2a93d822849c2cb94251ea41d0ef612419d97906d343ef4b0ed96d23f')

    def test_real_probe_reports_parent_rejection_without_raw_error(self):
        tree=ast.parse((HERE/'native.py').read_bytes())
        fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='loader_probe')
        ns=dict(Path=Path,sys=sys,platform=SimpleNamespace(machine=lambda:'x86_64'),
                SHA=lambda raw:hashlib.sha256(raw).hexdigest())
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'actual-probe','exec'),ns)
        raw=b'def supported():return True\ndef verify_payload(**kw):raise ValueError("parent")\n'
        with mock.patch.object(Path,'read_bytes',return_value=raw), mock.patch.object(Path,'lstat',return_value=SimpleNamespace(st_uid=1001,st_mode=0o40755,st_size=4096)):
            result=ns['loader_probe'](Path('/opt/test'),hashlib.sha256(raw).hexdigest())
        self.assertEqual(result['failedStage'],'parentPayload')
        self.assertEqual(result['guardCode'],'parent')
        self.assertFalse(result['factoryAvailable'])
        self.assertNotIn('/opt/test',json.dumps(result))


if __name__=='__main__':unittest.main(verbosity=2)
