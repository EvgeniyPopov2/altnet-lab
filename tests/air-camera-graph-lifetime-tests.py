"""Pure guards; no PyAV import, native graph, service or network."""
import ast
import copy
import hashlib
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
Q=runpy.run_path(str(HERE/'air-camera-graph-lifetime.py'))


def valid():
    return {'sizes':[[256,144],[128,72]]*6,'snapshots':[{'graphs':1,'threads':1} for _ in range(12)],
        'initialThreads':1,'finalThreads':1}


class Guards(unittest.TestCase):
    def test_exact_immediate_verdict_and_all_existing_negative_guards(self):
        self.assertTrue(Q['original_verdict'](valid())['passed'])
        for mutate in (lambda r:r.update(finalThreads=2),lambda r:r['sizes'].__setitem__(0,[128,72]),
            lambda r:r['snapshots'][0].update(graphs=2),lambda r:r['snapshots'].pop(),
            lambda r:r['snapshots'][2].update(threads=3)):
            row=valid();mutate(row);self.assertFalse(Q['original_verdict'](row)['passed'])

    def test_later_disappearance_never_rescues_immediate_failure(self):
        row=valid();row.update(finalThreads=2,supplementary={'withinHalfSecond':True,'postCountSamples':[{'tasks':[{'tid':1}]}]})
        self.assertFalse(Q['original_verdict'](row)['passed'])

    def test_actual_probe_ast_only_two_observations(self):
        raw=(HERE/'air-native-capture.py').read_bytes();self.assertEqual(hashlib.sha256(raw).hexdigest(),Q['TEST_SHA'])
        tree=Q['instrument'](raw.decode());fn=tree.body[0]
        hooks=[n for n in fn.body if isinstance(n,ast.Expr) and isinstance(n.value,ast.Call)
            and isinstance(n.value.func,ast.Name) and n.value.func.id=='_qa_observe']
        self.assertEqual([n.value.args[0].value for n in hooks],['initial_threads','final_threads'])
        old=next(n for n in ast.parse(raw).body if isinstance(n,ast.FunctionDef) and n.name=='graph_lifetime_capture')
        fn.body=[n for n in fn.body if n not in hooks]
        self.assertEqual(ast.dump(fn),ast.dump(old))
        with self.assertRaises(ValueError):Q['instrument'](raw.decode().replace('range(12)','range(13)',1))

    def test_observation_keeps_original_counts_and_does_not_run_cleanup(self):
        ns=Q['Observation'].__call__.__globals__;ticks=[0];calls=[]
        def clock():return ticks[0]
        def sleep(s):ticks[0]+=round(s*1e9)
        def tasks():
            calls.append(ticks[0]);return [{'tid':1,'startTicks':10}]+([{'tid':2,'startTicks':20}] if len(calls)==2 else [])
        with patch.dict(ns,{'tasks':tasks}),patch.object(ns['time'],'monotonic_ns',clock),patch.object(ns['time'],'sleep',sleep):
            o=Q['Observation']();o('initial_threads');o('final_threads');r=o.report()
        self.assertTrue(r['withinHalfSecond']);self.assertEqual(r['durationNs'],450_000_000)
        self.assertEqual(len(r['postCountSamples']),23)
        self.assertEqual(len(r['postCountSamples'][0]['extraTasks']),1)
        self.assertEqual(r['postCountSamples'][-1]['extraTasks'],[])

    def test_task_tid_reuse_not_mistaken_for_original(self):
        o=Q['Observation']();o.initial=[{'tid':1,'startTicks':10}];o.samples=[{'afterImmediateCountNs':0,'tasks':[{'tid':1,'startTicks':11}]}]
        self.assertEqual(len(o.report()['postCountSamples'][0]['extraTasks']),1)

    def test_pair_order_balanced_and_sources_fixed(self):
        self.assertEqual(Q['PAIRS'],12)
        self.assertEqual([Q['order'](i)[0][0] for i in range(4)],['baseline','subject']*2)
        self.assertEqual({c for i in range(12) for _,c in Q['order'](i)},{Q['BASE'],Q['SUBJECT']})

    def test_artifacts_exclude_snapshot_trees(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'baseline').mkdir();(root/'baseline'/'private').write_bytes(b'x')
            (root/'trial.json').write_text('{}');report={'diagnosticCompleted':True,'productAccepted':False}
            Q['stage'](root,report)
            self.assertEqual({p.name for p in (root/'artifact').iterdir()},{'trial.json','summary.json'})

    def test_overbudget_cannot_retain_false_diagnostic_pass(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            # The summary is the161st file, even though prior files alone fit.
            for i in range(160):(root/f'{i}.json').write_text('{}')
            report={'diagnosticCompleted':True,'productAccepted':False};Q['stage'](root,report)
            saved=json.loads((root/'artifact'/'summary.json').read_bytes())
            self.assertFalse(saved['diagnosticCompleted']);self.assertFalse(saved['artifactWithinBudget'])
            self.assertEqual([p.name for p in (root/'artifact').iterdir()],['summary.json'])


if __name__=='__main__':unittest.main()
