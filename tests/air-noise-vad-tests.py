"""Pure observer scope, exact PCM parity and fixed-window attribution regressions."""
from pathlib import Path
import copy
import ctypes as C
import hashlib
import json
import runpy
from types import SimpleNamespace
import unittest

HERE=Path(__file__).resolve().parent
vad=SimpleNamespace(**runpy.run_path(str(HERE/'air-noise-vad.py')))
runner=SimpleNamespace(**runpy.run_path(str(HERE/'air-noise-vad-runner.py')))


class Observer(unittest.TestCase):
    def test_exact_c_arithmetic_unchanged_after_removing_readback(self):
        ref=json.loads((HERE/'fixtures/air-noise-vad-reference.json').read_text())
        source=(HERE/'fixtures/air-noise-vad.c').read_text(encoding='utf-8')
        self.assertEqual(hashlib.sha256(source.encode()).hexdigest(),ref['observerSourceSha256'])
        source=source.replace('#include "air-noise-vad-rnnoise.h"','#include "rnnoise.h"')
        source=source.replace('    double qa[10];\n','')
        first=source.index('    /* QA-only readback.');last=source.index('    memcpy(n->dry[n->index]',first)
        source=source[:first]+source[last:]
        first=source.index('/* Exactly ten numeric values');last=source.index('EXPORT void air_noise_destroy',first)
        source=source[:first]+source[last:]
        self.assertEqual(hashlib.sha256(source.encode()).hexdigest(),ref['wrapperOriginalSha256'])
        self.assertEqual(vad.sha(HERE/'fixtures/air-noise-vad-rnnoise.h'),ref['headerSha256'])

    def test_parity_returns_original_and_rejects_one_sample_change(self):
        instances=[]
        class Filter:
            def __init__(self):self.library=None;self.closed=False;instances.append(self)
            def configure(self, mode):pass
            def process(self, pcm):return pcm if self.library is None or self.library=='same' else b'changed'
            def reset(self):self.closed=True
        proof={'parityRecords20ms':0}
        good=vad.ParityFilter(Filter,'same',proof);good.configure('strong')
        self.assertEqual(good.process(b'actual pcm'),b'actual pcm')
        self.assertEqual(proof['parityRecords20ms'],1)
        good.reset();self.assertTrue(all(i.closed for i in instances))
        bad=vad.ParityFilter(Filter,'changed',proof);bad.configure('balanced')
        with self.assertRaises(ValueError):bad.process(b'actual pcm')
        self.assertEqual(proof['parityRecords20ms'],1)

    def test_actual_hop_call_is_forwarded_and_finite_readback_bounded(self):
        calls=[]
        def process(*args):calls.append(args)
        def read(_, values):
            for i,value in enumerate((.9,12,1,1,30,20,25,.8,20,.7)):values[i]=value
        native=SimpleNamespace(air_noise_create=None,air_noise_destroy=None,air_noise_process=process,air_noise_last=read)
        rows=[];observer=vad.ObservedLibrary(native,rows);observer.begin(22,'filtered','strong')
        observer.air_noise_process(1,2,3,False)
        self.assertEqual(calls,[(1,2,3,False)]);self.assertEqual(rows[0]['frames'][0][1],12)
        observer.current['frames']=[None]*3600
        with self.assertRaises(ValueError):observer.air_noise_process(1,2,3,False)
        self.assertEqual(len(calls),1)

    def test_invalid_vad_and_nonfinite_never_recorded(self):
        for invalid in (float('nan'),1.1,-.1):
            def read(_,values):values[0]=invalid
            native=SimpleNamespace(air_noise_create=None,air_noise_destroy=None,air_noise_process=lambda *_:None,air_noise_last=read)
            rows=[];observer=vad.ObservedLibrary(native,rows);observer.begin(0,'filtered','balanced')
            with self.assertRaises(ValueError):observer.air_noise_process(1,2,3,True)
            self.assertEqual(rows[0]['frames'],[])


