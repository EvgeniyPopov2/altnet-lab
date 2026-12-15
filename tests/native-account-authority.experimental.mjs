import {strict as assert} from 'node:assert';
import {DatabaseSync} from 'node:sqlite';
import {createAccountWriteGate} from '../browser/tor-browser/native/AccountWriteGate.experimental.mjs';
import {createNativeAccountAuthority} from '../browser/tor-browser/native/NativeAccountAuthority.experimental.mjs';
import {createExperimentalAccountBridge} from '../browser/tor-browser/native/AccountBridgeAdapter.experimental.mjs';

const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};
const db=new DatabaseSync(':memory:');
db.exec('CREATE TABLE account_v1(slot INTEGER PRIMARY KEY,revision INTEGER NOT NULL,vault TEXT NOT NULL,book TEXT NOT NULL,reputation TEXT)');
let affectedRows=0,onCommit;
const adapter={executeSimpleSQL(sql){if(sql==='COMMIT' && onCommit)onCommit();db.exec(sql);},get affectedRows(){return affectedRows;},createStatement(sql){const params={};return {params,execute(){affectedRows=Number(db.prepare(sql).run(params).changes);},finalize(){}};}};
const row=()=>db.prepare('SELECT * FROM account_v1 WHERE slot=1').get();
const value='a.b.c.d.e',next=revision=>({revision,vault:value,book:value});
db.prepare('INSERT INTO account_v1 VALUES (1,1,?,?,NULL)').run(value,value);
const gate=createAccountWriteGate(adapter),one={},two={},owners=new Map([[one,1],[two,2]]);
let verify=async(vault,password)=>vault===value && password==='correct',stop=async()=>{};
const auth=createNativeAccountAuthority({gate,read:row,verify:(...args)=>verify(...args),isOwner:(owner,inner)=>owners.get(owner)===inner,stopNetwork:()=>stop()});
await auth.setContext('anon',false);
assert.equal(await auth.unlock(one,1,'wrong'),null);
assert.equal(await auth.unlock(two,1,'correct'),null);
let ticket=await auth.unlock(one,1,'correct');assert.ok(ticket);
assert.throws(()=>auth.write(two,2,ticket,1,next(2)));
assert.throws(()=>auth.write(one,2,ticket,1,next(2)));
assert.equal(auth.write(one,1,ticket,1,next(2)),true);
const other=await auth.unlock(two,2,'correct');assert.ok(other);
await auth.lock();assert.throws(()=>auth.write(one,1,ticket,2,next(3)));assert.throws(()=>auth.write(two,2,other,2,next(3)));

// Every post-verification condition is checked again after the asynchronous password operation.
for(const mutation of ['lock','revision','vault','owner','panic','profile']){
  await auth.setContext('anon',false);
  const wait=deferred();verify=()=>wait.promise;
  const attempt=auth.unlock(one,1,'correct');
  if(mutation==='lock')await auth.lock();
  if(mutation==='revision')db.prepare('UPDATE account_v1 SET revision=revision+1').run();
  if(mutation==='vault')db.prepare("UPDATE account_v1 SET vault='z.b.c.d.e'").run();
  if(mutation==='owner')owners.delete(one);
  if(mutation==='panic')await auth.setContext('anon',true);
  if(mutation==='profile')await auth.setContext('fast',false);
  wait.resolve(true);assert.equal(await attempt,null,mutation);
  owners.set(one,1);db.prepare('UPDATE account_v1 SET vault=?').run(value);
}
await auth.setContext('anon',false);verify=async(v,p)=>v===value && p==='correct';
ticket=await auth.unlock(one,1,'correct');assert.ok(ticket);

// A lock cannot acknowledge or permit unlocking while network teardown is pending,
// including when the storage side fails immediately.
const network=deferred();stop=()=>network.promise;
let settled=false;const locking=auth.lock().finally(()=>{settled=true;});
await Promise.resolve();assert.equal(settled,false);assert.equal(await auth.unlock(one,1,'correct'),null);
assert.throws(()=>auth.write(one,1,ticket,row().revision,next(row().revision+1)));
network.resolve();await locking;assert.equal(settled,true);
stop=async()=>{throw Error('network still running');};
await assert.rejects(auth.lock());assert.equal(await auth.unlock(one,1,'correct'),null);
stop=async()=>{};await auth.lock();ticket=await auth.unlock(one,1,'correct');assert.ok(ticket);

