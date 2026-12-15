import {describe,it,expect} from 'vitest';
import {DatabaseSync} from 'node:sqlite';
import {createAccount,lockAccount,sealAccountData,sealReputationData} from '../src/core/identity/account.ts';
import {identifyFullNativeAccount,verifyNativeRecordIntegrity} from '../../../browser/tor-browser/native/AccountFullVerifier.experimental.ts';
import {createEncryptedTorTable} from '../../../browser/tor-browser/native/EncryptedTorTable.experimental.mjs';
import {createNativeAccountTransferForQa} from '../src/core/migration/nativeAccountTransfer.experimental.ts';
import {newTransferKey} from '../src/core/migration/encryptedTransfer.ts';
import {base64url} from 'jose';
function database(){
 const raw=new DatabaseSync(':memory:');raw.exec('CREATE TABLE account_v1(slot INTEGER PRIMARY KEY,data TEXT);CREATE TABLE tor_secret_qa(slot INTEGER PRIMARY KEY,data TEXT);CREATE TABLE tor_anchor_qa(slot INTEGER PRIMARY KEY,data TEXT)');
 const read=name=>{const row=raw.prepare(`SELECT data FROM ${name} WHERE slot=1`).get();return row?JSON.parse(row.data):null;};
 const write=(name,v)=>raw.prepare(`INSERT INTO ${name}(slot,data) VALUES(1,?)`).run(JSON.stringify(v));
 return {raw,readAccount:()=>read('account_v1'),readSecret:()=>read('tor_secret_qa'),readAnchor:()=>read('tor_anchor_qa'),
  writeAccount:v=>write('account_v1',v),writeSecret:v=>write('tor_secret_qa',v),writeAnchor:v=>write('tor_anchor_qa',v),
  transaction:fn=>{raw.exec('BEGIN IMMEDIATE');try{const result=fn();raw.exec('COMMIT');return result;}catch(e){raw.exec('ROLLBACK');throw e;}}};
}
async function verify(snapshot,password){
 if(!await verifyNativeRecordIntegrity(snapshot.account,password))return false;
 const db={readAccount:()=>snapshot.account,readSecret:()=>snapshot.secret,readAnchor:()=>snapshot.anchor,transaction:fn=>fn()};
 const table=createEncryptedTorTable({db,verify:identifyFullNativeAccount,stopNetwork:async()=>{}});
 try{const lease=await table.unlock(password);if(!lease)return false;const secret=await table.read(lease,password);secret.fill(0);return true;}catch{return false;}finally{await table.lock();}
}
async function fixture(){
 const pass='synthetic password 42!',account=await createAccount({password:pass,name:'Test',callsign:'Test',deviceName:'QA'}),source=database();
 const row={revision:1,vault:account.vault,book:await sealAccountData(account.session,JSON.stringify({anon:[],fast:[]})),reputation:await sealReputationData(account.session,JSON.stringify({reputation:{anon:[],fast:[]}}))};
 source.writeAccount(row);lockAccount(account.session);
 const table=createEncryptedTorTable({db:source,verify:identifyFullNativeAccount,stopNetwork:async()=>{}}),lease=await table.unlock(pass);
 await table.store(lease,pass,new TextEncoder().encode('private synthetic tor intro'));await table.lock();
 return {source,pass};
}
const state=db=>JSON.stringify([db.readAccount(),db.readSecret(),db.readAnchor()]);
describe('Synthetic native account + Tor transfer',()=>{
 it('authenticates, exports and atomically restores without overwriting',async()=>{
  const {source,pass}=await fixture(),target=database(),key=newTransferKey(),before=state(source),src=createNativeAccountTransferForQa(source,verify,()=>{}),dst=createNativeAccountTransferForQa(target,verify,()=>{});
  try{
   await expect(src.export('wrong password 42!',key)).rejects.toThrow();expect(state(source)).toBe(before);
   const envelope=await src.export(pass,key);expect(envelope).not.toContain('private synthetic tor intro');
   const alphabet='ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_',parts=envelope.split('.');
   const tag=parts[4],noncanonical=tag.slice(0,-1)+alphabet[alphabet.indexOf(tag.at(-1))^1];
   expect(base64url.decode(noncanonical)).toEqual(base64url.decode(tag));
   const alternate=[...parts.slice(0,4),noncanonical].join('.');
   await expect(dst.import(alternate,pass,key)).rejects.toThrow();expect(state(target)).toBe('[null,null,null]');
   const damaged=envelope.slice(0,-1)+(envelope.endsWith('A')?'B':'A');await expect(dst.import(damaged,pass,key)).rejects.toThrow();expect(state(target)).toBe('[null,null,null]');
   await expect(dst.import(envelope,'wrong password 42!',key)).rejects.toThrow();expect(state(target)).toBe('[null,null,null]');
   expect(await dst.import(envelope,pass,key)).toBe(true);expect(state(target)).toBe(before);
   await expect(dst.import(envelope,pass,key)).rejects.toThrow();expect(state(target)).toBe(before);expect(state(source)).toBe(before);
  }finally{key.fill(0);source.raw.close();target.raw.close();}
 },30000);
 it('refuses export if the source changes while authentication waits',async()=>{
  const {source,pass}=await fixture(),key=newTransferKey();let release,entered;
  const hold=new Promise(r=>{release=r;}),started=new Promise(r=>{entered=r;});
  const delayed=async(value,password)=>{entered();await hold;return verify(value,password);};
  try{const task=createNativeAccountTransferForQa(source,delayed,()=>{}).export(pass,key);await started;
   const changed={...source.readAccount(),reputation:'synthetic-concurrent-change'};
   source.raw.prepare('UPDATE account_v1 SET data=? WHERE slot=1').run(JSON.stringify(changed));release();
   await expect(task).rejects.toThrow();expect(source.readAccount().reputation).toBe('synthetic-concurrent-change');
  }finally{key.fill(0);source.raw.close();}
 },30000);
 it('rolls back if native authority is revoked during import',async()=>{
  const {source,pass}=await fixture(),target=database(),key=newTransferKey();let allowed=true;
  try{const envelope=await createNativeAccountTransferForQa(source,verify,()=>{}).export(pass,key);
   const db={...target,writeSecret:value=>{target.writeSecret(value);allowed=false;}};
   await expect(createNativeAccountTransferForQa(db,verify,()=>{if(!allowed)throw Error('locked');}).import(envelope,pass,key)).rejects.toThrow();
   expect(state(target)).toBe('[null,null,null]');
  }finally{key.fill(0);source.raw.close();target.raw.close();}
 },30000);
 it('rolls back all rows when writing the destination fails',async()=>{
  const {source,pass}=await fixture(),target=database(),key=newTransferKey(),original=state(source);
  try{
   const envelope=await createNativeAccountTransferForQa(source,verify,()=>{}).export(pass,key);
   const fail={...target,writeSecret:()=>{throw Error('synthetic disk failure');}};
   await expect(createNativeAccountTransferForQa(fail,verify,()=>{}).import(envelope,pass,key)).rejects.toThrow();
   expect(state(target)).toBe('[null,null,null]');expect(state(source)).toBe(original);
  }finally{key.fill(0);source.raw.close();target.raw.close();}
 },30000);
});
