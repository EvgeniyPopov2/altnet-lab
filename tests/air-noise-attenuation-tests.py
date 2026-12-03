"""Pure scope, C ABI, evidence and artifact safety tests; no DSP, network or VM."""
from pathlib import Path
import ast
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
pilot = SimpleNamespace(**runpy.run_path(str(HERE/'air-noise-attenuation.py')))
runner = SimpleNamespace(**runpy.run_path(str(HERE/'air-noise-attenuation-runner.py')))


class Binding(unittest.TestCase):
    def test_exact_frozen_helpers_and_eight_inputs(self):
        gate, base = pilot.load_helpers()
        base['load_harness']()
        rows = json.loads((HERE/'fixtures/air-noise-attenuation-reference.json').read_text())
        self.assertEqual(tuple(x['case'] for x in rows['cases']), (0, 1, 22, 23, 26, 27, 54, 55))
        for a,b in zip(rows['cases'][::2], rows['cases'][1::2]):
            self.assertEqual(a['cleanInputSha256'], b['cleanInputSha256'])
            self.assertEqual(a['noisyInputSha256'], b['noisyInputSha256'])
        self.assertFalse(rows['historicalFailureResolved'])

    def test_db_is_amplitude_mix_and_100_disables_floor(self):
        self.assertIsNone(pilot.attenuation_mix(100))
        for db, expected in ((35, .01778279410038923), (20, .1), (12, .251188643150958)):
            self.assertAlmostEqual(pilot.attenuation_mix(db), expected, places=14)
        for value in (True, False, 0, -12, 99, float('nan'), float('inf'), '12'):
            with self.assertRaises(ValueError):
                pilot.attenuation_mix(value)

    def test_typed_setter_and_constructor_only_attenuation_changed(self):
        calls = []
        def create(model, limit):
            calls.append((model, limit))
            return 0x1234
        def setter(*_):
            self.fail('No live setter should be needed')
        lib = SimpleNamespace(df_create=create, df_set_atten_lim=setter,
            df_get_frame_length=lambda _: 480, df_free=lambda _: None, df_process_frame=lambda *_: 1)
        pilot.bind_attenuation(lib)
        self.assertEqual(lib.df_set_atten_lim.argtypes, [C.c_void_p, C.c_float])
        self.assertIsNone(lib.df_set_atten_lim.restype)
        for limit in (100, 35, 20, 12):
            configured = pilot.ConfiguredLibrary(lib, limit)
            self.assertEqual(configured.df_create(b'model', 100.), 0x1234)
            self.assertEqual(calls[-1], (b'model', float(limit)))
            self.assertIs(configured.df_process_frame, lib.df_process_frame)
        with self.assertRaises(ValueError):
            configured.df_create(b'model', 12.)

    def test_original_deepfilter_calls_configured_constructor_and_frees_state(self):
        _, dfn = pilot.load_helpers(); calls=[]
        lib = SimpleNamespace(df_create=lambda *a: calls.append(('create',a)) or 0x1234,
            df_get_frame_length=lambda _:480, df_free=lambda p: calls.append(('free',p)),
            df_process_frame=lambda *_: 1)
        f = dfn['DeepFilter'](pilot.ConfiguredLibrary(lib, 20), Path('model'), {})
        f.configure('balanced'); f.reset(); f.reset()
        self.assertEqual(calls, [('create',(b'model',20.)),('free',0x1234)])


