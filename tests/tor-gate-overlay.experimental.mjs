/* Test-only overlay backend using Node SQLite through a mozStorage-shaped
 * adapter. This is not a Gecko or production-IPC acceptance test. */
import {strict as assert} from 'node:assert';
import {DatabaseSync} from 'node:sqlite';
import {createTestTorGate} from '../browser/tor-browser/native/TorGateOverlay.experimental.mjs';
const raw=new DatabaseSync(':memory:');
raw.exec('CREATE TABLE account_v1(slot INTEGER PRIMARY KEY,revision INTEGER,vault TEXT,book TEXT,reputation TEXT)');
let failAfterAccountWrite=false;
const storage={
  executeSimpleSQL:sql=>raw.exec(sql),
  createStatement(sql){
    const statement=raw.prepare(sql),params={};let row;
    const bindings=()=>Object.fromEntries(Object.entries(params).map(([k,v])=>[':'+k,v]));
    return {params,execute:()=>{statement.run(bindings());if(failAfterAccountWrite&&sql.startsWith('INSERT OR REPLACE INTO account_v1'))throw Error('injected storage failure');},executeStep:()=>{row=statement.get(bindings());return !!row;},get row(){return row;},finalize(){}};
  },
};
const deferred=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
const owner={},password='synthetic overlay password';let valid=true,context={profile:'anon',panic:false},stop=async()=>{},prompt=async()=>password;
const gate=createTestTorGate({storage,isOwner:(who,inner)=>valid&&who===owner&&inner===11,readContext:()=>context,
  applyContext:next=>{context=next;},verify:async(v,p)=>p!==password?null:v==='synthetic'?'id':v==='other'?'other-id':null,
  verifyRecord:async(row,p)=>p===password&&['sealed','new'].includes(row.book),
  verifyTransition:async(previous,next)=>previous.vault===next.vault,stopNetwork:()=>stop(),promptPassword:()=>prompt()});
// Registration validates the complete new vault before its first commit.
await assert.rejects(gate.legacyPut(owner,11,0,{revision:1,vault:'malformed',book:'sealed'}));
assert.equal(raw.prepare('SELECT revision FROM account_v1').get(),undefined);
failAfterAccountWrite=true;await assert.rejects(gate.legacyPut(owner,11,0,{revision:1,vault:'synthetic',book:'sealed'}));failAfterAccountWrite=false;
assert.equal(raw.prepare('SELECT revision FROM account_v1').get(),undefined);
assert.equal(await gate.legacyPut(owner,11,0,{revision:1,vault:'synthetic',book:'sealed'}),true);
await assert.rejects(gate.legacyPut(owner,11,1,{revision:2,vault:'malformed',book:'new'}));
await assert.rejects(gate.legacyPut(owner,11,1,{revision:2,vault:'other',book:'new'}));
await assert.rejects(gate.legacyPut(owner,11,1,{revision:2,vault:'synthetic',book:'corrupt'}));
prompt=async()=>'wrong';await assert.rejects(gate.legacyPut(owner,11,1,{revision:2,vault:'synthetic',book:'new'}));prompt=async()=>password;
assert.equal(raw.prepare('SELECT revision FROM account_v1').get().revision,1);
{
  const pending=deferred(),entered=deferred();let calls=0;
  stop=()=>{if(++calls===2){entered.resolve();return pending.promise;}return Promise.resolve();};
  const write=gate.legacyPut(owner,11,1,{revision:2,vault:'synthetic',book:'new'});await entered.promise;
  raw.prepare("UPDATE account_v1 SET book='raced' WHERE slot=1").run();pending.resolve();await assert.rejects(write);
  assert.equal(raw.prepare('SELECT revision FROM account_v1').get().revision,1);
  raw.prepare("UPDATE account_v1 SET book='sealed' WHERE slot=1").run();stop=async()=>{};
}
assert.equal(await gate.runtime.unlock(owner,11),true);
await gate.runtime.replaceFromNative(owner,11,new TextEncoder().encode('test key'));
await assert.rejects(gate.legacyPut(owner,11,1,{revision:2,vault:'synthetic',book:'new'}));
assert.equal(raw.prepare('SELECT revision FROM account_v1').get().revision,1);
assert.equal(await gate.runtime.unlock(owner,11),true);
const waiting=deferred(),entered=deferred();stop=()=>{entered.resolve();return waiting.promise;};
const pending=gate.changeContext(owner,11,{profile:'fast',panic:false});await entered.promise;
assert.equal(context.profile,'anon');await assert.rejects(gate.runtime.verifyStoredSecret(owner,11));
waiting.resolve();await pending;assert.equal(context.profile,'fast');stop=async()=>{};
await gate.changeContext(owner,11,{profile:'anon',panic:true});assert.equal(context.panic,true);
await assert.rejects(gate.legacyPut(owner,11,1,{revision:2,vault:'synthetic',book:'new'}));
await gate.changeContext(owner,11,{profile:'anon',panic:false});assert.equal(await gate.runtime.unlock(owner,11),true);
valid=false;await assert.rejects(gate.runtime.verifyStoredSecret(owner,11));valid=true;
await gate.lock(owner,11);raw.close();console.log('test-only native overlay backend: SQLite, owner, lock and context passed');
