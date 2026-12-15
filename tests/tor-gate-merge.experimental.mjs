/* Test-only native CAS and cancellation. The incoming merge callback below is
 * synthetic: this does not test Tor, product IPC or reputation signatures. */
import {strict as assert} from 'node:assert';
import {DatabaseSync} from 'node:sqlite';
import {createTestTorGate} from '../browser/tor-browser/native/TorGateOverlay.experimental.mjs';
const raw=new DatabaseSync(':memory:');
raw.exec('CREATE TABLE account_v1(slot INTEGER PRIMARY KEY,revision INTEGER,vault TEXT,book TEXT,reputation TEXT)');
const storage={executeSimpleSQL:sql=>raw.exec(sql),createStatement(sql){const stmt=raw.prepare(sql),params={};let row;
  const bindings=()=>Object.fromEntries(Object.entries(params).map(([k,v])=>[':'+k,v]));
  return {params,execute:()=>stmt.run(bindings()),executeStep:()=>{row=stmt.get(bindings());return !!row;},get row(){return row;},finalize(){}};}};
const deferred=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
const owner={},password='synthetic overlay password';let context={profile:'anon',panic:false},hold=null,stop=async()=>{};
const gate=createTestTorGate({storage,isOwner:(who,inner)=>who===owner&&inner===11,readContext:()=>context,applyContext:value=>{context=value;},
  verify:async(v,p)=>v==='synthetic'&&p===password?'id':null,verifyRecord:async(row,p)=>p===password&&['sealed','updated'].includes(row.book),
  verifyTransition:async(a,b)=>a.vault===b.vault&&b.revision===a.revision+1,
  promptPassword:async()=>password,stopNetwork:()=>stop(),
  prepareMerge:async(row,_password,message,signal)=>{if(hold){hold.enter.resolve();await hold.release.promise;}signal.throwIfAborted();
    return {wireId:message.id,next:message.token==='duplicate'?null:{...row,revision:row.revision+1,book:'updated'}};}});
const message=token=>({id:'a'.repeat(64),sender:'b'.repeat(64),device:'c'.repeat(64),token});
await gate.legacyPut(owner,11,0,{revision:1,vault:'synthetic',book:'sealed'});
assert.equal(await gate.runtime.unlock(owner,11),true);await gate.runtime.replaceFromNative(owner,11,new TextEncoder().encode('test key'));
assert.equal(await gate.runtime.unlock(owner,11),true);
const before=raw.prepare('SELECT opaque FROM tor_secret_qa').get().opaque;
hold={enter:deferred(),release:deferred()};
const incoming=gate.mergeFromNative(owner,11,message('incoming'));await hold.enter.promise;await gate.lock(owner,11);hold.release.resolve();
await assert.rejects(incoming);hold=null;assert.equal(raw.prepare('SELECT revision FROM account_v1').get().revision,1);
assert.equal(raw.prepare('SELECT opaque FROM tor_secret_qa').get().opaque,before);
assert.equal(await gate.runtime.unlock(owner,11),true);
const mutable=message('incoming');hold={enter:deferred(),release:deferred()};
const stable=gate.mergeFromNative(owner,11,mutable);await hold.enter.promise;mutable.token='duplicate';hold.release.resolve();
assert.equal((await stable).committed,true);hold=null;
assert.equal(raw.prepare('SELECT revision FROM account_v1').get().revision,2);
assert.equal(await gate.runtime.unlock(owner,11),true);assert.equal(await gate.runtime.verifyStoredSecret(owner,11),true);
const getter=message('incoming');Object.defineProperty(getter,'token',{get(){throw Error('must not run');},enumerable:true});
await assert.rejects(gate.mergeFromNative(owner,11,getter));
assert.equal((await gate.mergeFromNative(owner,11,message('duplicate'))).committed,false);
const saved=raw.prepare('SELECT opaque FROM tor_secret_qa').get().opaque;stop=async()=>{throw Error('network alive');};
await assert.rejects(gate.mergeFromNative(owner,11,message('incoming')));
assert.equal(raw.prepare('SELECT revision FROM account_v1').get().revision,2);
assert.equal(raw.prepare('SELECT opaque FROM tor_secret_qa').get().opaque,saved);
stop=async()=>{};await gate.lock(owner,11);raw.close();console.log('test-only native merge: CAS, cancellation and rollback passed');
