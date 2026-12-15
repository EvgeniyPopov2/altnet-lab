"""Disposable privileged Gecko receiver; stdout contains public QA events only."""
import json,os,runpy,sys,tempfile,threading,time
from pathlib import Path
root=Path(__file__).resolve().parent
workspace=runpy.run_path(str(root/'ubuntu-workspace.py'))
driver=runpy.run_path(str(root/'ubuntu-password-driver.py'))
adapter=(root/'TorChildGeckoAdapter.experimental.mjs').read_text(encoding='utf-8')
bundle=(root/'gecko-tor-receiver-external.js').read_text(encoding='utf-8')

def get_message():
 line=sys.stdin.readline(524289)
 if not line or len(line)>524288:raise ValueError('bad input')
 value=json.loads(line)
 if not isinstance(value,dict):raise ValueError('bad input')
 return value

def emit(value):print(json.dumps(value,separators=(',',':'),ensure_ascii=True),flush=True)

initialize=r'''
const [source,bundle]=arguments;
return (async()=>{
 const w=Services.wm.getMostRecentWindow('navigator:browser');
 const {Subprocess}=ChromeUtils.importESModule('resource://gre/modules/Subprocess.sys.mjs');
 const timers=ChromeUtils.importESModule('resource://gre/modules/Timer.sys.mjs');
 const s=Cu.Sandbox(Services.scriptSecurityManager.getSystemPrincipal(),{wantGlobalProperties:['crypto','TextEncoder','TextDecoder']});
 s.Services=Services;s.Subprocess=Subprocess;s.setTimeout=timers.setTimeout;s.clearTimeout=timers.clearTimeout;
 s.Cc=Components.classes;s.Ci=Components.interfaces;s.AbortController=w.AbortController;s.AbortSignal=w.AbortSignal;
 s.atob=w.atob.bind(w);s.btoa=w.btoa.bind(w);s.console=Object.freeze({log(){},info(){},warn(){},error(){},debug(){}});
 const code=source.replace("import {Subprocess} from 'resource://gre/modules/Subprocess.sys.mjs';",'')
  .replace("import {setTimeout,clearTimeout} from 'resource://gre/modules/Timer.sys.mjs';",'')
  .replace('export const testGeckoTimers','const testGeckoTimers').replace('export async function spawnTestGeckoChild','async function spawnTestGeckoChild');
 const a=Cu.evalInSandbox(code+'\n({spawnTestGeckoChild,testGeckoTimers});',s,'1.8','resource://gre/modules/qa-child.js',1);
 const f=Cu.evalInSandbox(bundle+'\nAltTorReceiverFixture;',s,'1.8','resource://gre/modules/qa-receiver.js',1);
 const prepared=await f.prepareReceiver();w.__altnetSyntheticReceiver={a,f,prepared,children:[]};
 return {recipientCard:prepared.recipientCard,recipientDevice:prepared.recipientDevice};
})();
'''
# Имена таблиц в одноразовой базе совпадают с именами рабочего хранилища.
# Модуль смены пароля видит ту же базу без подмены его проверок.
schema=r'''
function qaStorage(db){
 const names=q=>q.replaceAll('tor_secret_qa','tor_secret_v1').replaceAll('tor_anchor_qa','tor_anchor_v1');
 return {executeSimpleSQL:q=>db.executeSimpleSQL(names(q)),createStatement:q=>db.createStatement(names(q))};
}
'''
run=schema+r'''
const [peers,paths,signalDir,dbPath,clockPath,revision]=arguments;
return (async()=>{
 const w=Services.wm.getMostRecentWindow('navigator:browser'),v=w.__altnetSyntheticReceiver;
 if(!v||!Array.isArray(paths)||paths.length!==2)throw Error('invalid fixture');
 const mark=(kind,index)=>{
  const file=Components.classes['@mozilla.org/file/local;1'].createInstance(Components.interfaces.nsIFile);
  file.initWithPath(signalDir+'/'+kind+'-'+index);file.create(Components.interfaces.nsIFile.NORMAL_FILE_TYPE,0o600);
 };
 const file=path=>{const f=Components.classes['@mozilla.org/file/local;1'].createInstance(Components.interfaces.nsIFile);f.initWithPath(path);return f;};
 const dir=Services.dirsvc.get("ProfD",Components.interfaces.nsIFile).clone();
 dir.append("altnet-workspace.sqlite");
 if(dir.path!==dbPath||!dbPath.startsWith("/dev/shm/altnet-gecko-profile."))throw Error("unexpected database");
 const mod=ChromeUtils.importESModule("moz-src:///browser/components/abouttor/WorkspaceRecords.sys.mjs");
 const owner=w.gBrowserInit.altNetWorkspace.client,inner=owner.browsingContext.currentWindowGlobal.innerWindowId;
 const panel={owner,inner,revision,
   attach:stop=>mod.attachPrivateSession(owner,inner,revision,stop),
   lock:()=>new Promise((resolve,reject)=>{
     const mm=owner.messageManager;
     const done=msg=>{mm.removeMessageListener("AltNet:TestLockResult",done);resolve(msg.data===true);};
     mm.addMessageListener("AltNet:TestLockResult",done);
     mm.loadFrameScript("data:application/javascript,"+encodeURIComponent(
       'content.wrappedJSObject.altNetSecurity.lock().then(ok=>sendAsyncMessage("AltNet:TestLockResult",ok),()=>sendAsyncMessage("AltNet:TestLockResult",false));'),false);
   })};
 const store=Services.storage.openDatabase(file(dbPath)),timeStore=Services.storage.openDatabase(file(clockPath));
 const identity=v.prepared.own.session.personas.anon.id;
 try{const result=await v.f.runExternalMany(qaStorage(store),timeStore,async i=>{
   mark('opening',i);const path=paths[i],child=await v.a.spawnTestGeckoChild({script:path,verify:async p=>p===path});v.children.push(child);return child;
  },v.a.testGeckoTimers,v.prepared,peers,async i=>mark('bound',i),panel);return {result,identity,pid:Services.appinfo.processID};}
 finally{for(const child of v.children)try{child.kill();await child.wait(10000);}catch{}try{store.close();}catch{}try{timeStore.close();}catch{}}
})();
'''
verify=schema+r'''
const [receiverSource,dbPath,clockPath,identity,peers,rotated]=arguments;
return (async()=>{
 const w=Services.wm.getMostRecentWindow('navigator:browser');
 const s=Cu.Sandbox(Services.scriptSecurityManager.getSystemPrincipal(),{wantGlobalProperties:['crypto','TextEncoder','TextDecoder']});
 s.Services=Services;s.setTimeout=w.setTimeout.bind(w);s.clearTimeout=w.clearTimeout.bind(w);s.AbortController=w.AbortController;s.AbortSignal=w.AbortSignal;
 s.atob=w.atob.bind(w);s.btoa=w.btoa.bind(w);s.console=Object.freeze({log(){},info(){},warn(){},error(){},debug(){}});
 const recv=Cu.evalInSandbox(receiverSource+'\nAltTorReceiverFixture;',s,'1.8','resource://gre/modules/qa-persist-verify.js',1);
 const file=path=>{const f=Components.classes['@mozilla.org/file/local;1'].createInstance(Components.interfaces.nsIFile);f.initWithPath(path);return f;};
 const store=Services.storage.openDatabase(file(dbPath)),clock=Services.storage.openDatabase(file(clockPath));
 try{
  if(!await recv.rejectWrongPassword(store))throw Error('wrong password accepted');
  const result=await recv.verifyReopened(qaStorage(store),clock,identity,peers,rotated);
  return {...result,wrongPasswordRejected:true,pid:Services.appinfo.processID};
 }finally{store.close();clock.close();}
})();
'''
cleanup=r'''const w=Services.wm.getMostRecentWindow('navigator:browser');delete w.__altnetSyntheticReceiver;return true;'''
try:
 base=Path(sys.argv[1]).resolve(strict=True)
 if base.parent!=Path('/dev/shm') or not base.name.startswith('altnet-gecko-profile.'):raise ValueError('bad QA root')
 with tempfile.TemporaryDirectory(prefix='receiver-gecko-',dir=base) as tmp:
  clock=Path(tmp)/'clock.sqlite'
  first=Path(tmp)/'first';first.mkdir(mode=0o700)
  db=first/'appdata/altnet/browser-profile/altnet-workspace.sqlite'
  os.environ['HOME']=str(first)
  signal=Path(tmp)/'events';signal.mkdir(mode=0o700)
  with workspace['session'](first,executable=sys.argv[2],headless=True,require_tor_status=False) as browser:
   browser.client.sock.settimeout(780);browser.client.call('WebDriver:SetTimeouts',{'script':770000})
   workspace['wait'](lambda:browser.panel("return !!win.document.querySelector('.altnet-header-actions')"),'client',30)
   policy=browser.panel("return await win.altNetSecurity.read()")
   if policy!=dict(profile='anon',panic=False,sessionLocked=True,revision=1):raise RuntimeError('invalid session')
   if browser.panel("return (await win.altNetRecords.batch('altnet-account-v1',[{op:'read',key:'current'}]))[0]!==null"):raise RuntimeError('refuse occupied profile')
   emit({'status':'prepared','recipient':browser.script(initialize,adapter,bundle)})
   request=get_message()
   if set(request)!={'peers','childPaths'} or len(request['peers'])!=2 or len(request['childPaths'])!=2:raise ValueError('bad input')
   done=threading.Event()
   def watch():
    seen=set()
    while not done.is_set():
     for kind in ('opening','bound'):
      for index in range(2):
       name=f'{kind}-{index}'
       if name not in seen and (signal/name).is_file():seen.add(name);emit({'status':kind,'index':index})
     done.wait(.05)
   watcher=threading.Thread(target=watch,daemon=True);watcher.start()
   try:
    saved=browser.script(run,request['peers'],request['childPaths'],str(signal),str(db),str(clock),policy['revision'])
    result=saved['result']
    if not result or not all(result.get(k) is True for k in ('twoSenders','oneReceiver','atomicCAS','ackSameLease','ownedChildrenClosed')):raise RuntimeError('unconfirmed')
   finally:
    done.set();watcher.join(2)
    try:browser.script(cleanup)
    except Exception:pass
  try:os.kill(saved['pid'],0)
  except ProcessLookupError:pass
  else:raise RuntimeError('first process still alive')
  disk=db.read_bytes()
  if not disk.startswith(b'SQLite format 3\x00') or any(item[k].encode() in disk for item in request['peers'] for k in ('intro','card')):raise RuntimeError('invalid records')
  second=first
  # Передаём только публичные данные для проверки заново открытых записей.
  peers=[{k:v for k,v in item.items() if k!='intro'} for item in request['peers']]
  with workspace['session'](second,executable=sys.argv[2],headless=False,require_tor_status=False) as browser:
   browser.client.sock.settimeout(180);browser.client.call('WebDriver:SetTimeouts',{'script':170000})
   workspace['wait'](lambda:browser.panel("return !!win.document.querySelector('.altnet-header-actions')"),'client',30)
   if browser.panel("return await win.altNetSecurity.read()")!=policy:raise RuntimeError('session not locked')
   blocked=browser.panel("""
    const records=win.altNetRecords,read=async()=>(await records.batch('altnet-account-v1',[{op:'read',key:'current'}]))[0];
    const before=await read();
    if(before?.revision!==3)return false;
    try{await records.batch('altnet-account-v1',[{op:'put',key:'current',value:{expected:3,next:{...before,revision:4}}}]);return false;}
    catch{return JSON.stringify(before)===JSON.stringify(await read());}
   """)
   if blocked is not True:raise RuntimeError('unprotected write')
   check=browser.script(verify,bundle,str(db),str(clock),saved['identity'],peers,False)
   # В новом процессе открыть тот же синтетический аккаунт штатной формой.
   # Не экспортируем токены и не читаем содержимое карточек из DOM.
   browser.panel("win.location.hash='#section/profile';return true;")
   def visible(selector):
    return browser.panel("const el=win.document.querySelector(args[0]);return !!el?.getClientRects().length;",selector)
   workspace['wait'](lambda:visible('[data-identity-action=unlock]'),'locked account',30)
   def routes():
    return browser.script(workspace['WINDOW']+r"""
     const api=ChromeUtils.importESModule("moz-src:///browser/components/abouttor/WorkspaceRecords.sys.mjs");
     const inner=b.browsingContext.currentWindowGlobal.innerWindowId;
     const contacts=arguments[0];
     return Promise.all(contacts.map(([issuer,device])=>api.verifyPrivateContact(b,inner,issuer,device)));
    """,[[p['issuer'],p['device']] for p in peers])
   if routes()!=[False,False]:raise RuntimeError('routes accessible before login')
   browser.panel("""
     win.document.querySelector('[data-identity-field=password]').value='synthetic test password 42!';
     return true;
   """)
   driver['click'](browser,'[data-identity-action=unlock]')
   workspace['wait'](lambda:visible('[data-identity-action=lock]'),'open test account',45)
   if not visible('[data-tor-vault=open]') or routes()!=[True,True]:raise RuntimeError('routes not opened')
   check['nativeRoutesAfterLogin']=True
   browser.panel("win.location.hash='#section/reputation';return true;")
   workspace['wait'](lambda:visible('[data-reputation-received-count]'),'received documents',25)
   shown=browser.panel("""
     const summary=win.document.querySelector('[data-reputation-received-count]');
     summary.parentElement.open=true;
     const rows=[...summary.parentElement.querySelectorAll('.rep-received code')];
     return summary.textContent.trim().endsWith('· 2') && rows.length===2 &&
       args[0].every(id=>rows.some(row=>row.textContent.startsWith(id)));
   """,[peer['wireId'][:12] for peer in peers])
   if shown is not True:raise RuntimeError('documents not visible')
   check['bothReceiptsVisibleAfterLogin']=True
   browser.panel("win.location.hash='#section/profile';return true;")
   workspace['wait'](lambda:visible('[data-identity-action=lock]'),'lock button',25)
   driver['rename'](browser,'synthetic test password 42!',3,check,True)
   if not visible('[data-tor-vault=open]') or routes()!=[True,True]:raise RuntimeError('routes not rebound')
   check['nativeRoutesAfterEdit']=True
   driver['rotate'](browser,'synthetic test password 42!','synthetic replacement 43!',4,check)
   if not visible('[data-tor-vault=open]') or routes()!=[True,True]:raise RuntimeError('routes after login')
   check['nativeRoutesAfterPassword']=True
   browser.panel("win.document.querySelector('[data-identity-action=lock]').click();return true;")
   workspace['wait'](lambda:visible('[data-identity-action=unlock]'),'session closed',25)
   if browser.panel("return await win.altNetSecurity.read()")!=policy:raise RuntimeError('lock not confirmed')
   if routes()!=[False,False]:raise RuntimeError('routes not locked')
   check['nativeRoutesClosedOnLock']=True
   check['accountButtonRelockedAfterRestart']=True
  second_pid=check.pop('pid')
  if second_pid==saved['pid'] or not all(check.get(k) is True for k in ('sameIdentity','twoSignedStatements','storedIntrosReadable','sameSyntheticPassword','wrongPasswordRejected')):raise RuntimeError('reopen failed')
  with workspace['session'](first,executable=sys.argv[2],headless=True,require_tor_status=False) as browser:
   browser.client.sock.settimeout(180);browser.client.call('WebDriver:SetTimeouts',{'script':170000})
   workspace['wait'](lambda:browser.panel("return !!win.document.querySelector('.altnet-header-actions')"),'client',30)
   if browser.panel("return await win.altNetSecurity.read()")!=policy:raise RuntimeError('reopened session not locked')
   final=browser.script(verify,bundle,str(db),str(clock),saved['identity'],peers,True)
   if final['pid'] in (saved['pid'],second_pid) or not all(final.get(k) is True for k in
      ('sameIdentity','twoSignedStatements','storedIntrosReadable','previousPasswordRejected','rotatedPasswordAccepted')):
    raise RuntimeError('password rotation failed')
   if not final.get('protectedRenamePersisted'):raise RuntimeError('missing profile edit')
   check.update(previousPasswordRejected=True,rotatedPasswordAccepted=True,verifiedAfterPasswordRestart=True,protectedRenamePersisted=True)
  result.update(check,receiverRestarted=True,noPlaintextCardsOrIntrosInMainDb=True,realPanelAccountSlot=True,legacyWriteRejected=True)
  emit({'status':'completed','result':result})
except Exception:
 emit({'status':'failed'})
 sys.exit(1)
