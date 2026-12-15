"""Two independent Gecko processes, synthetic SQLite on private tmpfs only.
Sensitive records are encrypted by AltNet, but the SQLite file/header is not.
No network, real profile, or system Tor is used in this persistence test.
"""
import json,os,runpy,sys,tempfile
from pathlib import Path
root=Path(__file__).resolve().parent
workspace=runpy.run_path(str(root/'ubuntu-workspace.py'))
receiver=(root/'gecko-tor-persistence-fixture.js').read_text(encoding='utf-8')
sender=(root/'gecko-tor-sender-separate.js').read_text(encoding='utf-8')

setup=r'''
const [receiverSource,senderSource,dbPath,clockPath]=arguments;
return (async()=>{
 const w=Services.wm.getMostRecentWindow('navigator:browser');
 const s=Cu.Sandbox(Services.scriptSecurityManager.getSystemPrincipal(),{wantGlobalProperties:['crypto','TextEncoder','TextDecoder']});
 s.Services=Services;s.setTimeout=w.setTimeout.bind(w);s.clearTimeout=w.clearTimeout.bind(w);s.AbortController=w.AbortController;s.AbortSignal=w.AbortSignal;
 s.atob=w.atob.bind(w);s.btoa=w.btoa.bind(w);s.console=Object.freeze({log(){},info(){},warn(){},error(){},debug(){}});
 const recv=Cu.evalInSandbox(receiverSource+'\nAltTorPersistenceFixture;',s,'1.8','resource://gre/modules/qa-persist-receiver.js',1);
 const send=Cu.evalInSandbox(senderSource+'\nAltTorSenderFixture;',s,'1.8','resource://gre/modules/qa-persist-sender.js',1);
 const file=path=>{const f=Components.classes['@mozilla.org/file/local;1'].createInstance(Components.interfaces.nsIFile);f.initWithPath(path);return f;};
 const store=Services.storage.openDatabase(file(dbPath)),clock=Services.storage.openDatabase(file(clockPath));
 function fakeChild(cert){
  let onData,onExit,resolve;const ended=new Promise(r=>resolve=r),lease='a'.repeat(64),generation=1;
  const emit=v=>Promise.resolve().then(()=>onData(JSON.stringify(v)+'\n'));
  return {onData:f=>{onData=f;},onExit:f=>{onExit=f;},kill(){},wait:()=>ended,
   async write(line){const msg=JSON.parse(line);
    if(msg.op==='open')emit({id:msg.id,status:'ready',lease,generation,peerDER:cert,fixtureDER:cert});
    else if(msg.op==='ack')emit({id:msg.id,status:'sent'});
    else if(msg.op==='lock'){emit({id:msg.id,status:'closed'});Promise.resolve().then(()=>{onExit();resolve({terminated:true,eof:true,clean:true});});}
    else throw Error('invalid fixture');},
   send(wire){emit({event:'received',lease,generation,peerDER:cert,id:wire.wireId,token:wire.token});}};
 }
 try{
  const prepared=await recv.prepareReceiver(),identity=prepared.own.session.personas.anon.id;
  const certs=[0,1].map(()=>{let raw=crypto.getRandomValues(new Uint8Array(256));let binary='';for(const b of raw)binary+=String.fromCharCode(b);return w.btoa(binary).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');});
  const peers=await Promise.all(certs.map(cert=>send.prepareSyntheticSender(prepared.recipientCard,prepared.recipientDevice,cert)));
  const children=certs.map(fakeChild),pub=peers.map(p=>({card:p.card,intro:p.intro,issuer:p.issuer,device:p.device,wireId:p.wireId}));
  const result=await recv.runExternalMany(store,clock,async i=>children[i],{setTimeout:w.setTimeout.bind(w),clearTimeout:w.clearTimeout.bind(w)},prepared,pub,i=>children[i].send(peers[i]));
  if(!result.twoSenders||!result.oneReceiver||!result.atomicCAS||!result.ownedChildrenClosed)throw Error('setup failed');
  return {identity,peers:pub,sentinels:peers.flatMap(p=>[p.card,p.intro,p.token]),pid:Services.appinfo.processID};
 }finally{store.close();clock.close();}
})();
'''
verify=r'''
const [receiverSource,dbPath,clockPath,identity,peers]=arguments;
return (async()=>{
 const w=Services.wm.getMostRecentWindow('navigator:browser');
 const s=Cu.Sandbox(Services.scriptSecurityManager.getSystemPrincipal(),{wantGlobalProperties:['crypto','TextEncoder','TextDecoder']});
 s.Services=Services;s.setTimeout=w.setTimeout.bind(w);s.clearTimeout=w.clearTimeout.bind(w);s.AbortController=w.AbortController;s.AbortSignal=w.AbortSignal;
 s.atob=w.atob.bind(w);s.btoa=w.btoa.bind(w);s.console=Object.freeze({log(){},info(){},warn(){},error(){},debug(){}});
 const recv=Cu.evalInSandbox(receiverSource+'\nAltTorPersistenceFixture;',s,'1.8','resource://gre/modules/qa-persist-verify.js',1);
 const file=path=>{const f=Components.classes['@mozilla.org/file/local;1'].createInstance(Components.interfaces.nsIFile);f.initWithPath(path);return f;};
 const store=Services.storage.openDatabase(file(dbPath)),clock=Services.storage.openDatabase(file(clockPath));
 try{
  if(!await recv.rejectWrongPassword(store))throw Error('wrong password accepted');
  const result=await recv.verifyReopened(store,clock,identity,peers);
  return {...result,wrongPasswordRejected:true,pid:Services.appinfo.processID};
 }finally{store.close();clock.close();}
})();
'''
phase='initializing'
try:
 base=Path(sys.argv[1]).resolve();assert str(base).startswith('/dev/shm/altnet-gecko-') and base.is_dir()
 with tempfile.TemporaryDirectory(prefix='persistence-',dir=base) as tmp:
  tmp=Path(tmp);db=tmp/'records.sqlite';clock=tmp/'clock.sqlite';p1=tmp/'profile1';p1.mkdir(mode=0o700)
  phase='first-gecko'
  with workspace['session'](p1,executable=sys.argv[2],headless=True,require_tor_status=False) as first:
   first.client.sock.settimeout(180);first.client.call('WebDriver:SetTimeouts',{'script':170000})
   saved=first.script(setup,receiver,sender,str(db),str(clock))
  # The session context calls proc.wait and confirms clean exit before returning.
  try:os.kill(saved['pid'],0)
  except ProcessLookupError:pass
  else:raise RuntimeError('first Gecko still alive')
  if not db.is_file() or not clock.is_file():raise RuntimeError('database missing')
  phase='encrypted-records'
  disk=db.read_bytes()
  if not disk.startswith(b'SQLite format 3\x00') or any(value.encode('utf-8') in disk for value in saved.pop('sentinels')):raise RuntimeError('sensitive record exposed')
  p2=tmp/'profile2';p2.mkdir(mode=0o700)
  phase='second-gecko'
  with workspace['session'](p2,executable=sys.argv[2],headless=True,require_tor_status=False) as second:
   second.client.sock.settimeout(180);second.client.call('WebDriver:SetTimeouts',{'script':170000})
   result=second.script(verify,receiver,str(db),str(clock),saved['identity'],saved['peers'])
  if result.get('pid')==saved['pid'] or not all(result.get(k) is True for k in ('sameIdentity','twoSignedStatements','storedIntrosReadable','sameSyntheticPassword','wrongPasswordRejected')):raise RuntimeError('persistence failed')
  print(json.dumps({'testOnly':True,'sqliteFileFullyEncrypted':False,'sensitiveRecordsEncrypted':True,'tmpfsOnly':True,
   'syntheticIdentities':True,'transportSimulated':True,'firstGeckoExited':True,'secondGeckoExited':True,
   'sameIdentity':True,'twoSignedStatements':True,'storedIntrosReadable':True,'sameSyntheticPassword':True,
   'wrongPasswordRejected':True,'productEnabled':False,'userProfile':False},separators=(',',':')),flush=True)
except Exception:
 print(json.dumps({'testOnly':True,'status':'failed','phase':phase},separators=(',',':')),flush=True);sys.exit(1)
