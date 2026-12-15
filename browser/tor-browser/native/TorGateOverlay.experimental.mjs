/* Test-only privileged lifecycle for an isolated Gecko overlay.
 * NEVER install or expose its constructor to content. A test harness supplies
 * a synthetic vault, a test dialog and a test network shutdown callback.
 * The existing product bridge is deliberately unchanged.
 */
import {createEncryptedTorTable} from './EncryptedTorTable.experimental.mjs';
import {createTorSecretRuntime} from './TorSecretRuntime.experimental.mjs';

export function createTestTorGate({storage,isOwner,readContext,applyContext,verify,verifyRecord,verifyTransition,stopNetwork,promptPassword,prepareMerge,inspectIntroStored,clock}) {
  if(!storage||![isOwner,readContext,applyContext,verify,verifyRecord,verifyTransition,stopNetwork,promptPassword].every(f=>typeof f==='function'))throw Error('gate unavailable');
  storage.executeSimpleSQL('CREATE TABLE IF NOT EXISTS tor_secret_qa (slot INTEGER PRIMARY KEY CHECK(slot=1), revision INTEGER NOT NULL, vault TEXT NOT NULL, opaque TEXT NOT NULL)');
  storage.executeSimpleSQL('CREATE TABLE IF NOT EXISTS tor_anchor_qa (slot INTEGER PRIMARY KEY CHECK(slot=1), counter INTEGER NOT NULL, digest TEXT NOT NULL)');
  function get(sql,fields){const stmt=storage.createStatement(sql);try{return stmt.executeStep()?Object.fromEntries(fields.map(name=>[name,stmt.row[name]])):null;}finally{stmt.finalize();}}
  function run(sql,params){const stmt=storage.createStatement(sql);try{for(const [key,value] of Object.entries(params))stmt.params[key]=value;stmt.execute();}finally{stmt.finalize();}}
  const db={
    readAccount:()=>{const row=get('SELECT revision,vault,book,reputation FROM account_v1 WHERE slot=1',['revision','vault','book','reputation']);if(row&&row.reputation===null)delete row.reputation;return row;},
    writeAccount:r=>run('INSERT OR REPLACE INTO account_v1(slot,revision,vault,book,reputation) VALUES(1,:revision,:vault,:book,:reputation)',{...r,reputation:r.reputation??null}),
    readSecret:()=>get('SELECT revision,vault,opaque FROM tor_secret_qa WHERE slot=1',['revision','vault','opaque']),
    writeSecret:r=>run('INSERT OR REPLACE INTO tor_secret_qa(slot,revision,vault,opaque) VALUES(1,:revision,:vault,:opaque)',r),
    readAnchor:()=>get('SELECT counter,digest FROM tor_anchor_qa WHERE slot=1',['counter','digest']),
    writeAnchor:r=>run('INSERT OR REPLACE INTO tor_anchor_qa(slot,counter,digest) VALUES(1,:counter,:digest)',r),
    transaction:fn=>{storage.executeSimpleSQL('BEGIN IMMEDIATE');try{const result=fn();storage.executeSimpleSQL('COMMIT');return result;}catch(e){try{storage.executeSimpleSQL('ROLLBACK');}catch{}throw e;}},
  };
  const table=createEncryptedTorTable({db,verify,stopNetwork});
  const runtime=createTorSecretRuntime({table,isOwner,currentContext:readContext,promptPassword});
  if((prepareMerge!==undefined&&typeof prepareMerge!=='function')||(inspectIntroStored!==undefined&&(typeof inspectIntroStored!=='function'||typeof clock!=='function')))throw Error('gate unavailable');
  let generation=0;const merging=new Set();
  const cancel=()=>{generation++;for(const controller of merging)controller.abort();};
  const ownerValid=(owner,inner)=>isOwner(owner,inner)===true;
  return Object.freeze({
    // Opaque to content: full native CAS snapshot, including encrypted secret
    // and floor, for a connection's pre-commit guard.
    captureNativeState(owner,inner){
      const start=generation;
      if(!ownerValid(owner,inner)||readContext()?.profile!=='anon'||readContext()?.panic!==false||start!==generation)throw Error('locked');
      const result=JSON.stringify([db.readAccount(),db.readSecret(),db.readAnchor()]);
      if(start!==generation)throw Error('locked');return result;
    },
    // Called only by the actual authenticated account IPC owner in the overlay.
    async legacyPut(owner,inner,expected,next){
      cancel();const request=generation;
      const authorize=()=>{if(generation!==request||!ownerValid(owner,inner)||readContext()?.panic!==false||generation!==request)throw Error('invalid owner');};
      if(!Number.isSafeInteger(expected)||expected<0||!next||next.revision!==expected+1||
         typeof next.vault!=='string'||typeof next.book!=='string'||
         (next.reputation!==undefined&&typeof next.reputation!=='string'))throw Error('invalid account');
      const proposed=Object.freeze({revision:next.revision,vault:next.vault,book:next.book,...(next.reputation===undefined?{}:{reputation:next.reputation})});
      authorize();await runtime.lock();authorize();
      const previous=db.readAccount();
      if((previous?.revision??0)!==expected)return false;
      let oldIdentity=null,oldPassword=null;
      if(previous){
        oldPassword=await promptPassword(owner,inner,'old-account');authorize();
        if(typeof oldPassword!=='string')throw Error('invalid account');
        oldIdentity=await verify(previous.vault,oldPassword);authorize();
        if(typeof oldIdentity!=='string'||!oldIdentity||await verifyRecord(previous,oldPassword)!==true)throw Error('invalid account');authorize();
      }
      const newPassword=await promptPassword(owner,inner,'new-account');authorize();
      if(typeof newPassword!=='string')throw Error('invalid account');
      const newIdentity=await verify(proposed.vault,newPassword);authorize();
      if(typeof newIdentity!=='string'||!newIdentity||(previous&&oldIdentity!==newIdentity)||await verifyRecord(proposed,newPassword)!==true)throw Error('invalid account');authorize();
      if(previous&&await verifyTransition(previous,proposed,oldPassword,newPassword)!==true)throw Error('invalid transition');authorize();
      const now=db.readAccount();
      if((now?.revision??0)!==expected||now?.vault!==previous?.vault||now?.book!==previous?.book||now?.reputation!==previous?.reputation)throw Error('account changed');
      const commitGuard=phase=>{
        authorize();const actual=db.readAccount(),wanted=phase==='after'?proposed:previous;
        if((actual?.revision??0)!==(wanted?.revision??0)||actual?.vault!==wanted?.vault||actual?.book!==wanted?.book||actual?.reputation!==wanted?.reputation)throw Error('account changed');
      };
      return runtime.legacyPut(expected,proposed,commitGuard);
    },
    async lock(owner,inner){if(!ownerValid(owner,inner))throw Error('invalid owner');cancel();await runtime.lock();if(!ownerValid(owner,inner))throw Error('invalid owner');},
    async changeContext(owner,inner,next){
      if(!ownerValid(owner,inner)||!next||!['anon','fast'].includes(next.profile)||typeof next.panic!=='boolean')throw Error('invalid context');
      const desired=Object.freeze({profile:next.profile,panic:next.panic});
      cancel();const request=generation;await runtime.contextChanged();
      const guard=()=>{if(generation!==request||!ownerValid(owner,inner)||generation!==request)throw Error('context changed');};
      guard();applyContext(desired,guard);guard(); // native transaction must check guard before COMMIT
    },
    // Native-only: the encrypted blob and current card are read by trusted
    // code; neither the token nor clientAuth is returned to the caller.
    async inspectIntroFromNativeStorage(owner,inner,issuer,device){
      if(!inspectIntroStored||!ownerValid(owner,inner)||typeof issuer!=='string'||typeof device!=='string'||
        !/^[a-f0-9]{64}$/.test(issuer)||!/^[a-f0-9]{64}$/.test(device)||merging.size>=4)throw Error('invalid request');
      const request=generation,controller=new AbortController();merging.add(controller);
      const check=()=>{controller.signal.throwIfAborted();if(request!==generation||!ownerValid(owner,inner)||readContext()?.profile!=='anon'||readContext()?.panic!==false||request!==generation)throw Error('locked');controller.signal.throwIfAborted();};
      try {
        const row=db.readAccount();if(!row)throw Error('account missing');check();
        return await runtime.inspectNativeSecret(owner,inner,async(secret,password)=>{
          const now=clock();if(!Number.isSafeInteger(now)||now<0)throw Error('invalid clock');
          check();const result=await inspectIntroStored(row,password,secret,issuer,device,now,controller.signal);check();
          const current=db.readAccount();
          if(!current||current.revision!==row.revision||current.vault!==row.vault||current.book!==row.book||current.reputation!==row.reputation)throw Error('account changed');
          const names=['issuer','device','recipient','recipientDevice','onion','generation','issued','expires','certificate','senderCardHash','recipientCardHash','signatureHash'];
          if(!result||names.some(name=>!Object.hasOwn(result,name)))throw Error('invalid result');
          const after=clock();if(!Number.isSafeInteger(after)||after<now||after>=result.expires)throw Error('expired');
          return Object.freeze(Object.fromEntries(names.map(name=>[name,result[name]])));
        });
      } finally {controller.abort();merging.delete(controller);}
    },
    // Test harness/native transport only: never expose this method through a
    // page IPC. prepareMerge is fixed at construction, not supplied by content.
    async mergeFromNative(owner,inner,message,connectionGuard=()=>{},preCommitGuard=()=>{}){
      if(!prepareMerge||!ownerValid(owner,inner)||typeof connectionGuard!=='function'||typeof preCommitGuard!=='function'||merging.size>=4)throw Error('gate unavailable');
      if(!message||typeof message!=='object'||Object.keys(message).sort().join(',')!=='device,id,sender,token')throw Error('invalid message');
      const descriptors=Object.getOwnPropertyDescriptors(message),fields=['id','sender','device','token'];
      if(!fields.every(key=>descriptors[key]&&Object.hasOwn(descriptors[key],'value')&&typeof descriptors[key].value==='string'))throw Error('invalid message');
      const received=Object.freeze(Object.fromEntries(fields.map(key=>[key,descriptors[key].value])));
      if(received.id.length!==64||received.sender.length!==64||received.device.length!==64||received.token.length>60000)throw Error('invalid message');
      const request=generation,controller=new AbortController();merging.add(controller);
      const sameRow=(a,b)=>a?.revision===b?.revision&&a?.vault===b?.vault&&a?.book===b?.book&&a?.reputation===b?.reputation;
      const check=()=>{controller.signal.throwIfAborted();if(request!==generation||!ownerValid(owner,inner)||readContext()?.profile!=='anon'||readContext()?.panic!==false)throw Error('locked');connectionGuard();controller.signal.throwIfAborted();if(request!==generation)throw Error('locked');};
      try {
        const claim=runtime.claimForNative(owner,inner),row=db.readAccount();
        const sourceState=JSON.stringify([row,db.readSecret(),db.readAnchor()]);
        check();claim.check();if(!row)throw Error('account missing');
        const password=await promptPassword(owner,inner,'merge');check();claim.check();
        if(typeof password!=='string'||!await verifyRecord(row,password))throw Error('invalid account');check();claim.check();
        const prepared=await prepareMerge(row,password,received,controller.signal);check();claim.check();
        if(!sameRow(row,db.readAccount())||!prepared||!Object.hasOwn(prepared,'next')||prepared.wireId!==received.id)throw Error('account changed');
        if(prepared.next===null){
          if(sourceState!==JSON.stringify([db.readAccount(),db.readSecret(),db.readAnchor()]))throw Error('account changed');
          return {committed:false,wireId:received.id,state:sourceState};
        }
        if(await verifyTransition(row,prepared.next,password,password)!==true)throw Error('invalid transition');check();claim.check();
        const reputationOnly=row.reputation!==undefined&&prepared.next.reputation!==undefined&&
          prepared.next.vault===row.vault&&prepared.next.book===row.book;
        const commitGuard=phase=>{check();if(phase==='before'){preCommitGuard();check();}};
        const committed=reputationOnly
          ? await runtime.commitNativeReputation(owner,inner,claim,row.revision,prepared.next,password,commitGuard)
          : await runtime.commitNativePrepared(owner,inner,claim,row.revision,prepared.next,password,commitGuard);
        if(!committed)throw Error('account changed');check();
        return {committed:true,wireId:received.id,state:typeof committed==='object'?committed.state:null};
      } finally {controller.abort();merging.delete(controller);}
    },
    runtime,
  });
}