class ExactSource(unittest.TestCase):
    def test_only_energy_return_changed_neither_mask_nor_min_db(self):
        raw = b'prefix\nmin_db_thresh: -10.,\nif rms < 1e-7 {\n enh.fill(0.);\n return Ok(-15.);\n}\nsuffix\n'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); path = root/'libDF/src/tract.rs';path.parent.mkdir(parents=True)
            path.write_bytes(raw)
            with patch.dict(runner.patch_energy_gate.__globals__, TRACT_SHA=hashlib.sha256(raw).hexdigest()):
                proof = runner.patch_energy_gate(root)
            self.assertEqual(path.read_bytes(),raw.replace(b'if rms < 1e-7 {',b'if false && rms < 1e-7 {'))
            self.assertEqual(proof['minDbThresholdUnchanged'],-10)
            self.assertFalse(proof['energyEarlyReturnEnabled'])

    def test_wrong_source_rejected_without_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); path = root/'libDF/src/tract.rs';path.parent.mkdir(parents=True);path.write_bytes(b'wrong')
            with self.assertRaises(ValueError):runner.patch_energy_gate(root)
            self.assertEqual(path.read_bytes(),b'wrong')

    def test_noisy_and_fixed_parts_never_realign(self):
        tree=ast.parse((HERE/'air-noise-attenuation.py').read_text(encoding='utf-8'))
        target=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='run')
        calls=[n for n in ast.walk(target) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='calibrate']
        self.assertEqual([ast.unparse(c) for c in calls],
            ['calibrate(clean, clean_opus)','calibrate(clean, clean_pre)','calibrate(clean, clean_filtered)'])
        accepts=[n for n in ast.walk(target) if isinstance(n,ast.Call) and isinstance(n.func,ast.Subscript)
            and ast.unparse(n.func)=="core['accept']"]
        self.assertEqual([ast.unparse(c) for c in accepts],['core[\'accept\'](source, control, clean_proof, measured, benefit)'])

    def test_workflow_new_branch_locked_build_and_read_only(self):
        text=(HERE.parent/'.github/workflows/noise-attenuation.yml').read_text()
        self.assertIn('branches:\n      - qa/air-noise-attenuation-20261203',text)
        self.assertIn("if: github.ref == 'refs/heads/qa/air-noise-attenuation-20261203'",text)
        self.assertIn('contents: read',text);self.assertIn('timeout-minutes: 20',text)
        raw=(HERE/'air-noise-attenuation-runner.py').read_text(encoding='utf-8')
        self.assertIn("'--locked'",raw);self.assertIn("'--no-self-update'",raw)
        self.assertEqual(raw.count("report['build']['compile'] = child(command"),1)
        self.assertEqual(runner.TOOLCHAIN,'1.79.0')


def reports():
    results={};runs={}
    for variant in runner.VARIANTS:
        native=variant!='rnnoise'
        results[variant]={'status':'measured','diagnosticValid':True,'accepted':False,
            'full56AcceptanceExecuted':False,'criterionChange':False,'variant':variant,
            'headroom':{'scale':.803},'fixtures':{'same':True},'criteriaSha256':'a'*64,
            'headroomPlannerSha256':'b'*64,'minDbThreshold':-10 if native else None,
            'energyEarlyReturnEnabled':False if native else None,'attenuationLimitDb':int(variant[3:]) if native else None,
            'librarySha256':'c'*64 if native else None,'modelSha256':'d'*64 if native else None,
            'gateTrace':[{'case':case,'branch':branch,'frames':[[.1,-15.,0]]*3600} for case in runner.CASES
                for branch in ('clean-filter','filtered')] if native else [],
            'nativeProof':{'hops':57600 if native else 0,'renders':[{'case':case,'branch':branch,
                'inputSha256':f'{case:064d}','preOpusSha256':f'{case:064d}','outputSha256':f'{case:064d}'}
                for case in runner.CASES for branch in ('clean-opus','noisy-off','clean-filter','filtered')]},
            'cases':[{'case':case,'source':{},'cleanOpus':{},'classification':'passed','filterFailures':[],
                'filtered':{'train':{'threePartMatches':9}}} for case in runner.CASES]}
        runs[variant]={'exitCode':0,'terminationReason':None}
    return results,runs


