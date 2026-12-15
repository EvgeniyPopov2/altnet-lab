/* Isolated native runtime contract. No product IPC, real dialog, or Tor. */
import {strict as assert} from 'node:assert';
import {DatabaseSync} from 'node:sqlite';
import {runInNewContext} from 'node:vm';
import {createEncryptedTorTable} from '../browser/tor-browser/native/EncryptedTorTable.experimental.mjs';
import {createTorSecretRuntime} from '../browser/tor-browser/native/TorSecretRuntime.experimental.mjs';
const sql=new DatabaseSync(':memory:');
sql.exec('CREATE TABLE account(slot INTEGER PRIMARY KEY,revision INTEGER,vault TEXT,book TEXT);CREATE TABLE secret(slot INTEGER PRIMARY KEY,revision INTEGER,vault TEXT,opaque TEXT);CREATE TABLE anchor(slot INTEGER PRIMARY KEY,counter INTEGER,digest TEXT)');
const db={
  readAccount:()=>sql.prepare('SELECT revision,vault,book FROM account WHERE slot=1').get()??null,
  writeAccount:r=>sql.prepare('INSERT OR REPLACE INTO account VALUES (1,?,?,?)').run(r.revision,r.vault,r.book),
  readSecret:()=>sql.prepare('SELECT revision,vault,opaque FROM secret WHERE slot=1').get()??null,
  writeSecret:r=>sql.prepare('INSERT OR REPLACE INTO secret VALUES (1,?,?,?)').run(r.revision,r.vault,r.opaque),
  readAnchor:()=>sql.prepare('SELECT counter,digest FROM anchor WHERE slot=1').get()??null,
  writeAnchor:r=>sql.prepare('INSERT OR REPLACE INTO anchor VALUES (1,?,?)').run(r.counter,r.digest),
  transaction:f=>{sql.exec('BEGIN IMMEDIATE');try{const result=f();sql.exec('COMMIT');return result;}catch(e){sql.exec('ROLLBACK');throw e;}},
};
const password='synthetic password only';let context={profile:'anon',panic:false},active=new Map(),prompt=async()=>password,stop=async()=>{};
const deferred=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
const table=createEncryptedTorTable({db,verify:async(v,p)=>v==='synthetic-vault'&&p===password?'synthetic-owner':null,stopNetwork:()=>stop()});
const runtime=createTorSecretRuntime({table,currentContext:()=>context,isOwner:(owner,inner)=>active.get(owner)===inner,promptPassword:(...args)=>prompt(...args)});
const a={},b={};active.set(a,11);active.set(b,22);
assert.equal(await runtime.legacyPut(0,{revision:1,vault:'synthetic-vault',book:'sealed'}),true);
prompt=async()=>'wrong password';assert.equal(await runtime.unlock(a,11),false);
prompt=async()=>password;assert.equal(await runtime.unlock(a,11),true);
assert.equal(await runtime.unlock(b,11),false);
{
  for(const state of [{sessionLocked:true,revision:7},{sessionLocked:false},{revision:7},{sessionLocked:0,revision:7}]){
    context={profile:'anon',panic:false,...state};
    assert.equal(await runtime.unlock(a,11),false);
  }
  context={profile:'anon',panic:false,sessionLocked:false,revision:8};
  assert.equal(await runtime.unlock(a,11),true);
  const claim=runtime.claimForNative(a,11);
  context={...context,revision:9};
  assert.throws(claim.check);
  const entered=deferred(),dialog=deferred();
  prompt=()=>{entered.resolve();return dialog.promise;};
  const unlocking=runtime.unlock(a,11);
  await entered.promise;context={...context,revision:10};dialog.resolve(password);
  assert.equal(await unlocking,false);
  prompt=async()=>password;context={profile:'anon',panic:false};
  assert.equal(await runtime.unlock(a,11),true);
}
await runtime.replaceFromNative(a,11,new TextEncoder().encode('test onion secret'));
await assert.rejects(runtime.verifyStoredSecret(a,11));
assert.equal(await runtime.unlock(a,11),true);assert.equal(await runtime.verifyStoredSecret(a,11),true);
await assert.rejects(runtime.verifyStoredSecret(b,22));
{
  const foreign=runInNewContext('new Uint8Array([9,8,7])');
  await runtime.replaceFromNative(a,11,foreign);
  let nativeLease=await table.unlock(password);assert.deepEqual([...await table.read(nativeLease,password)],[9,8,7]);
  assert.equal(await runtime.unlock(a,11),true);
  const fake={[Symbol.toStringTag]:'Uint8Array',buffer:new ArrayBuffer(4),length:4};
  await assert.rejects(runtime.replaceFromNative(a,11,fake));
  if(typeof SharedArrayBuffer!=='undefined'){
    const shared=runInNewContext('new Uint8Array(new SharedArrayBuffer(4))');
    await assert.rejects(runtime.replaceFromNative(a,11,shared));
  }
  const original=new TextEncoder().encode('snapshot before dialog'),expected=new Uint8Array(original);
  const dialog=deferred(),entered=deferred();prompt=()=>{entered.resolve();return dialog.promise;};
  const replacing=runtime.replaceFromNative(a,11,original);await entered.promise;original.fill(0);dialog.resolve(password);
  await replacing;prompt=async()=>password;
  nativeLease=await table.unlock(password);assert.deepEqual(await table.read(nativeLease,password),expected);
  assert.equal(await runtime.unlock(a,11),true);
  if(typeof SharedArrayBuffer!=='undefined'){
    const spoof=new Uint8Array(new SharedArrayBuffer(4));Object.defineProperty(spoof,'buffer',{value:new ArrayBuffer(4)});
    await assert.rejects(runtime.replaceFromNative(a,11,spoof));await assert.rejects(table.store(nativeLease,password,spoof));
  }
  const oversized=new Uint8Array(65537);Object.defineProperty(oversized,'length',{value:1});
  await assert.rejects(runtime.replaceFromNative(a,11,oversized));await assert.rejects(table.store(nativeLease,password,oversized));
}
{
  const pendingStop=deferred(),enteredStop=deferred();stop=()=>{enteredStop.resolve();return pendingStop.promise;};
  const switching=runtime.unlock(b,22);await enteredStop.promise;
  await assert.rejects(runtime.verifyStoredSecret(a,11));pendingStop.resolve();assert.equal(await switching,true);
  stop=async()=>{};await assert.rejects(runtime.verifyStoredSecret(a,11));assert.equal(await runtime.unlock(a,11),true);
}
const old=db.readSecret().opaque;
{
  const pendingStop=deferred(),enteredStop=deferred();stop=()=>{enteredStop.resolve();return pendingStop.promise;};
  const replacing=runtime.replaceFromNative(a,11,new TextEncoder().encode('different synthetic secret'));
  await enteredStop.promise;context={profile:'fast',panic:false};pendingStop.resolve();await assert.rejects(replacing);
  assert.equal(db.readSecret().opaque,old);context={profile:'anon',panic:false};stop=async()=>{};
}
await assert.rejects(runtime.legacyPut(1,{revision:2,vault:'synthetic-vault',book:'new'}));
assert.equal(db.readAccount().revision,1);assert.equal(db.readSecret().opaque,old);
assert.equal(await runtime.unlock(a,11),true);
const pending=deferred();stop=()=>pending.promise;let acknowledged=false;
const locking=runtime.lock().then(()=>{acknowledged=true;});
await Promise.resolve();assert.equal(acknowledged,false);await assert.rejects(runtime.verifyStoredSecret(a,11));
pending.resolve();await locking;assert.equal(acknowledged,true);stop=async()=>{};
assert.equal(await runtime.unlock(a,11),true);context={profile:'fast',panic:false};await runtime.contextChanged();
assert.equal(await runtime.unlock(a,11),false);await assert.rejects(runtime.verifyStoredSecret(a,11));
context={profile:'anon',panic:false};assert.equal(await runtime.unlock(a,11),true);
context={profile:'anon',panic:true};await runtime.contextChanged();assert.equal(await runtime.unlock(a,11),false);
context={profile:'anon',panic:false};
const dialog=deferred(),entered=deferred();prompt=()=>{entered.resolve();return dialog.promise;};
const open=runtime.unlock(a,11);await entered.promise;active.delete(a);await runtime.contextChanged();dialog.resolve(password);
assert.equal(await open,false);prompt=async()=>password;active.set(a,11);
assert.equal(await runtime.unlock(a,11),true);active.set(a,12);await assert.rejects(runtime.verifyStoredSecret(a,11));
await runtime.lock();sql.close();console.log('experimental Tor runtime: owner, lock, profile, panic and password races passed');
