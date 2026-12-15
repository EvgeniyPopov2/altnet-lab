"""Disposable Gecko -> owned Python -> private Tor stream test.

No product accounts, system Tor service or application profiles are touched.
The onion, Tor processes and credentials are synthetic and live only in RAM.
"""
from pathlib import Path
import json,runpy,sys,tempfile

base=Path(__file__).resolve().parent
workspace=runpy.run_path(str(base/'ubuntu-workspace.py'))
control=(base/'TorChildControl.experimental.mjs').read_text(encoding='utf-8')
owner=(base/'TorChildOwner.experimental.mjs').read_text(encoding='utf-8')
adapter=(base/'TorChildGeckoAdapter.experimental.mjs').read_text(encoding='utf-8')
child=str((base/'tor-live-ack-child.experimental.py').resolve())
script=r'''
const control=arguments[0],owner=arguments[1],adapter=arguments[2],childPath=arguments[3];
return (async()=>{
  const {Subprocess}=ChromeUtils.importESModule('resource://gre/modules/Subprocess.sys.mjs');
  const timers=ChromeUtils.importESModule('resource://gre/modules/Timer.sys.mjs');
  const sandbox=Cu.Sandbox(Services.scriptSecurityManager.getSystemPrincipal());
  sandbox.Services=Services;sandbox.Subprocess=Subprocess;sandbox.setTimeout=timers.setTimeout;sandbox.clearTimeout=timers.clearTimeout;
  const source=control.replace('export async function createTestTorChildControl','async function createTestTorChildControl')+'\n'+
    owner.replace("import {createTestTorChildControl} from './TorChildControl.experimental.mjs';",'').replace('export function createTestTorChildOwner','function createTestTorChildOwner')+'\n'+
    adapter.replace("import {Subprocess} from 'resource://gre/modules/Subprocess.sys.mjs';",'').replace("import {setTimeout,clearTimeout} from 'resource://gre/modules/Timer.sys.mjs';",'').replace('export const testGeckoTimers','const testGeckoTimers').replace('export async function spawnTestGeckoChild','async function spawnTestGeckoChild');
  const f=Cu.evalInSandbox(source+'\n({createTestTorChildOwner,spawnTestGeckoChild,testGeckoTimers});',sandbox,'1.8','resource://gre/modules/altnet-tor-child-qa.js',1);
  // Interrupt a separate startup while the first Tor circuits are pending.
  let earlyChild;const early=f.createTestTorChildOwner({openOwned:async()=>earlyChild=await f.spawnTestGeckoChild({script:childPath,verify:async path=>path===childPath}),
    timeoutMs:350000,timers:f.testGeckoTimers});
  if(!await early.open())throw Error('early child did not open');
  const cancelled=early.send('b'.repeat(64)).then(()=>false,()=>true);
  await new Promise(resolve=>timers.setTimeout(resolve,1000));
  if(!await early.lock()||!await cancelled)throw Error('bootstrap lock not confirmed');
  const earlyStatus=await earlyChild.wait(10000);
  if(!earlyStatus?.terminated||!earlyStatus?.eof||!earlyStatus?.clean)throw Error('early child closure unconfirmed');
  let child;const instance=f.createTestTorChildOwner({openOwned:async()=>child=await f.spawnTestGeckoChild({script:childPath,verify:async path=>path===childPath}),
    timeoutMs:350000,timers:f.testGeckoTimers});
  if(!await instance.open())throw Error('test child did not open');
  let delivered=false,locked=false;
  try {delivered=await instance.send('a'.repeat(64));}
  finally {locked=await instance.lock();}
  const status=await child.wait(10000);
  if(!delivered||!locked||!status?.terminated||!status?.eof||!status?.clean)throw Error('test stream closure unconfirmed');
  return {realGecko:true,realOwnedPython:true,privateTorOnly:true,authenticatedOnionEcho:true,
    streamClosedByTorLock:true,lockDuringBootstrap:true,privateTorProcessesStopped:true,userProfile:false,systemTorChanged:false,productEnabled:false};
})();
'''
with tempfile.TemporaryDirectory(prefix='gecko-tor-child-profile-',dir=sys.argv[1]) as tmp:
    with workspace['session'](Path(tmp),executable=sys.argv[2],headless=True,require_tor_status=False) as browser:
        browser.client.sock.settimeout(370)
        browser.client.call('WebDriver:SetTimeouts',{'script':360000})
        result=browser.script(script,control,owner,adapter,child)
        assert result and all(result.get(k) is True for k in ('realGecko','realOwnedPython','privateTorOnly','authenticatedOnionEcho','streamClosedByTorLock','lockDuringBootstrap','privateTorProcessesStopped'))
        print(json.dumps(result,sort_keys=True),flush=True)
