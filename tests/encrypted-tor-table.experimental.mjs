import {strict as assert} from 'node:assert';
import {DatabaseSync} from 'node:sqlite';
import {createEncryptedTorTable} from '../browser/tor-browser/native/EncryptedTorTable.experimental.mjs';
const raw=new DatabaseSync(':memory:');
raw.exec('CREATE TABLE account_v1(slot INTEGER PRIMARY KEY,revision INTEGER NOT NULL,vault TEXT NOT NULL,book TEXT NOT NULL); CREATE TABLE tor_secret_v1(slot INTEGER PRIMARY KEY,revision INTEGER NOT NULL,vault TEXT NOT NULL,opaque TEXT NOT NULL); CREATE TABLE tor_anchor_v1(slot INTEGER PRIMARY KEY,counter INTEGER NOT NULL,digest TEXT NOT NULL)');
let failWrite=false,onAccount,onCommit;
const db={
  readAccount:()=>raw.prepare('SELECT revision,vault,book FROM account_v1 WHERE slot=1').get()??null,
  writeAccount:r=>{raw.prepare('INSERT INTO account_v1 VALUES (1,?,?,?) ON CONFLICT(slot) DO UPDATE SET revision=excluded.revision,vault=excluded.vault,book=excluded.book').run(r.revision,r.vault,r.book);if(onAccount)onAccount();},
  readSecret:()=>raw.prepare('SELECT revision,vault,opaque FROM tor_secret_v1 WHERE slot=1').get()??null,
  readAnchor:()=>raw.prepare('SELECT counter,digest FROM tor_anchor_v1 WHERE slot=1').get()??null,
  writeAnchor:r=>raw.prepare('INSERT INTO tor_anchor_v1 VALUES (1,?,?) ON CONFLICT(slot) DO UPDATE SET counter=excluded.counter,digest=excluded.digest').run(r.counter,r.digest),
  writeSecret:r=>{raw.prepare('INSERT INTO tor_secret_v1 VALUES (1,?,?,?) ON CONFLICT(slot) DO UPDATE SET revision=excluded.revision,vault=excluded.vault,opaque=excluded.opaque').run(r.revision,r.vault,r.opaque);if(failWrite)throw Error('injected disk failure');},
  transaction:fn=>{raw.exec('BEGIN IMMEDIATE');try{const result=fn();if(onCommit)onCommit();raw.exec('COMMIT');return result;}catch(e){raw.exec('ROLLBACK');throw e;}},
};
const pass='synthetic password old',nextPass='synthetic password new';
const vaults={'old':{password:pass,id:'same-account'},'updated':{password:pass,id:'same-account'},'changed-password':{password:nextPass,id:'same-account'},'other':{password:pass,id:'another-account'}};
let waitVerify=null,stop=async()=>{};
const deferred=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
const verify=async(v,p)=>{if(waitVerify){waitVerify.enter.resolve();await waitVerify.wait.promise;}return vaults[v]?.password===p?vaults[v].id:null;};
const table=createEncryptedTorTable({db,verify,stopNetwork:()=>stop()});
// A later user lock must cancel an older write still waiting on network stop,
// even when the later stop finishes before the first one.
{
  const first=deferred(),entered=deferred();let calls=0;
  stop=()=>{if(++calls===1){entered.resolve();return first.promise;}return Promise.resolve();};
  const old=table.oldPut(0,{revision:1,vault:'old',book:'book'});
  await entered.promise;await table.lock();first.resolve();
  await assert.rejects(old);assert.equal(db.readAccount(),null);stop=async()=>{};
}
assert.equal(await table.oldPut(0,{revision:1,vault:'old',book:'book'}),true);
assert.equal(await table.unlock('wrong password'),null);
let token=await table.unlock(pass);assert.ok(token);
const secret=new TextEncoder().encode('synthetic onion private key');
await table.store(token,pass,secret);let before=db.readSecret();assert.ok(!before.opaque.includes('synthetic onion private key'));
await assert.rejects(table.read(token,pass));token=await table.unlock(pass);
// Replacing a key cannot commit while the old network is alive. A later
// lock cancels the replacement, and stop failure leaves the blob untouched.
{
  const first=deferred(),entered=deferred();let calls=0;
  stop=()=>{if(++calls===1){entered.resolve();return first.promise;}return Promise.resolve();};
  const replace=table.store(token,pass,new TextEncoder().encode('replacement'));
  await entered.promise;assert.equal(db.readSecret().opaque,before.opaque);
  await table.lock();first.resolve();await assert.rejects(replace);
  assert.equal(db.readSecret().opaque,before.opaque);stop=async()=>{};token=await table.unlock(pass);
  stop=async()=>{throw Error('network alive');};
  await assert.rejects(table.store(token,pass,new TextEncoder().encode('replacement')));
  assert.equal(db.readSecret().opaque,before.opaque);assert.equal(await table.unlock(pass),null);
  stop=async()=>{};await table.lock();token=await table.unlock(pass);
}
assert.deepEqual(await table.read(token,pass),secret);await assert.rejects(table.read(token,'wrong password'));
const next={revision:2,vault:'updated',book:'book2'};
{
  const first=deferred(),entered=deferred();let calls=0;
  stop=()=>{if(++calls===1){entered.resolve();return first.promise;}return Promise.resolve();};
  const old=table.putAndRebind(token,1,next,pass,pass);
  await entered.promise;await table.lock();first.resolve();
  await assert.rejects(old);assert.equal(db.readAccount().revision,1);
  assert.equal(db.readSecret().opaque,before.opaque);stop=async()=>{};
}
await assert.rejects(table.oldPut(1,next));assert.equal(db.readAccount().revision,1);assert.equal(db.readSecret().opaque,before.opaque);
token=await table.unlock(pass);await assert.rejects(table.putAndRebind(token,1,next,'wrong password',pass));
token=await table.unlock(pass);await assert.rejects(table.putAndRebind(token,1,{revision:2,vault:'other',book:'x'},pass,pass));
assert.equal(db.readAccount().revision,1);assert.equal(db.readSecret().opaque,before.opaque);
// Failure after the account UPDATE must roll both writes back.
token=await table.unlock(pass);failWrite=true;await assert.rejects(table.putAndRebind(token,1,next,pass,pass));failWrite=false;
assert.equal(db.readAccount().revision,1);assert.equal(db.readSecret().opaque,before.opaque);
// No account update is acknowledged before the owned network has stopped.
token=await table.unlock(pass);const stopped=deferred();stop=()=>stopped.promise;
let ack=false;const updating=table.putAndRebind(token,1,next,pass,pass).then(x=>{ack=true;return x;});
await Promise.resolve();assert.equal(ack,false);assert.equal(db.readAccount().revision,1);stopped.resolve();assert.equal(await updating,true);stop=async()=>{};
token=await table.unlock(pass);assert.equal(db.readSecret().revision,2);assert.notEqual(db.readSecret().opaque,before.opaque);assert.deepEqual(await table.read(token,pass),secret);
// Password changes atomically re-encrypt both records.
before=db.readSecret();assert.equal(await table.putAndRebind(token,2,{revision:3,vault:'changed-password',book:'book2'},pass,nextPass),true);
token=await table.unlock(nextPass);assert.deepEqual(await table.read(token,nextPass),secret);before=db.readSecret();const oldAnchor=db.readAnchor();
// Replaying only an older blob while keeping the counter anchor is rejected.
await table.store(token,nextPass,secret);token=await table.unlock(nextPass);const latest=db.readSecret(),anchor=db.readAnchor();assert.equal(anchor.counter,4);
raw.prepare('UPDATE tor_secret_v1 SET opaque=?').run(before.opaque);await assert.rejects(table.read(token,nextPass));
// Documented limit: replaying both ciphertext AND its local anchor succeeds,
// even if the account row was not rolled back; a separate trusted anchor is needed.
raw.prepare('UPDATE tor_anchor_v1 SET counter=?,digest=?').run(oldAnchor.counter,oldAnchor.digest);
assert.deepEqual(await table.read(token,nextPass),secret);
raw.prepare('UPDATE tor_anchor_v1 SET counter=?,digest=?').run(anchor.counter,anchor.digest);
raw.prepare('UPDATE tor_secret_v1 SET opaque=?').run(latest.opaque);assert.deepEqual(await table.read(token,nextPass),secret);before=latest;

