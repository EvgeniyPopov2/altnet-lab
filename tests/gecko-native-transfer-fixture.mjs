/* Privileged synthetic Gecko fixture. Same-device QA only; not product backup. */
import {base64url} from 'jose';
import {createAccount,lockAccount,sealAccountData,sealReputationData} from '../ui/altnet-ui/src/core/identity/account.ts';
import {identifyFullNativeAccount,verifyNativeRecordIntegrity} from '../browser/tor-browser/native/AccountFullVerifier.experimental.ts';
import {createEncryptedTorTable} from '../browser/tor-browser/native/EncryptedTorTable.experimental.mjs';
import {createNativeAccountTransferForQa} from '../ui/altnet-ui/src/core/migration/nativeAccountTransfer.experimental.ts';
import {newTransferKey} from '../ui/altnet-ui/src/core/migration/encryptedTransfer.ts';
const password='synthetic password 42!',text=new TextEncoder(),secretText='private synthetic tor intro';
function adapter(storage){
 for(const name of ['account_v1','tor_secret_qa','tor_anchor_qa'])storage.executeSimpleSQL('CREATE TABLE IF NOT EXISTS '+name+'(slot INTEGER PRIMARY KEY,data TEXT)');
 function read(name){const s=storage.createStatement('SELECT data FROM '+name+' WHERE slot=1');try{return s.executeStep()?JSON.parse(s.row.data):null;}finally{s.finalize();}}
 function write(name,value){const s=storage.createStatement('INSERT INTO '+name+'(slot,data) VALUES(1,:data)');try{s.params.data=JSON.stringify(value);s.execute();}finally{s.finalize();}}
 return {readAccount:()=>read('account_v1'),readSecret:()=>read('tor_secret_qa'),readAnchor:()=>read('tor_anchor_qa'),
  writeAccount:v=>write('account_v1',v),writeSecret:v=>write('tor_secret_qa',v),writeAnchor:v=>write('tor_anchor_qa',v),
  transaction:fn=>{storage.executeSimpleSQL('BEGIN IMMEDIATE');try{const result=fn();storage.executeSimpleSQL('COMMIT');return result;}catch(e){try{storage.executeSimpleSQL('ROLLBACK');}catch{}throw e;}}};
}
const state=db=>JSON.stringify([db.readAccount(),db.readSecret(),db.readAnchor()]);
async function verify(snapshot,pass){
 if(!await verifyNativeRecordIntegrity(snapshot.account,pass))return false;
 const db={readAccount:()=>snapshot.account,readSecret:()=>snapshot.secret,readAnchor:()=>snapshot.anchor,transaction:fn=>fn()};
 const table=createEncryptedTorTable({db,verify:identifyFullNativeAccount,stopNetwork:async()=>{}});
 try{const lease=await table.unlock(pass);if(!lease)return false;const secret=await table.read(lease,pass);secret.fill(0);return true;}catch{return false;}finally{await table.lock();}
}
export async function makeTransfer(storage){
 const source=adapter(storage),account=await createAccount({password,name:'Test',callsign:'Test',deviceName:'QA'});
 const row={revision:1,vault:account.vault,book:await sealAccountData(account.session,JSON.stringify({anon:[],fast:[]})),reputation:await sealReputationData(account.session,JSON.stringify({reputation:{anon:[],fast:[]}}))};
 const identity=account.session.personas.anon.id;lockAccount(account.session);source.writeAccount(row);
 const table=createEncryptedTorTable({db:source,verify:identifyFullNativeAccount,stopNetwork:async()=>{}}),lease=await table.unlock(password),blob=text.encode(secretText);
 try{await table.store(lease,password,blob);}finally{blob.fill(0);await table.lock();}
 const before=state(source),key=newTransferKey(),transfer=createNativeAccountTransferForQa(source,verify,()=>{});
 try{
  let wrong=false;try{await transfer.export('wrong password 42!',key);}catch{wrong=true;}if(!wrong||state(source)!==before)throw Error('wrong password');
  let count=0,cancelled=false;try{await createNativeAccountTransferForQa(source,verify,()=>{if(++count>2)throw Error('revoked');}).export(password,key);}catch{cancelled=true;}
  if(!cancelled||state(source)!==before)throw Error('cancel failed');
  const envelope=await transfer.export(password,key);if(state(source)!==before)throw Error('source changed');
  return {envelope,key:base64url.encode(key),identity};
 }finally{key.fill(0);}
}
export async function importTransfer(sourceStorage,targetStorage,envelope,keyText,expectedIdentity){
 const source=adapter(sourceStorage),target=adapter(targetStorage),before=state(source),key=base64url.decode(keyText);
 const transfer=createNativeAccountTransferForQa(target,verify,()=>{});
 try{
  const damaged=envelope.slice(0,-1)+(envelope.endsWith('A')?'B':'A');
  for(const [data,pass] of [[damaged,password],[envelope,'wrong password 42!']]){
   let rejected=false;try{await transfer.import(data,pass,key);}catch{rejected=true;}
   if(!rejected||state(target)!=='[null,null,null]'||state(source)!==before)throw Error('invalid import');
  }
  let allowed=true;const failing={...target,writeSecret:value=>{target.writeSecret(value);allowed=false;}};let rejected=false;
  try{await createNativeAccountTransferForQa(failing,verify,()=>{if(!allowed)throw Error('revoked');}).import(envelope,password,key);}catch{rejected=true;}
  if(!rejected||state(target)!=='[null,null,null]')throw Error('rollback failed');
  if(!await transfer.import(envelope,password,key)||state(source)!==before||state(target)!==before)throw Error('import failed');
  rejected=false;try{await transfer.import(envelope,password,key);}catch{rejected=true;}
  if(!rejected||state(target)!==before)throw Error('overwrite');
  if(await identifyFullNativeAccount(target.readAccount().vault,password)!==await identifyFullNativeAccount(source.readAccount().vault,password))throw Error('identity mismatch');
  const sessionId=JSON.parse(await identifyFullNativeAccount(target.readAccount().vault,password));
  if(!Array.isArray(sessionId)||sessionId[0]!==expectedIdentity)throw Error('identity mismatch');
  return {wrongPasswordRejected:true,corruptionRejected:true,revocationRolledBack:true,sourceUnchanged:true,noOverwrite:true,atomicImport:true};
 }finally{key.fill(0);}
}
export async function verifyReopen(storage,expectedIdentity){
 const db=adapter(storage),row=db.readAccount();if(!row||!await verifyNativeRecordIntegrity(row,password))throw Error('record missing');
 const ids=JSON.parse(await identifyFullNativeAccount(row.vault,password));if(ids[0]!==expectedIdentity)throw Error('identity mismatch');
 const table=createEncryptedTorTable({db,verify:identifyFullNativeAccount,stopNetwork:async()=>{}});
 const lease=await table.unlock(password);if(!lease)throw Error('unlock failed');let bytes;
 try{bytes=await table.read(lease,password);if(new TextDecoder().decode(bytes)!==secretText)throw Error('secret mismatch');}
 finally{bytes?.fill(0);await table.lock();}
 return {sameIdentity:true,torSecretReadable:true};
}
