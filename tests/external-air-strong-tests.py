"""Pure integration guards; no child/model/browser/network is launched."""
from pathlib import Path
import json
import runpy
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

HERE=Path(__file__).absolute().parent
PROBE=runpy.run_path(str(HERE/'external-air-strong-probe.py'))
LIVE=runpy.run_path(str(HERE/'external-air-strong-live.py'))
STAGE=runpy.run_path(str(HERE/'external-air-strong-stage.py'))


def status(mode='strong',backend='dpdf-ceiling'):
    return dict(requestedMode=mode,backend=backend,workerReady=True,workerFailed=False,
        ownedProcessPending=True,activationPending=False,extraTimelineDelaySamples=1920,
        strictPauseFrames=0,safePauseStarts=1)


class StrongGuards(unittest.TestCase):
    def test_strong_fallback_and_unknown_cannot_claim_model(self):
        fn=PROBE['evidence_passes'];good=status()
        self.assertTrue(fn('strong',[good]))
        for update in (dict(backend='rnnoise-fallback'),dict(workerFailed=True),dict(workerReady=False),
                       dict(activationPending=True),dict(requestedMode='balanced'),dict(workerReady=1)):
            self.assertFalse(fn('strong',[good,{**good,**update},good]))
        self.assertFalse(fn('strong',[]))
        self.assertFalse(fn('strong',[good]*129))

    def test_non_strong_backend_is_actual_not_just_requested_label(self):
        for mode,allowed in [('off','off'),('balanced','rnnoise'),('music','music')]:
            self.assertTrue(PROBE['evidence_passes'](mode,[status(mode,allowed)]))
            self.assertFalse(PROBE['evidence_passes'](mode,[status(mode)]))

    def test_output_is_numeric_and_finite_whitelist(self):
        raw=dict(status(),secret='never',room='never',host='never')
        clean=PROBE['processing_snapshot'](dict(phase='connected',noiseProcessing=raw))
        self.assertFalse({'secret','room','host'}&clean.keys())
        for value in (True,-1,float('nan'),float('inf')):
            with self.assertRaises((ValueError,TypeError)):
                PROBE['processing_snapshot'](dict(phase='connected',noiseProcessing={**raw,'safePauseStarts':value}))

    def test_install_branch_does_not_read_uncreated_public_stage(self):
        called=[]
        with patch.object(sys,'argv',['test','install']),patch.dict('os.environ',{'QA_TRANSFER':'{"x":1}'}):
            LIVE['main']({'install':lambda value:called.append(value)})
        self.assertEqual(called,[{'x':1}])

    def test_runner_browser_path_comes_from_actual_inspect_and_is_restored(self):
        from contextlib import contextmanager
        def call():pass
        scope=call.__globals__;old=scope.get('BROWSER');scope['BROWSER']='/opt/altnet-browser/altnet-browser'
        @contextmanager
        def original(guest):
            self.assertEqual(scope['BROWSER'],'/usr/lib/owned/altnet-browser')
            yield
        fn=STAGE['guest_driver_tree'];g=fn.__wrapped__.__globals__
        try:
            with patch.dict(g,workdir=lambda:Path('/unused'),worker=lambda action,folder:dict(stageBrowser='/usr/lib/owned/altnet-browser')):
                with self.assertRaisesRegex(RuntimeError,'sentinel'):
                    with fn({'call':call},original):raise RuntimeError('sentinel')
            self.assertEqual(scope['BROWSER'],'/opt/altnet-browser/altnet-browser')
        finally:
            if old is None:scope.pop('BROWSER',None)
            else:scope['BROWSER']=old

    def test_native_pending_fails_before_network_or_base_install(self):
        fn=STAGE['install'];called=[]
        with patch.dict(fn.__globals__,binding=lambda:(_ for _ in ()).throw(ValueError('pending'))):
            with self.assertRaises(ValueError):fn({},dict(install_base=lambda _:called.append(True)))
        self.assertEqual(called,[])

    def test_host_installed_and_runner_archive_baselines_are_distinct(self):
        proof=dict(archiveBytes=1,expandedBytes=2,fileCount=3)
        data=dict(addon=proof,nativeAddonVerified=True,addonNativeReceiptSha256='a'*64,
            baseMembers=[],baseArchiveSha256='b'*64)
        self.assertEqual(STAGE['configuration'](data,'/owned/a','c'*16,'/opt')['baselineMode'],'installed')
        self.assertEqual(STAGE['configuration'](data,'/owned/a','c'*16,'/usr/lib')['baselineMode'],'archive')


if __name__=='__main__':unittest.main(verbosity=2)