// Authenticated corruption is rejected without overwriting the account or blob.
let damaged=JSON.parse(before.opaque);damaged.ciphertext=(damaged.ciphertext[0]==='A'?'B':'A')+damaged.ciphertext.slice(1);
raw.prepare('UPDATE tor_secret_v1 SET opaque=?').run(JSON.stringify(damaged));const corrupted=db.readSecret().opaque;
await assert.rejects(table.putAndRebind(token,3,{revision:4,vault:'changed-password',book:'book4'},nextPass,nextPass));
assert.equal(db.readAccount().revision,3);assert.equal(db.readSecret().opaque,corrupted);raw.prepare('UPDATE tor_secret_v1 SET opaque=?').run(before.opaque);

// Lock and both-row races during verification invalidate the atomic update.
for(const mutate of ['lock','account','secret']){
  token=await table.unlock(nextPass);waitVerify={enter:deferred(),wait:deferred()};
  const pending=table.putAndRebind(token,3,{revision:4,vault:'changed-password',book:'book4'},nextPass,nextPass);await waitVerify.enter.promise;
  if(mutate==='lock')await table.lock();if(mutate==='account')raw.prepare("UPDATE account_v1 SET book='raced' WHERE slot=1").run();if(mutate==='secret')raw.prepare("UPDATE tor_secret_v1 SET opaque='raced' WHERE slot=1").run();
  waitVerify.wait.resolve();await assert.rejects(pending);waitVerify=null;
  raw.prepare("UPDATE account_v1 SET book='book2' WHERE slot=1").run();raw.prepare('UPDATE tor_secret_v1 SET opaque=?').run(before.opaque);
  assert.equal(db.readAccount().revision,3);
}
waitVerify={enter:deferred(),wait:deferred()};
const attempts=[table.unlock(nextPass),table.unlock(nextPass),table.unlock(nextPass)];
const attemptsDone=Promise.allSettled(attempts);await waitVerify.enter.promise;waitVerify.wait.resolve();
const unlockResults=await attemptsDone;waitVerify=null;
assert.equal(unlockResults.filter(x=>x.status==='fulfilled').length,2);assert.equal(unlockResults.filter(x=>x.status==='rejected').length,1);
token=await table.unlock(nextPass);const reads=await Promise.allSettled([table.read(token,nextPass),table.read(token,nextPass),table.read(token,nextPass)]);
assert.equal(reads.filter(x=>x.status==='fulfilled').length,2);assert.equal(reads.filter(x=>x.status==='rejected').length,1);
waitVerify={enter:deferred(),wait:deferred()};const inputBytes=new Uint8Array(secret),writeSnapshot=table.store(token,nextPass,inputBytes);
await waitVerify.enter.promise;inputBytes.fill(0);waitVerify.wait.resolve();await writeSnapshot;waitVerify=null;
token=await table.unlock(nextPass);
assert.deepEqual(await table.read(token,nextPass),secret);
if(typeof SharedArrayBuffer!=='undefined')await assert.rejects(table.store(token,nextPass,new Uint8Array(new SharedArrayBuffer(4))));