class Evidence(unittest.TestCase):
    def test_invalid_pre_delay_never_produces_zero_lag_speech_claim(self):
        result=pilot.pre_opus_measurement({'valid':False,'samples':0},
            lambda:self.fail('Invalid calibration must not analyse a zero-lag frame'))
        self.assertFalse(result['measurementValid']);self.assertTrue(result['notAssessed'])
        self.assertNotIn('fixedGains',result)
        self.assertEqual(pilot.pre_opus_measurement({'valid':True},lambda:{'value':1}),
            {'value':1,'measurementValid':True})

    def test_all_good_diagnostic_never_accepts_pilot(self):
        result=runner.compare_results(*reports())
        self.assertTrue(result['diagnosticValid']);self.assertFalse(result['accepted']);self.assertFalse(result['passed'])
        self.assertFalse(result['full56AcceptanceExecuted'])

    def test_input_control_variant_and_exit_mismatches_reject(self):
        for change in ('input','control','off','mode','energy','model','library','exit','missing','trace','headroom'):
            results,runs=reports();r=results['dfn20']
            if change=='input':r['nativeProof']['renders'][2]['inputSha256']='e'*64
            if change=='control':r['cases'][0]['cleanOpus']={'different':True}
            if change=='off':r['nativeProof']['renders'][0]['outputSha256']='e'*64
            if change=='mode':r['attenuationLimitDb']=100
            if change=='energy':r['energyEarlyReturnEnabled']=True
            if change=='model':r['modelSha256']='e'*64
            if change=='library':r['librarySha256']='e'*64
            if change=='exit':runs['dfn20']['exitCode']=1
            if change=='missing':r['cases'].pop()
            if change=='trace':r['gateTrace'].pop()
            if change=='headroom':r['headroom']={'scale':.7}
            with self.subTest(change=change):self.assertFalse(runner.compare_results(results,runs)['diagnosticValid'])

    def test_new_failure_retained_even_if_both_cases_fail(self):
        results,runs=reports()
        a=results['dfn100']['cases'][0];b=results['dfn20']['cases'][0]
        a.update(classification='filter-failed',filterFailures=['old'])
        b.update(classification='filter-failed',filterFailures=['old','new'])
        result=runner.compare_results(results,runs)
        self.assertEqual(result['comparisonsAgainstDfn100']['dfn20'][0]['newFailures'],['new'])

    def test_native_close_on_error_in_actual_render_body(self):
        tree=ast.parse((HERE/'air-noise-attenuation.py').read_text(encoding='utf-8'))
        run=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='run')
        render=next(n for n in run.body if isinstance(n,ast.FunctionDef) and n.name=='render')
        for failure in ('configure','process','encode'):
            calls=[]
            class Mic:
                def configure(self,_):
                    if failure=='configure':raise ValueError('injected')
                def process(self,pcm):
                    if failure=='process':raise ValueError('injected')
                    return pcm
                def reset(self):calls.append('filter-close')
            class Codec:
                def __init__(self,**_):pass
                def encode(self,pcm):
                    if failure=='encode':raise ValueError('injected')
                    return pcm
                def decode(self,pcm):return pcm
                def close(self):calls.append('codec-close')
            env=dict(pilot.run.__globals__,native={'Opus':Codec,'MicrophoneFilter':Mic},observer=None,proof={'renders':[]})
            exec(compile(ast.Module(body=[render],type_ignores=[]),'actual-render','exec'),env)
            with self.assertRaises(ValueError):env['render'](np.zeros(960,'<i2'),0,'filtered',True)
            self.assertEqual(calls,['filter-close','codec-close'])

    def test_full_numeric_report_and_pcm_bound(self):
        results,_=reports()
        for r in results.values():
            raw=json.dumps(r,separators=(',',':'),allow_nan=False).encode()
            self.assertLess(len(raw),16<<20)
        self.assertLess(108*(12*48000*2+44)+48*(1<<20),runner.ARTIFACT_LIMIT)

    def test_quota_failure_exports_small_failure_not_stale_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);report={'diagnosticValid':True,'passed':True,'accepted':False}
            runner.dump(root/'run.json',report)
            for i in range(160):(root/f'{i}.log').write_bytes(b'x')
            self.assertFalse(runner.stage_artifacts(root,report))
            saved=json.loads((root/'artifact/run.json').read_text())
            self.assertFalse(saved['diagnosticValid']);self.assertFalse(saved['passed'])
            self.assertEqual(len(list((root/'artifact').iterdir())),1)


if __name__=='__main__':
    unittest.main()
