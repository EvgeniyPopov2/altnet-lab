"""Synthetic full-vault vectors in privileged Gecko, no product bridge."""
from pathlib import Path
import json
import runpy
import sys
import tempfile

base=Path(__file__).resolve().parent
workspace=runpy.run_path(str(base/'ubuntu-workspace.py'))
source=(base/'gecko-fixture.js').read_text(encoding='utf-8')
legacy_source=(base/'legacy-gecko-fixture.js').read_text(encoding='utf-8')
script=r'''
const first=arguments[0], second=arguments[1];
return (async()=>{
const w=Services.wm.getMostRecentWindow('navigator:browser');
const sandbox=Cu.Sandbox(Services.scriptSecurityManager.getSystemPrincipal(),
  {wantGlobalProperties:['crypto','TextEncoder','TextDecoder']});
sandbox.atob=w.atob.bind(w); sandbox.btoa=w.btoa.bind(w);
const current=await Cu.evalInSandbox(first+'\nAltNativeQAFixture.runVectors();',sandbox,
  '1.8','resource://gre/modules/altnet-vault-qa.js',1);
const legacy=await Cu.evalInSandbox(second+'\nAltLegacyQAFixture.runLegacyVectors();',sandbox,
  '1.8','resource://gre/modules/altnet-legacy-vault-qa.js',1);
return {...current,...legacy};
})();
'''
with tempfile.TemporaryDirectory(prefix='vault-profile-',dir=sys.argv[1]) as tmp:
    with workspace['session'](Path(tmp),headless=False,require_tor_status=False) as browser:
        result=browser.script(script,source,legacy_source)
        if not result or not all(result.get(k) is True for k in ('valid','wrongRejected',
                    'gcmAloneAcceptsMalformed','fullRejectsMalformed','gcmAloneAcceptsWrongKey','fullRejectsWrongKey',
                    'legacyPrimary','legacySecondary','legacyRecovery')):
            raise RuntimeError('Full vault vectors failed')
        print(json.dumps({'privilegedGecko':True,'syntheticVaultOnly':True,**result,
            'nativeIpcTested':False,'windowsTested':False,'productEnabled':False},sort_keys=True),flush=True)