// The input object is captured before awaiting an asynchronous verifier.
token=await table.unlock(nextPass);waitVerify={enter:deferred(),wait:deferred()};
const mutable={revision:4,vault:'changed-password',book:'snapshot'};
const stableUpdate=table.putAndRebind(token,3,mutable,nextPass,nextPass);await waitVerify.enter.promise;
mutable.vault='other';mutable.book='changed';waitVerify.wait.resolve();assert.equal(await stableUpdate,true);waitVerify=null;
assert.equal(db.readAccount().vault,'changed-password');assert.equal(db.readAccount().book,'snapshot');

// A reentrant lock in a write rolls the entire transaction back.
token=await table.unlock(nextPass);before=db.readSecret();let nested,ackLock=false;
onAccount=()=>{nested=table.lock().then(()=>{ackLock=true;});assert.equal(ackLock,false);};
await assert.rejects(table.putAndRebind(token,4,{revision:5,vault:'changed-password',book:'next'},nextPass,nextPass));onAccount=null;
await nested;assert.equal(db.readAccount().revision,4);assert.equal(db.readSecret().opaque,before.opaque);
// Reentrant lock immediately before actual COMMIT cannot acknowledge early.
token=await table.unlock(nextPass);ackLock=false;
onCommit=()=>{nested=table.lock().then(()=>{ackLock=true;});assert.equal(ackLock,false);};
assert.equal(await table.putAndRebind(token,4,{revision:5,vault:'changed-password',book:'next'},nextPass,nextPass),true);onCommit=null;
await nested;assert.equal(ackLock,true);assert.equal(db.readAccount().revision,5);
// A network stop failure preserves both records and fails closed.
token=await table.unlock(nextPass);before=db.readSecret();stop=async()=>{throw Error('alive');};await assert.rejects(table.putAndRebind(token,5,{revision:6,vault:'other',book:'x'},nextPass,pass));
assert.equal(db.readAccount().revision,5);assert.equal(db.readSecret().opaque,before.opaque);assert.equal(await table.unlock(nextPass),null);
// Recovery/rebind also shuts down owned streams and cannot outlive a lock.
stop=async()=>{};await table.lock();
raw.prepare('UPDATE account_v1 SET revision=6 WHERE slot=1').run();
token=await table.unlock(nextPass);
{
  const first=deferred(),entered=deferred();let calls=0;
  stop=()=>{if(++calls===1){entered.resolve();return first.promise;}return Promise.resolve();};
  const recovering=table.rebind(token,nextPass,nextPass);await entered.promise;
  assert.equal(db.readSecret().opaque,before.opaque);await table.lock();first.resolve();
  await assert.rejects(recovering);assert.equal(db.readSecret().revision,5);
}
stop=async()=>{};token=await table.unlock(nextPass);
assert.equal(await table.rebind(token,nextPass,nextPass),true);
await assert.rejects(table.read(token,nextPass));token=await table.unlock(nextPass);
assert.deepEqual(await table.read(token,nextPass),secret);assert.equal(db.readSecret().revision,6);
// The final representable counter can be read but never incremented. These
// artificial values are confined to the synthetic in-memory SQLite fixture.
{
  const fake='synthetic boundary anchor only';
  const bytes=new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(fake)));
  const hash=btoa(Array.from(bytes,x=>String.fromCharCode(x)).join(''));
  raw.prepare('UPDATE tor_secret_v1 SET opaque=?').run(fake);
  raw.prepare('UPDATE tor_anchor_v1 SET counter=?,digest=?').run(Number.MAX_SAFE_INTEGER-1,hash);
  await table.store(token,nextPass,secret);token=await table.unlock(nextPass);
  assert.equal(db.readAnchor().counter,Number.MAX_SAFE_INTEGER);assert.deepEqual(await table.read(token,nextPass),secret);
  const finalBlob=db.readSecret().opaque;
  await assert.rejects(table.store(token,nextPass,secret));assert.equal(db.readSecret().opaque,finalBlob);
  token=await table.unlock(nextPass);assert.deepEqual(await table.read(token,nextPass),secret);
  await assert.rejects(table.putAndRebind(token,6,{revision:7,vault:'changed-password',book:'next'},nextPass,nextPass));
  assert.equal(db.readAccount().revision,6);assert.equal(db.readSecret().opaque,finalBlob);
  raw.prepare('UPDATE account_v1 SET revision=7 WHERE slot=1').run();
  token=await table.unlock(nextPass);await assert.rejects(table.rebind(token,nextPass,nextPass));
  assert.equal(db.readSecret().revision,6);assert.equal(db.readSecret().opaque,finalBlob);
}
raw.close();console.log('experimental encrypted Tor table: authenticated blob, rollback and races passed');
