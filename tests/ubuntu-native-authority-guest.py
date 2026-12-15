"""Synthetic privileged Gecko authority/SQLite experiment, never the product bridge."""
from pathlib import Path
import json, runpy, sys, tempfile
base=Path(__file__).resolve().parent
workspace=runpy.run_path(str(base/'ubuntu-workspace.py'))
gate=(base/'AccountWriteGate.experimental.mjs').read_text(encoding='utf-8')
authority=(base/'NativeAccountAuthority.experimental.mjs').read_text(encoding='utf-8')
fixture=(base/'gecko-fixture-authority.js').read_text(encoding='utf-8')
adapter=(base/'AccountBridgeAdapter.experimental.mjs').read_text(encoding='utf-8')
code=r'''
const gateSource=arguments[0], authoritySource=arguments[1], fixtureSource=arguments[2], adapterSource=arguments[3];
return (async()=>{
const w=Services.wm.getMostRecentWindow('navigator:browser');
const sandbox=Cu.Sandbox(Services.scriptSecurityManager.getSystemPrincipal(),{wantGlobalProperties:['crypto','TextEncoder','TextDecoder']});
sandbox.atob=w.atob.bind(w);sandbox.btoa=w.btoa.bind(w);
const makeGate=Cu.evalInSandbox(gateSource.replace('export function createAccountWriteGate','function createAccountWriteGate')+'\ncreateAccountWriteGate;',sandbox,'1.8','resource://gre/modules/altnet-gate-qa.js',1);
const makeAuthority=Cu.evalInSandbox(authoritySource.replace('export function createNativeAccountAuthority','function createNativeAccountAuthority')+'\ncreateNativeAccountAuthority;',sandbox,'1.8','resource://gre/modules/altnet-authority-qa.js',1);
const makeAdapter=Cu.evalInSandbox(adapterSource.replace('export function createExperimentalAccountBridge','function createExperimentalAccountBridge')+'\ncreateExperimentalAccountBridge;',sandbox,'1.8','resource://gre/modules/altnet-adapter-qa.js',1);
const fixture=Cu.evalInSandbox(fixtureSource+'\nAltNativeQAFixture;',sandbox,'1.8','resource://gre/modules/altnet-full-vault-qa.js',1);
const password='synthetic password 98324!',vault=await fixture.makeAuthorityVault(password);
const real=Services.storage.openSpecialDatabase('memory');
real.executeSimpleSQL('CREATE TABLE account_v1(slot INTEGER PRIMARY KEY,revision INTEGER NOT NULL,vault TEXT NOT NULL,book TEXT NOT NULL,reputation TEXT)');
let onCommit=null;
const db={executeSimpleSQL(sql){if(sql==='COMMIT' && onCommit)onCommit();real.executeSimpleSQL(sql);},createStatement(sql){return real.createStatement(sql);},get affectedRows(){return real.affectedRows;}};
let s=real.createStatement('INSERT INTO account_v1 VALUES (1,1,:vault,:book,NULL)');s.params.vault=vault;s.params.book='a.b.c.d.e';s.execute();s.finalize();
const read=()=>{const q=real.createStatement('SELECT revision,vault FROM account_v1 WHERE slot=1');try{return q.executeStep()?{revision:q.row.revision,vault:q.row.vault}:null;}finally{q.finalize();}};
const next=n=>({revision:n,vault,book:'a.b.c.d.e'}),assert=(ok,label)=>{if(!ok)throw Error(label);};
const tabs=[],listeners=[],allowed=new Set();let held=null,entered=null,network=null;
const deferred=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
const gate=makeGate(db),auth=makeAuthority({gate,read,verify:async(v,p)=>{const ok=await fixture.verifyFullNativeAccount(v,p);if(held){entered.resolve();await held.promise;}return ok;},isOwner:(owner,inner)=>allowed.has(owner)&&owner.browsingContext.currentWindowGlobal?.innerWindowId===inner,stopNetwork:()=>network?network.promise:Promise.resolve()});
let prompt=async()=>password;const validOwner=(owner,inner)=>allowed.has(owner)&&owner.browsingContext.currentWindowGlobal?.innerWindowId===inner;
const adapter=makeAdapter({authority:auth,read,promptPassword:()=>prompt(),isOwner:validOwner});
const frame=`addMessageListener('AltAuthorityQA:request',m=>sendAsyncMessage('AltAuthorityQA:operation',{...m.data,inner:content.windowGlobalChild.innerWindowId}));addMessageListener('AltAuthorityQA:response',m=>sendAsyncMessage('AltAuthorityQA:delivered',m.data));addEventListener('pagehide',()=>sendAsyncMessage('AltAuthorityQA:pagehide',{}),true);sendAsyncMessage('AltAuthorityQA:ready',{});`;
try{
  await auth.setContext('anon',false);
  for(let i=0;i<2;i++){const tab=w.gBrowser.addTrustedTab('about:blank');tabs.push(tab);const mm=tab.linkedBrowser.messageManager;await new Promise(resolve=>{const f=()=>{mm.removeMessageListener('AltAuthorityQA:ready',f);resolve();};mm.addMessageListener('AltAuthorityQA:ready',f);mm.loadFrameScript('data:application/javascript;charset=utf-8,'+encodeURIComponent(frame),false);});allowed.add(tab.linkedBrowser);}
  for(const tab of tabs){const mm=tab.linkedBrowser.messageManager,f=async msg=>{const d=msg.data,owner=msg.target;let ok=false,result=null;try{if(d.op==='unlock'){result=await auth.unlock(owner,d.inner,d.password);ok=!!result;}else if(d.op==='write'){result=auth.write(owner,d.inner,d.ticket,d.expected,next(d.expected+1));ok=true;}else if(d.op==='lock'){await auth.lock();ok=true;}else if(d.op==='dialog'){result=await adapter.unlock(owner,d.inner);ok=result;}else if(d.op==='windows'){result=adapter.windows(owner,d.inner,d.request);ok=true;}else if(d.op==='linux'){result=adapter.linux(owner,d.inner,d.changes);ok=true;}}catch{}mm.sendAsyncMessage('AltAuthorityQA:response',{id:d.id,ok,result});};mm.addMessageListener('AltAuthorityQA:operation',f);listeners.push(()=>mm.removeMessageListener('AltAuthorityQA:operation',f));}
  let serial=0;function call(tab,op,data={}){const mm=tab.linkedBrowser.messageManager,id=++serial;return new Promise((resolve,reject)=>{const timer=w.setTimeout(()=>{mm.removeMessageListener('AltAuthorityQA:delivered',f);reject(Error('IPC timeout'));},30000);const f=msg=>{if(msg.data.id!==id)return;w.clearTimeout(timer);mm.removeMessageListener('AltAuthorityQA:delivered',f);resolve(msg.data);};mm.addMessageListener('AltAuthorityQA:delivered',f);mm.sendAsyncMessage('AltAuthorityQA:request',{...data,op,id});});}
  assert(!(await call(tabs[0],'unlock',{password:'wrong'})).ok,'bad password');
  let a=await call(tabs[0],'unlock',{password}),b=await call(tabs[1],'unlock',{password});assert(a.ok&&b.ok,'full vault unlock two owners');
  assert(!(await call(tabs[1],'write',{ticket:a.result,expected:1})).ok,'owner binding');
  assert((await call(tabs[0],'write',{ticket:a.result,expected:1})).result===true,'real sqlite write');
  await call(tabs[1],'lock');assert(!(await call(tabs[0],'write',{ticket:a.result,expected:2})).ok,'lock revoked');assert(!(await call(tabs[1],'write',{ticket:b.result,expected:2})).ok,'other revoked');
  held=deferred();entered=deferred();const race=call(tabs[0],'unlock',{password});await entered.promise;await auth.lock();held.resolve();assert(!(await race).ok,'lock while verifying');held=null;entered=null;
  a=await call(tabs[0],'unlock',{password});assert(a.ok,'unlock after race');
  network=deferred();let ack=false;const lock=auth.lock().then(()=>{ack=true;});await Promise.resolve();assert(!ack,'network close pending');assert(!(await call(tabs[0],'unlock',{password})).ok,'unlock during close');network.resolve();await lock;network=null;assert(ack,'network close ack');
  a=await call(tabs[0],'unlock',{password});let nested,commitAck=false;onCommit=()=>{nested=auth.lock().then(()=>{commitAck=true;});assert(!commitAck,'nested lock too early');};
  assert((await call(tabs[0],'write',{ticket:a.result,expected:2})).ok,'nested real commit');onCommit=null;await nested;assert(commitAck&&read().revision===3,'nested commit ack');
  const winPut={op:'put',expected:3,next:next(4)},linuxPut=[{op:'put',key:'current',value:{expected:3,next:next(4)}}];
  assert(!(await call(tabs[0],'windows',{request:winPut})).ok,'old Windows put locked');assert(!(await call(tabs[0],'linux',{changes:linuxPut})).ok,'old Linux put locked');
  assert((await call(tabs[0],'dialog')).ok,'privileged dialog mocked');assert((await call(tabs[0],'windows',{request:winPut})).result===true,'windows schema write');
  const conflict=await call(tabs[0],'linux',{changes:linuxPut});assert(conflict.ok&&conflict.result[0]===false,'linux revision conflict');
  assert(!(await call(tabs[1],'linux',{changes:[{op:'put',key:'current',value:{expected:4,next:next(5)}}]})).ok,'other owner locked');
  await adapter.pagehide();assert(!(await call(tabs[0],'windows',{request:{op:'put',expected:4,next:next(5)}})).ok,'pagehide revoked');
  assert((await call(tabs[0],'dialog')).ok,'reopen for panic');await adapter.context('anon',true);assert(!(await call(tabs[0],'linux',{changes:[{op:'put',key:'current',value:{expected:4,next:next(5)}}]})).ok,'panic revoked');
  await adapter.context('anon',false);const dialog=deferred(),dialogEntered=deferred();prompt=()=>{dialogEntered.resolve();return dialog.promise;};
  const second=tabs[1].linkedBrowser,inner=second.browsingContext.currentWindowGlobal.innerWindowId;
  const late=adapter.unlock(second,inner);await dialogEntered.promise;const hidden=deferred(),mm=second.messageManager;
  const onHidden=async()=>{mm.removeMessageListener('AltAuthorityQA:pagehide',onHidden);await adapter.pagehide();hidden.resolve();};mm.addMessageListener('AltAuthorityQA:pagehide',onHidden);
  second.loadURI(Services.io.newURI('about:blank?changed'),{triggeringPrincipal:Services.scriptSecurityManager.getSystemPrincipal()});
  await Promise.race([hidden.promise,new Promise((_,reject)=>w.setTimeout(()=>reject(Error('pagehide timeout')),8000))]);dialog.resolve(password);assert(!(await late),'closed owner dialog rejected');
  return {realGecko:true,realMozStorage:true,twoIpcOwners:true,fullSyntheticVault:true,wrongPasswordRejected:true,ownerBinding:true,lockRaceRejected:true,networkBarrier:true,syntheticNestedCommit:true,ackAfterCommit:true,bothMessageShapes:true,oldPutBlocked:true,revisionConflict:true,syntheticPagehideAndPanic:true,realPagehideDuringMockDialog:true,productBridge:false};
}finally{for(const stop of listeners)stop();for(const tab of tabs)try{w.gBrowser.removeTab(tab);}catch{}try{real.close();}catch{}}
})();
'''
with tempfile.TemporaryDirectory(prefix='authority-profile-',dir=sys.argv[1]) as tmp:
    with workspace['session'](Path(tmp),headless=False,require_tor_status=False) as browser:
        result=browser.script(code,gate,authority,fixture,adapter)
        assert result and all(result.get(k) is True for k in ('realGecko','realMozStorage','twoIpcOwners','fullSyntheticVault','wrongPasswordRejected','ownerBinding','lockRaceRejected','networkBarrier','syntheticNestedCommit','ackAfterCommit','bothMessageShapes','oldPutBlocked','revisionConflict','syntheticPagehideAndPanic','realPagehideDuringMockDialog'))
        print(json.dumps(result,sort_keys=True),flush=True)