// A nested lock during COMMIT cannot acknowledge before the active write returns.
let nested,ack=false;
onCommit=()=>{nested=auth.lock().then(()=>{ack=true;});assert.equal(ack,false);};
const revision=row().revision;assert.equal(auth.write(one,1,ticket,revision,next(revision+1)),true);onCommit=undefined;
assert.equal(ack,false);assert.equal(await auth.unlock(one,1,'correct'),null);await nested;assert.equal(ack,true);
assert.throws(()=>auth.write(one,1,ticket,revision+1,next(revision+2)));
const detachedLock=auth.lock;await detachedLock();

// Failure on either side cannot make a lock complete before the other side.
const delayedStop=deferred();let closeSettled=false;
const failingGate={setContext:()=>Promise.resolve(),close:()=>{throw Error('gate failure');}};
const failing=createNativeAccountAuthority({gate:failingGate,read:row,verify:async()=>true,isOwner:()=>true,stopNetwork:()=>delayedStop.promise});
const badLock=failing.lock().finally(()=>{closeSettled=true;});
await Promise.resolve();assert.equal(closeSettled,false);assert.equal(await failing.unlock(one,1,'correct'),null);
delayedStop.resolve();await assert.rejects(badLock);assert.equal(closeSettled,true);

// Unexpected owner-check exceptions after issuing a ticket trigger revocation.
let checks=0,revocations=0;
const stubGate={setContext:()=>Promise.resolve(),verifiedUnlock:()=>{checks=100;return 'ticket';},close:()=>{revocations++;return Promise.resolve();}};
const exceptional=createNativeAccountAuthority({gate:stubGate,read:row,verify:async()=>true,isOwner:()=>{if(checks===100)throw Error('owner vanished');checks++;return true;},stopNetwork:async()=>{}});
await exceptional.setContext('anon',false);assert.equal(await exceptional.unlock(one,1,'correct'),null);assert.equal(revocations,1);

// Test both existing account-message shapes; credentials never come from the request.
let prompt=async()=> 'correct';
const bridge=createExperimentalAccountBridge({authority:auth,read:row,promptPassword:()=>prompt(),isOwner:(owner,inner)=>owners.get(owner)===inner});
await bridge.context('anon',false);const rev=row().revision;
assert.throws(()=>bridge.windows(one,1,{op:'put',expected:rev,next:next(rev+1)}));
assert.throws(()=>bridge.windows(one,2,{op:'read'}));
assert.throws(()=>bridge.linux(one,1,[{op:'put',key:'current',value:{expected:rev,next:next(rev+1)}}]));
assert.equal(await bridge.unlock(one,1),true);
assert.equal(bridge.windows(one,1,{op:'put',expected:rev,next:next(rev+1)}),true);
assert.deepEqual(bridge.linux(one,1,[{op:'put',key:'current',value:{expected:rev,next:next(rev+1)}}]),[false]);
assert.throws(()=>bridge.windows(two,2,{op:'put',expected:rev+1,next:next(rev+2)}));
await bridge.pagehide();assert.throws(()=>bridge.windows(one,1,{op:'put',expected:rev+1,next:next(rev+2)}));
const dialog=deferred();prompt=()=>dialog.promise;
const openDialog=bridge.unlock(one,1);await bridge.pagehide();dialog.resolve('correct');assert.equal(await openDialog,false);
prompt=async()=> 'correct';assert.equal(await bridge.unlock(one,1),true);
await bridge.context('anon',true);assert.throws(()=>bridge.linux(one,1,[{op:'put',key:'current',value:{expected:rev+1,next:next(rev+2)}}]));
db.close();console.log('experimental native authority: owner, stale vault and lock races passed');
