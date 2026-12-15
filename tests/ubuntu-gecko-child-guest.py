"""Synthetic Gecko Subprocess/stdio test in disposable profile; no Tor."""
from pathlib import Path
import json,runpy,sys,tempfile

base=Path(__file__).resolve().parent
workspace=runpy.run_path(str(base/'ubuntu-workspace.py'))
control=(base/'TorChildControl.experimental.mjs').read_text(encoding='utf-8')
owner=(base/'TorChildOwner.experimental.mjs').read_text(encoding='utf-8')
adapter=(base/'TorChildGeckoAdapter.experimental.mjs').read_text(encoding='utf-8')
child=str((base/'tor-ack-child.experimental.py').resolve())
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
  const f=Cu.evalInSandbox(source+'\n({createTestTorChildOwner,spawnTestGeckoChild,testGeckoTimers});',sandbox,'1.8','resource://gre/modules/altnet-child-qa.js',1);
  const make=(mode='normal')=>f.spawnTestGeckoChild({script:childPath,mode,verify:async path=>path===childPath});
  const assert=(test,label)=>{if(!test)throw Error(label);};
  const deferred=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
  let child,instance=f.createTestTorChildOwner({openOwned:async()=>child=await make(),timeoutMs:4000,timers:f.testGeckoTimers});
  assert(await instance.open(),'normal open');assert(await instance.send('a'.repeat(64)),'normal send');
  assert(await instance.lock(),'normal lock');const clean=await child.wait(4000);assert(clean?.terminated&&clean?.eof&&clean?.clean,'stdout eof and clean exit');
  let launched=false;
  instance=f.createTestTorChildOwner({openOwned:async()=>{launched=true;return make();},timeoutMs:4000,timers:f.testGeckoTimers});
  const cancelled=instance.open().then(()=>false,()=>true),early=instance.lock();
  assert(await early&&await cancelled&&!launched,'lock before spawn');
  const ready=deferred(),release=deferred();
  instance=f.createTestTorChildOwner({openOwned:async()=>{child=await make();ready.resolve();await release.promise;return child;},timeoutMs:4000,timers:f.testGeckoTimers});
  const opening=instance.open().then(()=>false,()=>true);await ready.promise;
  let done=false;const locking=instance.lock().then(()=>{done=true;return true;});await Promise.resolve();
  assert(!done,'lock waits late child');release.resolve();assert(await locking&&await opening,'late child closed');
  await child.wait(4000); // nonzero exit is expected after a forced stop
  for(const mode of ['bad-exit','bad-stderr','extra-output','hang-lock']){
    instance=f.createTestTorChildOwner({openOwned:async()=>child=await make(mode),timeoutMs:mode==='hang-lock'?400:4000,timers:f.testGeckoTimers});
    assert(await instance.open(),'negative mode open');let rejected=false;
    try{await instance.lock();}catch{rejected=true;}
    assert(rejected,'negative mode must fail closed: '+mode);
    await child.wait(4000); // actual exit and EOF even for killed test child
  }
  return {realGecko:true,realSubprocess:true,stdinStdout:true,cleanExitAndEof:true,lockBeforeSpawn:true,lateChildClosed:true,
    badExitRejected:true,stderrRejected:true,extraOutputRejected:true,timeoutRejected:true,
    testSocketpair:true,realTor:false,userProfile:false,productEnabled:false};
})();
'''
with tempfile.TemporaryDirectory(prefix='gecko-child-profile-',dir=sys.argv[1]) as tmp:
    with workspace['session'](Path(tmp),executable=sys.argv[2],headless=True,require_tor_status=False) as browser:
        result=browser.script(script,control,owner,adapter,child)
        assert result and all(result.get(k) is True for k in ('realGecko','realSubprocess','stdinStdout','cleanExitAndEof','lockBeforeSpawn','lateChildClosed','badExitRejected','stderrRejected','extraOutputRejected','timeoutRejected'))
        print(json.dumps(result,sort_keys=True),flush=True)
