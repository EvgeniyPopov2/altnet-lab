"""Изолированная проверка экспериментального gate в реальном Gecko на Ubuntu.

Профиль и данные синтетические. Проверка не подключает gate к приложению и
не исследует Windows или нативную проверку пароля. Reentrant COMMIT намеренно
имитируется внутри обёртки, но сама транзакция выполняется mozStorage.
"""
from pathlib import Path
import json
import runpy
import sys
import tempfile

base = Path(__file__).resolve().parent
workspace = runpy.run_path(str(base / 'ubuntu-workspace.py'))
source = (base / 'AccountWriteGate.experimental.mjs').read_text(encoding='utf-8')
assert source.count('export function createAccountWriteGate') == 1
code = r'''
const sourceArg=arguments[0];
return (async()=>{
const w=Services.wm.getMostRecentWindow('navigator:browser');
const source=sourceArg.replace('export function createAccountWriteGate','function createAccountWriteGate');
const sandbox=Cu.Sandbox(Services.scriptSecurityManager.getSystemPrincipal(),{wantGlobalProperties:['crypto']});
const make=Cu.evalInSandbox(source+'\ncreateAccountWriteGate;',sandbox,'1.8','resource://gre/modules/altnet-gate-qa.js',1);
const real=Services.storage.openSpecialDatabase('memory');
real.executeSimpleSQL('CREATE TABLE account_v1(slot INTEGER PRIMARY KEY,revision INTEGER NOT NULL,vault TEXT NOT NULL,book TEXT NOT NULL,reputation TEXT)');
let onCommit=null;
const db={executeSimpleSQL(sql){if(sql==='COMMIT' && onCommit)onCommit();real.executeSimpleSQL(sql);},
  createStatement(sql){return real.createStatement(sql);}, get affectedRows(){return real.affectedRows;}};
const gate=make(db), value='a.b.c.d.e', next=n=>({revision:n,vault:value,book:value,reputation:value});
const assert=(ok,label)=>{if(!ok)throw Error(label);};
function revision(){const s=real.createStatement('SELECT revision FROM account_v1 WHERE slot=1');
  try{return s.executeStep()?s.row.revision:0;}finally{s.finalize();}}
const frame=`addMessageListener('AltNetGateQA:request', m=>{
  sendAsyncMessage('AltNetGateQA:operation', {...m.data, inner:content.windowGlobalChild.innerWindowId});
}); addMessageListener('AltNetGateQA:response',m=>sendAsyncMessage('AltNetGateQA:delivered',m.data));
sendAsyncMessage('AltNetGateQA:ready',{});`;
const tabs=[], listeners=[];
try {
  await gate.setContext('anon',false);
  for(let i=0;i<2;i++){
    const tab=w.gBrowser.addTrustedTab('about:blank');tabs.push(tab);
    const mm=tab.linkedBrowser.messageManager;
    await new Promise(resolve=>{const f=()=>{mm.removeMessageListener('AltNetGateQA:ready',f);resolve();};
      mm.addMessageListener('AltNetGateQA:ready',f);
      mm.loadFrameScript('data:application/javascript;charset=utf-8,'+encodeURIComponent(frame),false);});
  }
  const allowed=new Set(tabs.map(t=>t.linkedBrowser));
  const handler=tab=>async msg=>{
    const d=msg.data, target=msg.target, active=target?.browsingContext?.currentWindowGlobal?.innerWindowId;
    let ok=false, result=null;
    try{
      if(!allowed.has(target) || active!==d.inner)throw Error('owner');
      if(d.op==='unlock'){result=gate.verifiedUnlock(target,d.inner);ok=true;}
      else if(d.op==='write'){result=gate.run(target,d.inner,d.ticket,d.expected,next(d.expected+1));ok=true;}
      else if(d.op==='lock'){await gate.close();result=true;ok=true;}
    }catch{}
    tab.linkedBrowser.messageManager.sendAsyncMessage('AltNetGateQA:response',{id:d.id,ok,result});
  };
  for(const tab of tabs){const mm=tab.linkedBrowser.messageManager, f=handler(tab);
    mm.addMessageListener('AltNetGateQA:operation',f);listeners.push(()=>mm.removeMessageListener('AltNetGateQA:operation',f));}
  let serial=0;
  function call(tab,op,data={}){
    const mm=tab.linkedBrowser.messageManager,id=++serial;
    return new Promise((resolve,reject)=>{
      const timer=w.setTimeout(()=>{mm.removeMessageListener('AltNetGateQA:delivered',f);reject(Error('IPC timeout'));},15000);
      const f=msg=>{if(msg.data.id!==id)return;w.clearTimeout(timer);mm.removeMessageListener('AltNetGateQA:delivered',f);resolve(msg.data);};
      mm.addMessageListener('AltNetGateQA:delivered',f);mm.sendAsyncMessage('AltNetGateQA:request',{...data,op,id});
    });
  }
  const a=await call(tabs[0],'unlock'), b=await call(tabs[1],'unlock');
  assert(a.ok&&b.ok,'two owners unlock');
  assert((await call(tabs[0],'write',{ticket:a.result,expected:0})).result===true,'write before lock');
  assert((await call(tabs[1],'lock')).ok,'lock ack');
  assert(!(await call(tabs[0],'write',{ticket:a.result,expected:1})).ok,'old ticket rejected');
  assert(!(await call(tabs[1],'write',{ticket:b.result,expected:1})).ok,'other old ticket rejected');
  assert(revision()===1,'record unchanged after lock');
  const c=await call(tabs[0],'unlock');assert(c.ok,'reopen');
  assert(!(await call(tabs[1],'write',{ticket:c.result,expected:1})).ok,'owner binding');
  // Deliberate nested JS callback during COMMIT, executed around real mozStorage.
  let ack=false, pending;
  onCommit=()=>{pending=gate.close();pending.then(()=>{ack=true;});assert(!ack,'premature lock acknowledgement');};
  assert((await call(tabs[0],'write',{ticket:c.result,expected:1})).ok,'commit test');
  onCommit=null;await pending;assert(ack && revision()===2,'ack after real COMMIT');
  assert(!(await call(tabs[0],'write',{ticket:c.result,expected:2})).ok,'revoked after nested lock');
  return {realGecko:true,realMozStorage:true,twoIpcOwners:true,writeBeforeLock:true,
    oldTicketsRejected:true,ownerBinding:true,syntheticNestedCommit:true,ackAfterCommit:true,
    nativePasswordMocked:true,windowsTested:false,productGateEnabled:false};
} finally {
  for(const stop of listeners)stop();
  for(const tab of tabs)try{w.gBrowser.removeTab(tab);}catch{}
  try{real.close();}catch{}
}
})();
'''

with tempfile.TemporaryDirectory(prefix='gate-profile-', dir=sys.argv[1]) as tmp:
    with workspace['session'](Path(tmp), headless=False, require_tor_status=False) as browser:
        result = browser.script(code, source)
        if not result or not all(result.get(k) is True for k in ('realGecko','realMozStorage','twoIpcOwners',
                'writeBeforeLock','oldTicketsRejected','ownerBinding','syntheticNestedCommit','ackAfterCommit')):
            raise RuntimeError('Gate QA did not satisfy assertions')
        print(json.dumps(result, sort_keys=True), flush=True)
