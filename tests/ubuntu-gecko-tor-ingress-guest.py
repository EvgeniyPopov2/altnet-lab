"""Disposable Gecko/Tor/CAS QA; synthetic certs/accounts, no user data."""
import base64
from pathlib import Path
import json,runpy,ssl,sys,tempfile

base=Path(__file__).resolve().parent
workspace=runpy.run_path(str(base/'ubuntu-workspace.py'))
adapter=(base/'TorChildGeckoAdapter.experimental.mjs').read_text(encoding='utf-8')
fixture=(base/'gecko-tor-ingress-fixture.js').read_text(encoding='utf-8')
child=str((base/'private-tor-mtls-ingress-child.experimental.py').resolve())
mode=sys.argv[3]
if mode not in ('normal','mismatch','lock-during-commit','changed-after-commit'):raise ValueError('unknown test mode')
certfile=base/('fixture-other-cert.pem' if mode=='mismatch' else 'fixture-cert.pem')
der=ssl.PEM_cert_to_DER_cert(certfile.read_text(encoding='ascii'))
certificate=base64.urlsafe_b64encode(der).rstrip(b'=').decode('ascii')
script=r'''
const adapterSource=arguments[0],fixtureSource=arguments[1],childPath=arguments[2],certificate=arguments[3],mode=arguments[4];
return (async()=>{
  const w=Services.wm.getMostRecentWindow('navigator:browser');
  const {Subprocess}=ChromeUtils.importESModule('resource://gre/modules/Subprocess.sys.mjs');
  const timers=ChromeUtils.importESModule('resource://gre/modules/Timer.sys.mjs');
  const sandbox=Cu.Sandbox(Services.scriptSecurityManager.getSystemPrincipal(),{wantGlobalProperties:['crypto','TextEncoder','TextDecoder']});
  sandbox.Services=Services;sandbox.Subprocess=Subprocess;sandbox.setTimeout=timers.setTimeout;sandbox.clearTimeout=timers.clearTimeout;
  sandbox.AbortController=w.AbortController;sandbox.AbortSignal=w.AbortSignal;sandbox.atob=w.atob.bind(w);sandbox.btoa=w.btoa.bind(w);
  sandbox.console=Object.freeze({log(){},info(){},warn(){},error(){},debug(){}});
  const source=adapterSource.replace("import {Subprocess} from 'resource://gre/modules/Subprocess.sys.mjs';",'')
    .replace("import {setTimeout,clearTimeout} from 'resource://gre/modules/Timer.sys.mjs';",'')
    .replace('export const testGeckoTimers','const testGeckoTimers').replace('export async function spawnTestGeckoChild','async function spawnTestGeckoChild');
  const adapter=Cu.evalInSandbox(source+'\n({spawnTestGeckoChild,testGeckoTimers});',sandbox,'1.8','resource://gre/modules/altnet-test-child.js',1);
  const fixture=Cu.evalInSandbox(fixtureSource+'\nAltTorIngressFixture;',sandbox,'1.8','resource://gre/modules/altnet-tor-ingress-qa.js',1);
  const store=Services.storage.openSpecialDatabase('memory'),timeStore=Services.storage.openSpecialDatabase('memory');
  const child=await adapter.spawnTestGeckoChild({script:childPath,mode:'prepared-peer',verify:async path=>path===childPath});
  try{return await fixture.run(store,timeStore,child,adapter.testGeckoTimers,certificate,mode);}
  finally{
    try{child.kill();await child.wait(10000);}catch{}
    try{store.close();}catch{}try{timeStore.close();}catch{}
  }
})();
'''
with tempfile.TemporaryDirectory(prefix='gecko-tor-ingress-profile-',dir=sys.argv[1]) as tmp:
    with workspace['session'](Path(tmp),executable=sys.argv[2],headless=True,require_tor_status=False) as browser:
        browser.client.sock.settimeout(370);browser.client.call('WebDriver:SetTimeouts',{'script':360000})
        result=browser.script(script,adapter,fixture,child,certificate,mode)
        required={'normal':('realGecko','realPython','realTor','authenticatedTLS','signedIntro','encryptedNativeStorage','signedReputation','atomicCAS','ackSameLease','ownedTorClosed'),
                  'mismatch':('realGecko','realPython','realTor','mismatchRejected','noWrite','ownedTorClosed'),
                  'lock-during-commit':('realGecko','realPython','realTor','lockCancelledCommit','noAck','noWrite','ownedTorClosed'),
                  'changed-after-commit':('realGecko','realPython','realTor','staleReceiptRejected','noAck','ownedTorClosed')}[mode]
        assert result and all(result.get(k) is True for k in required)
        print(json.dumps(result,sort_keys=True),flush=True)