class Windows(unittest.TestCase):
    def series(self):return {'frames':[[0.,0.,1.,1.,1.,1.,1.,1.,1.,1.] for _ in range(100)]}

    def test_fixed_source_plus_exact_two_hop_ring_not_optimized_lag(self):
        trace=self.series();trace['frames'][12][0]=.8
        result=vad.map_windows(trace,[{'sourceStartSample':1600,'samples':160}])[0]
        self.assertEqual((result['nativeDryRingHopStart'],result['nativeDryRingHopEndExclusive']),(12,13))
        self.assertEqual(result['vadMinMeanMax'],[.8,.8,.8])

    def test_existing_confidence_hold_window_does_not_invent_voicing(self):
        trace=self.series();trace['frames'][0][0]=.78
        rows=vad.map_windows(trace,[{'sourceStartSample':i*160,'samples':160} for i in (27,29,47,49)])
        self.assertEqual([r['sinceExistingConfidenceWithin300msHops'] for r in rows],[1,0,0,0])
        self.assertEqual([r['sinceExistingConfidenceWithin500msHops'] for r in rows],[1,1,1,0])
        self.assertTrue(all(r['nativeHoldHopsActive']==0 for r in rows))
        self.assertEqual(vad.map_windows(self.series(),[{'sourceStartSample':0,'samples':160}])[0]['sinceExistingConfidenceWithin500msHops'],0)

    def test_source_boundary_outside_trace_rejected(self):
        with self.assertRaises(ValueError):vad.map_windows(self.series(),[{'sourceStartSample':99*160,'samples':160}])


class Scope(unittest.TestCase):
    def report(self):
        return {'status':'measured','diagnosticValid':True,'accepted':False,'mixingPolicyChanged':False,
            'full56AcceptanceExecuted':False,'cases':[{'case':i,'baselineParity':True} for i in vad.CASES],
            'nativeProof':{'parityRecords20ms':28800},'vadTrace':[{'frames':[None]*3600} for _ in range(16)]}

    def test_complete_native_observation_never_quality_acceptance(self):
        report=self.report();child={'exitCode':0,'terminationReason':None}
        self.assertTrue(runner.complete(report,child));self.assertFalse(report['accepted'])
        for key,value in (('accepted',True),('mixingPolicyChanged',True),('diagnosticValid',False)):
            changed=copy.deepcopy(report);changed[key]=value
            self.assertFalse(runner.complete(changed,child))
        self.assertFalse(runner.complete(report,{**child,'exitCode':1}))

    def test_missing_parity_or_hop_fails_closed(self):
        for mutation in ('parity','case','hop','count'):
            report=self.report()
            if mutation=='parity':report['cases'][0]['baselineParity']=False
            if mutation=='case':report['cases'].pop()
            if mutation=='hop':report['vadTrace'][0]['frames'].pop()
            if mutation=='count':report['nativeProof']['parityRecords20ms']-=1
            self.assertFalse(runner.complete(report,{'exitCode':0,'terminationReason':None}))

    def test_public_frozen_inputs_and_both_modes(self):
        ref=json.loads((HERE/'fixtures/air-noise-vad-reference.json').read_text())
        self.assertEqual(tuple(r['case'] for r in ref['cases']),vad.CASES)
        self.assertEqual([r['mode'] for r in ref['cases']],['balanced','strong']*4)
        self.assertFalse(ref['newMixingPolicy'])
        self.assertEqual(vad.sha(HERE/'air-noise-gate-runner.py'),runner.BASE_SHA)
        self.assertEqual(vad.sha(HERE/'air-noise-dfn.py'),vad.DRIVER_SHA)

    def test_full_numeric_report_fits_unchanged_16mib_receipt_limit(self):
        # 57,600 real ten-value observations, plus a conservative metadata envelope.
        values=[.527345123456789,12.,.9876543210987654,.2345678901234567,
            32767.98765432109,18123.12345678901,29123.98765432109,
            -.9876543210987654,17123.12345678901,-1234.123456789012]
        self.assertEqual(len(values),len(vad.STATS))
        report={'vadTrace':[{'case':i,'branch':'filtered','frames':[values]*3600}
            for i in range(16)],'remainingMetadataEnvelope':'x'*(1<<20)}
        compact=json.dumps(report,separators=(',', ':'),allow_nan=False).encode('utf-8')
        self.assertLess(len(compact)+1,16<<20)
        # Exercise the actual final-write contract, rather than a hypothetical encoder.
        import ast
        tree=ast.parse((HERE/'air-noise-vad.py').read_text(encoding='utf-8'))
        writes=[n for n in ast.walk(tree) if isinstance(n,ast.Call) and
            isinstance(n.func,ast.Attribute) and n.func.attr=='dump']
        self.assertEqual(len(writes),1)
        keywords={k.arg:ast.literal_eval(k.value) for k in writes[0].keywords}
        self.assertEqual(keywords,{'separators':(',', ':'),'allow_nan':False})


if __name__=='__main__':unittest.main()
