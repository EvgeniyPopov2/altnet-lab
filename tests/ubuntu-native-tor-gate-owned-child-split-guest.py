"""Real Linux Gecko/frame/IPC test in a disposable overlay and profile.

The vault and native dialog are synthetic; stopNetwork owns a dedicated real
Tor child. No user account, existing service or profile is used.
"""
from pathlib import Path
import json,runpy,sys,tempfile

base=Path(__file__).resolve().parent
workspace=runpy.run_path(str(base/'ubuntu-workspace.py'))
fixture=(base/'gecko-fixture-gate.js').read_text(encoding='utf-8')
control=(base/'TorChildControl.experimental.mjs').read_text(encoding='utf-8')
owner=(base/'TorChildOwner.experimental.mjs').read_text(encoding='utf-8')
adapter=(base/'TorChildGeckoAdapter.experimental.mjs').read_text(encoding='utf-8')
child=str((base/'tor-live-ack-child.experimental.py').resolve())
password='synthetic overlay password 42!'
script=r'''
const fixtureSource=arguments[0],password=arguments[1];
return (async()=>{
  const w=Services.wm.getMostRecentWindow('navigator:browser'),panel=w.gBrowserInit.altNetWorkspace.client;
  const sandbox=Cu.Sandbox(Services.scriptSecurityManager.getSystemPrincipal(),{wantGlobalProperties:['crypto','TextEncoder','TextDecoder']});
  sandbox.atob=w.atob.bind(w);sandbox.btoa=w.btoa.bind(w);
  // The verifier bundle includes UI modules, but this privileged sandbox has
  // no DOM console. Never log synthetic passwords, vaults, or key material.
  sandbox.console=Object.freeze({log(){},info(){},warn(){},error(){},debug(){}});
  sandbox.AbortController=w.AbortController;sandbox.AbortSignal=w.AbortSignal;
  sandbox.setTimeout=w.setTimeout.bind(w);sandbox.clearTimeout=w.clearTimeout.bind(w);
  const fixture=Cu.evalInSandbox(fixtureSource+'\nAltGateFixture;',sandbox,'1.8','resource://gre/modules/altnet-vault-qa.js',1);
  const {record,message}=await fixture.makeFixture(password);w.__qaMessage=message;
  const mod=ChromeUtils.importESModule('moz-src:///browser/components/abouttor/WorkspaceRecords.sys.mjs');
  w.__qaMod=mod;w.__qaStop=null;
  w.__qaGate=mod.installQaTorGate(panel,{verify:fixture.identifyFullNativeAccount,
    verifyRecord:fixture.verifyNativeRecordIntegrity,
    verifyTransition:fixture.verifyOrdinaryAccountTransition,
    prepareMerge:fixture.prepareNativeMerge,
    stopNetwork:()=>w.__qaStop?w.__qaStop():Promise.resolve(),promptPassword:async()=>password});
  return record;
})();
'''
with tempfile.TemporaryDirectory(prefix='tor-gate-profile-',dir=sys.argv[1]) as tmp:
    with workspace['session'](Path(tmp),executable=sys.argv[2],headless=True,require_tor_status=False) as browser:
        browser.client.sock.settimeout(370);browser.client.call('WebDriver:SetTimeouts',{'script':360000})
        record=browser.script(script,fixture,password)
        if not isinstance(record,dict) or not isinstance(record.get('vault'),str) or len(record['vault'])<=100:
            print(json.dumps({'status':'failed','phase':'fixture','recordType':type(record).__name__,
              'hasVault':isinstance(record,dict) and isinstance(record.get('vault'),str),
              'vaultLength':len(record['vault']) if isinstance(record,dict) and isinstance(record.get('vault'),str) else None}),flush=True)
            raise RuntimeError('synthetic fixture did not return a usable vault')
        initial=browser.panel('''const c=Cu.cloneInto([{op:'put',key:'current',value:{expected:0,next:args[0]}}],content);
          return await win.altNetRecords.batch('altnet-account-v1',c);''',record)
        assert initial==[True]
        advanced=browser.panel('''return await win.altNetRecords.batch('altnet-account-v1',Cu.cloneInto([{op:'put',key:'current',value:{expected:1,next:{...args[0],revision:2}}}],content));''',record)
        assert advanced==[True];record['revision']=2
        invalid=browser.panel('''const parts=args[0].book.split('.');parts[3]=(parts[3][0]==='A'?'B':'A')+parts[3].slice(1);
          try{await win.altNetRecords.batch('altnet-account-v1',Cu.cloneInto([{op:'put',key:'current',value:{expected:2,next:{...args[0],revision:3,book:parts.join('.')}}}],content));return false;}catch{return true;}''',record)
        assert invalid
        assert browser.script(workspace['WINDOW']+'''const g=w.__qaGate,inner=b.browsingContext.currentWindowGlobal.innerWindowId;
          return (async()=>{if(!await g.runtime.unlock(b,inner))return false;
            await g.runtime.replaceFromNative(b,inner,new TextEncoder().encode('synthetic key'));
            return await g.runtime.unlock(b,inner)&&await g.runtime.verifyStoredSecret(b,inner);})();''') is True
        blocked=browser.panel('''try {await win.altNetRecords.batch('altnet-account-v1',Cu.cloneInto([{op:'put',key:'current',value:{expected:2,next:{...args[0],revision:3}}}],content));return false;}catch{return true;}''',record)
        assert blocked
        merged=browser.script(workspace['WINDOW']+'''const g=w.__qaGate,inner=b.browsingContext.currentWindowGlobal.innerWindowId;
          return g.mergeFromNative(b,inner,w.__qaMessage);''')
        assert merged['committed'] is True and len(merged['wireId'])==64
        record=browser.panel("return (await win.altNetRecords.batch('altnet-account-v1',Cu.cloneInto([{op:'read',key:'current'}],content)))[0];")
        assert record['revision']==3
        assert browser.panel('''try{win.localStorage.setItem('altnet.profile.v1','fast');return false;}catch{return true;}''')
        torinit=r'''
const controlSource=arguments[0],ownerSource=arguments[1],adapterSource=arguments[2],childPath=arguments[3];
return (async()=>{
 const w=Services.wm.getMostRecentWindow('navigator:browser');
  const {Subprocess}=ChromeUtils.importESModule('resource://gre/modules/Subprocess.sys.mjs');
  const timers=ChromeUtils.importESModule('resource://gre/modules/Timer.sys.mjs');
  const torSandbox=Cu.Sandbox(Services.scriptSecurityManager.getSystemPrincipal());
  torSandbox.Services=Services;torSandbox.Subprocess=Subprocess;torSandbox.setTimeout=timers.setTimeout;torSandbox.clearTimeout=timers.clearTimeout;
  const torCode=controlSource.replace('export async function createTestTorChildControl','async function createTestTorChildControl')+'\n'+
    ownerSource.replace("import {createTestTorChildControl} from './TorChildControl.experimental.mjs';",'').replace('export function createTestTorChildOwner','function createTestTorChildOwner')+'\n'+
    adapterSource.replace("import {Subprocess} from 'resource://gre/modules/Subprocess.sys.mjs';",'').replace("import {setTimeout,clearTimeout} from 'resource://gre/modules/Timer.sys.mjs';",'').replace('export const testGeckoTimers','const testGeckoTimers').replace('export async function spawnTestGeckoChild','async function spawnTestGeckoChild');
  w.__qaTorFactories=Cu.evalInSandbox(torCode+'\n({createTestTorChildOwner,spawnTestGeckoChild,testGeckoTimers});',torSandbox,'1.8','resource://gre/modules/altnet-owned-tor-qa.js',1);
  w.__qaTor=null;w.__qaTorChild=null;w.__qaChildPath=childPath;
  w.__qaStop=async()=>{if(w.__qaTor){if(!await w.__qaTor.lock())throw Error('Tor closure unconfirmed');const r=await w.__qaTorChild.wait(10000);if(!r?.terminated||!r?.eof||!r?.clean)throw Error('Tor closure unconfirmed');}};
 return true;
})();
'''
        assert browser.script(torinit,control,owner,adapter,child) is True
        # A real owned test Tor completes an authenticated onion echo before
        # the panel requests a profile change through the actual Linux frame.
        assert browser.script(workspace['WINDOW']+'''const f=w.__qaTorFactories;
          w.__qaTor=f.createTestTorChildOwner({openOwned:async()=>w.__qaTorChild=await f.spawnTestGeckoChild({script:w.__qaChildPath,verify:async p=>p===w.__qaChildPath}),timeoutMs:350000,timers:f.testGeckoTimers});
          return (async()=>await w.__qaTor.open()&&await w.__qaTor.send('a'.repeat(64)))();''') is True
        result=browser.panel('''return await win.altNetRecords.batch('tor-lifecycle-qa',Cu.cloneInto([{op:'context',key:'current',value:{profile:'fast',panic:false}}],content));''')
        assert result==[True]
        assert browser.script(workspace['WINDOW']+'''return w.__qaTorChild.wait(10000).then(v=>v.terminated===true&&v.eof===true&&v.clean===true);''') is True
        assert browser.panel("return win.localStorage.getItem('altnet.profile.v1')")=='fast'
        # Synchronously revoke inside the native SQLite transaction, after
        # tentative writes but before COMMIT. The pre-commit guard must roll back.
        assert browser.script(workspace['WINDOW']+'''const inner=b.browsingContext.currentWindowGlobal.innerWindowId;
          w.__qaMod.setQaBeforeContextCommit(()=>{w.__qaNested=w.__qaGate.lock(b,inner);w.__qaNested.catch(()=>{});});return true;''') is True
        rejected=browser.panel('''try{await win.altNetRecords.batch('tor-lifecycle-qa',Cu.cloneInto([{op:'context',key:'current',value:{profile:'anon',panic:false}}],content));return false;}catch{return true;}''')
        assert rejected
        assert browser.script(workspace['WINDOW']+'''w.__qaMod.setQaBeforeContextCommit(null);return w.__qaNested.then(()=>true,()=>false);''') is True
        assert browser.panel("return [win.localStorage.getItem('altnet.profile.v1'),win.localStorage.getItem('altnet.panic.v1')]")==['fast','0']
        result=browser.panel('''return await win.altNetRecords.batch('tor-lifecycle-qa',Cu.cloneInto([{op:'context',key:'current',value:{profile:'anon',panic:true}}],content));''')
        assert result==[True]
        assert browser.panel("return win.localStorage.getItem('altnet.panic.v1')")=='1'
        rows=browser.panel("return await win.altNetRecords.batch('altnet-account-v1',Cu.cloneInto([{op:'read',key:'current'}],content));")
        assert rows[0]==record
        print(json.dumps({'realGecko':True,'realLinuxFrameAndIPC':True,'syntheticVault':True,'accountWriteBlockedWithSecret':True,
          'asyncProfileBarrier':True,'panicBarrier':True,'userDataTouched':False,'realTor':True,'ownedTorExitedBeforeProfileAck':True,'reentrantRevokeRolledBack':True,'realNativeDialog':False,'productEnabled':False}),flush=True)
