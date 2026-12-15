import {strict as assert} from 'node:assert';
import {DatabaseSync} from 'node:sqlite';
import {createTorSecretTable} from '../browser/tor-browser/native/TorSecretTable.experimental.mjs';

const raw=new DatabaseSync(':memory:');
raw.exec('CREATE TABLE account_v1(slot INTEGER PRIMARY KEY,revision INTEGER NOT NULL,vault TEXT NOT NULL,book TEXT NOT NULL); CREATE TABLE tor_secret_v1(slot INTEGER PRIMARY KEY,revision INTEGER NOT NULL,vault TEXT NOT NULL,opaque TEXT NOT NULL)');
const db={
  readAccount:()=>raw.prepare('SELECT revision,vault,book FROM account_v1 WHERE slot=1').get()??null,
  writeAccount:r=>raw.prepare('INSERT INTO account_v1 VALUES (1,?,?,?) ON CONFLICT(slot) DO UPDATE SET revision=excluded.revision,vault=excluded.vault,book=excluded.book').run(r.revision,r.vault,r.book),
  readSecret:()=>raw.prepare('SELECT revision,vault,opaque FROM tor_secret_v1 WHERE slot=1').get()??null,
  writeSecret:r=>raw.prepare('INSERT INTO tor_secret_v1 VALUES (1,?,?,?) ON CONFLICT(slot) DO UPDATE SET revision=excluded.revision,vault=excluded.vault,opaque=excluded.opaque').run(r.revision,r.vault,r.opaque),
  transaction:fn=>{raw.exec('BEGIN IMMEDIATE');try{const result=fn();raw.exec('COMMIT');return result;}catch(e){raw.exec('ROLLBACK');throw e;}},
};
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};
let stop=async()=>{}, verify=async(v,p)=>v==='synthetic-vault' && p==='test';
const table=createTorSecretTable({db,verify:(...args)=>verify(...args),stopNetwork:()=>stop()});
assert.equal(table.read(),null);
assert.equal(await table.oldPut(0,{revision:1,vault:'synthetic-vault',book:'book'}),true);
assert.equal(table.read().revision,1);assert.equal(await table.unlock('wrong'),null);
let token=await table.unlock('test');assert.ok(token);assert.equal(table.readSecret(token),null);
table.saveSecret(token,'synthetic-sealed');assert.equal(table.readSecret(token),'synthetic-sealed');

// Old client writes cannot be acknowledged until the live network is stopped.
const delayed=deferred();stop=()=>delayed.promise;
let acknowledged=false;const put=table.oldPut(1,{revision:2,vault:'synthetic-vault',book:'new-book'}).then(x=>{acknowledged=true;return x;});
await Promise.resolve();assert.equal(acknowledged,false);assert.equal(table.read().revision,1);
assert.throws(()=>table.readSecret(token));assert.equal(await table.unlock('test'),null);
delayed.resolve();assert.equal(await put,true);assert.equal(table.read().revision,2);
assert.equal(db.readSecret().opaque,'synthetic-sealed'); // no data deletion
stop=async()=>{};token=await table.unlock('test');assert.equal(table.readSecret(token),null); // old revision cannot be consumed
assert.equal(await table.oldPut(1,{revision:2,vault:'synthetic-vault',book:'conflict'}),false);
assert.equal(table.read().book,'new-book');

// A failed stop never mutates the account and denies future leases until a successful retry.
stop=async()=>{throw Error('still alive');};await assert.rejects(table.oldPut(2,{revision:3,vault:'synthetic-vault',book:'b'}));
assert.equal(table.read().revision,2);assert.equal(await table.unlock('test'),null);
stop=async()=>{};await table.lock();token=await table.unlock('test');assert.ok(token);

// A legacy bypass is detectable at the next operation, but cannot stop an
// already running network: product integration must remove every bypass.
raw.prepare("UPDATE account_v1 SET vault='changed' WHERE slot=1").run();
assert.throws(()=>table.readSecret(token));assert.throws(()=>table.saveSecret(token,'overwrite'));
assert.equal(db.readSecret().opaque,'synthetic-sealed');
raw.close();console.log('experimental separate Tor table: CAS, invalidation and preservation passed');
