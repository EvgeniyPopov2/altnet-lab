"""Disposable Linux Gecko: two isolated tab owners and an owned Tor child.
This tests native destruction callbacks, not product UI or actual top-level windows.
"""
from pathlib import Path
import json,runpy,sys,tempfile
base=Path(__file__).resolve().parent
workspace=runpy.run_path(str(base/'ubuntu-workspace.py'))
control=(base/'TorChildControl.experimental.mjs').read_text(encoding='utf-8')
owner=(base/'TorChildOwner.experimental.mjs').read_text(encoding='utf-8')
adapter=(base/'TorChildGeckoAdapter.experimental.mjs').read_text(encoding='utf-8')
unified=(base/'LinuxUnifiedSecurityOwner.experimental.mjs').read_text(encoding='utf-8')
child=str((base/'tor-live-ack-child.experimental.py').resolve())
script=r'''
const [controlSource,ownerSource,adapterSource,unifiedSource,path]=arguments;
return (async()=>{let phase='setup';try{
 const w=Services.wm.getMostRecentWindow('navigator:browser'),{Subprocess}=ChromeUtils.importESModule('resource://gre/modules/Subprocess.sys.mjs');
 const timers=ChromeUtils.importESModule('resource://gre/modules/Timer.sys.mjs');
 const s=Cu.Sandbox(Services.scriptSecurityManager.getSystemPrincipal());s.Services=Services;s.Subprocess=Subprocess;s.setTimeout=timers.setTimeout;s.clearTimeout=timers.clearTimeout;
 const source=controlSource.replace('export async function createTestTorChildControl','async function createTestTorChildControl')+'\n'+
  ownerSource.replace("import {createTestTorChildControl} from './TorChildControl.experimental.mjs';",'').replace('export function createTestTorChildOwner','function createTestTorChildOwner')+'\n'+
  adapterSource.replace("import {Subprocess} from 'resource://gre/modules/Subprocess.sys.mjs';",'').replace("import {setTimeout,clearTimeout} from 'resource://gre/modules/Timer.sys.mjs';",'').replace('export const testGeckoTimers','const testGeckoTimers').replace('export async function spawnTestGeckoChild','async function spawnTestGeckoChild')+'\n'+
  unifiedSource.replace('export function createTestLinuxUnifiedOwner','function createTestLinuxUnifiedOwner');
 phase='sandbox';const f=Cu.evalInSandbox(source+'\n({createTestTorChildOwner,spawnTestGeckoChild,testGeckoTimers,createTestLinuxUnifiedOwner});',s,'1.8','resource://gre/modules/qa-unified-owner.js',1);
 let child,stopCalls=0,instance=f.createTestTorChildOwner({openOwned:async()=>child=await f.spawnTestGeckoChild({script:path,verify:async p=>p===path}),timeoutMs:350000,timers:f.testGeckoTimers});
 phase='storage';const storage=Services.storage.openSpecialDatabase('memory');storage.executeSimpleSQL("CREATE TABLE qa_state(slot INTEGER PRIMARY KEY,revision INTEGER,profile TEXT,panic INTEGER,locked INTEGER)");storage.executeSimpleSQL("INSERT INTO qa_state VALUES(1,0,'anon',0,0)");
 const read=()=>{const q=storage.createStatement('SELECT revision,profile,panic,locked FROM qa_state WHERE slot=1');try{if(!q.executeStep())throw Error('missing');return {revision:q.row.revision,profile:q.row.profile,panic:q.row.panic===1,sessionLocked:q.row.locked===1};}finally{q.finalize();}};
 const commit=(old,next,guard)=>{storage.executeSimpleSQL('BEGIN IMMEDIATE');try{
  const r=read();if(!guard()||r.revision!==old.revision||r.profile!==old.profile||r.panic!==old.panic||r.sessionLocked!==old.sessionLocked)throw Error('changed');
  const q=storage.createStatement('UPDATE qa_state SET revision=:revision,profile=:profile,panic=:panic,locked=:locked WHERE slot=1 AND revision=:old');
  try{q.params.revision=next.revision;q.params.profile=next.profile;q.params.panic=next.panic?1:0;q.params.locked=next.sessionLocked?1:0;q.params.old=old.revision;q.execute();}finally{q.finalize();}
  if(storage.affectedRows!==1||!guard())throw Error('changed');storage.executeSimpleSQL('COMMIT');return true;
 }catch(e){try{storage.executeSimpleSQL('ROLLBACK');}catch{}throw e;}};
 const live=(browser,inner)=>browser.isConnected&&browser.browsingContext?.currentWindowGlobal?.innerWindowId===inner;
 phase='contexts';const principal=Services.scriptSecurityManager.getSystemPrincipal();
 const tabA=w.gBrowser.addTab('about:blank',{triggeringPrincipal:principal}),tabB=w.gBrowser.addTab('about:blank',{triggeringPrincipal:principal}),tabForeign=w.gBrowser.addTab('about:blank',{triggeringPrincipal:principal});
 const browserA=tabA.linkedBrowser,browserB=tabB.linkedBrowser,foreign=tabForeign.linkedBrowser;
 const wait=async()=>{for(let i=0;i<100;i++){if([browserA,browserB,foreign].every(b=>b.browsingContext?.currentWindowGlobal?.innerWindowId>0))return;await new Promise(r=>timers.setTimeout(r,50));}throw Error('contexts unavailable');};
 try{
  await wait();const a=browserA.browsingContext.currentWindowGlobal.innerWindowId,b=browserB.browsingContext.currentWindowGlobal.innerWindowId,c=foreign.browsingContext.currentWindowGlobal.innerWindowId;
  phase='tor';if(!await instance.open()||!await instance.send('a'.repeat(64)))throw Error('onion unavailable');
  phase='native-owner';const gate={lock:()=>instance.lock(),legacyPut:async()=>false};
  const native=f.createTestLinuxUnifiedOwner({gate,read,commit,isOwner:live,notify:()=>{},stopOwned:async()=>{stopCalls++;if(!await instance.lock())throw Error('stop failed');const r=await child.wait(10000);if(!r?.terminated||!r?.eof||!r?.clean)throw Error('stop unconfirmed');}});
  native.registerWindow(browserA,a);native.registerWindow(browserB,b);
  phase='foreign';if(await native.closeWindow(foreign,c)!==false||stopCalls!==0)throw Error('foreign owner interfered');w.gBrowser.removeTab(tabForeign);
  phase='first-close';w.gBrowser.removeTab(tabA);for(let i=0;i<100&&live(browserA,a);i++)await new Promise(r=>timers.setTimeout(r,20));
  if(live(browserA,a)||!await native.closeWindow(browserA,a)||stopCalls!==0||native.snapshot(browserB,b).sessionLocked)throw Error('first owner closure failed');
  phase='last-close';w.gBrowser.removeTab(tabB);for(let i=0;i<100&&live(browserB,b);i++)await new Promise(r=>timers.setTimeout(r,20));
  if(live(browserB,b))throw Error('last owner still live');
  const close=native.closeWindow(browserB,b);if(stopCalls!==1)throw Error('stop not started');
  if(!await close)throw Error('lock unconfirmed');const r=await child.wait(10000),state=read();
  if(!r?.terminated||!r?.eof||!r?.clean||!state.sessionLocked||state.revision!==1)throw Error('bad close');
  return {realGecko:true,realOwnedTor:true,twoBrowserContexts:true,twoTopLevelWindows:false,
   foreignOwnerIgnored:true,firstClosePreservedTor:true,lastCloseAwaitedTor:true,lockedRevisionCommitted:true,
   syntheticAccountState:true,productEnabled:false,userProfile:false};
 }finally{try{await instance.lock();}catch{}for(const t of [tabA,tabB,tabForeign])try{if(t.isConnected)w.gBrowser.removeTab(t);}catch{}storage.close();}
 }catch(e){const name=['Error','TypeError','SyntaxError','AbortError'].includes(e?.name)?e.name:'other';
 const known=['contexts unavailable','onion unavailable','owner unavailable','invalid state','foreign owner interfered','first owner closure failed','last owner still live','stop not started','lock unconfirmed','bad close','invalid child','test child unavailable'];
 return {status:'failed',phase,errorName:name,marker:known.find(x=>e?.message===x)||'other'};}
})();
'''
with tempfile.TemporaryDirectory(prefix='gecko-unified-owner-',dir=sys.argv[1]) as tmp:
 with workspace['session'](Path(tmp),executable=sys.argv[2],headless=True,require_tor_status=False) as browser:
  browser.client.sock.settimeout(370);browser.client.call('WebDriver:SetTimeouts',{'script':360000})
  result=browser.script(script,control,owner,adapter,unified,child)
  required=('realGecko','realOwnedTor','twoBrowserContexts','foreignOwnerIgnored','firstClosePreservedTor','lastCloseAwaitedTor','lockedRevisionCommitted')
  if not result or not all(result.get(k) is True for k in required):
   if isinstance(result,dict):print(json.dumps({k:result.get(k) for k in ('status','phase','errorName','marker')}),flush=True)
   raise RuntimeError('QA incomplete')
  print(json.dumps(result,sort_keys=True),flush=True)
