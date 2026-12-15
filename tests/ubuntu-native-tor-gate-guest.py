"""Real Linux Gecko/frame/IPC test in a disposable overlay and profile.

The vault is synthetic. The native dialog and Tor stop callback are controlled
by the test; no user account, existing service or real Tor session is used.
"""
from pathlib import Path
import json,runpy,sys,tempfile

base=Path(__file__).resolve().parent
workspace=runpy.run_path(str(base/'ubuntu-workspace.py'))
fixture=(base/'gecko-fixture-gate.js').read_text(encoding='utf-8')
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
  w.__qaStop=null;
  w.__qaGate=mod.installQaTorGate(panel,{verify:fixture.identifyFullNativeAccount,
    verifyRecord:fixture.verifyNativeRecordIntegrity,
    verifyTransition:fixture.verifyOrdinaryAccountTransition,
    prepareMerge:fixture.prepareNativeMerge,
    stopNetwork:()=>w.__qaStop?w.__qaStop.promise:Promise.resolve(),promptPassword:async()=>password});
  return record;
})();
'''
with tempfile.TemporaryDirectory(prefix='tor-gate-profile-',dir=sys.argv[1]) as tmp:
    with workspace['session'](Path(tmp),executable=sys.argv[2],headless=True,require_tor_status=False) as browser:
        record=browser.script(script,fixture,password)
        assert isinstance(record,dict) and len(record['vault'])>100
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
        browser.script(workspace['WINDOW']+'''let resolve;const promise=new Promise(r=>resolve=r);w.__qaStop={promise,resolve};return true;''')
        browser.panel('''win.__qaState='pending';win.altNetRecords.batch('tor-lifecycle-qa',Cu.cloneInto([{op:'context',key:'current',value:{profile:'fast',panic:false}}],content)).then(()=>win.__qaState='done',()=>win.__qaState='error');return true;''')
        assert browser.panel("return [win.__qaState,win.localStorage.getItem('altnet.profile.v1')]")==['pending',None]
        browser.script(workspace['WINDOW']+'''w.__qaStop.resolve();w.__qaStop=null;return true;''')
        workspace['wait'](lambda:browser.panel("return win.__qaState==='done'"),'async profile barrier',15)
        assert browser.panel("return win.localStorage.getItem('altnet.profile.v1')")=='fast'
        result=browser.panel('''return await win.altNetRecords.batch('tor-lifecycle-qa',Cu.cloneInto([{op:'context',key:'current',value:{profile:'anon',panic:true}}],content));''')
        assert result==[True]
        assert browser.panel("return win.localStorage.getItem('altnet.panic.v1')")=='1'
        rows=browser.panel("return await win.altNetRecords.batch('altnet-account-v1',Cu.cloneInto([{op:'read',key:'current'}],content));")
        assert rows[0]==record
        print(json.dumps({'realGecko':True,'realLinuxFrameAndIPC':True,'syntheticVault':True,'accountWriteBlockedWithSecret':True,
          'asyncProfileBarrier':True,'panicBarrier':True,'userDataTouched':False,'realTor':False,'realNativeDialog':False,'productEnabled':False}),flush=True)
