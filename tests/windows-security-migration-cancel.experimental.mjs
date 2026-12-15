/* Синтетическая модель отмены переноса: не подключена к продукту, DOM или Tor. */
import assert from 'node:assert/strict';
import {DatabaseSync} from 'node:sqlite';

const sql=new DatabaseSync(':memory:');
sql.exec('CREATE TABLE state(slot INTEGER PRIMARY KEY,revision INTEGER NOT NULL,profile TEXT NOT NULL,panic INTEGER NOT NULL,migrated INTEGER NOT NULL)');
const legacy=Object.freeze({profile:'fast',panic:'1'});
const defer=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
let reentrantAbort=()=>{};
async function syntheticMigration(values,signal,stop){
  signal.throwIfAborted();
  // До окончания проверки и переноса нет разрешённого сетевого состояния.
  const profile=values.profile,panic=values.panic;
  if(!['anon','fast'].includes(profile)||!['0','1'].includes(panic))throw Error('invalid legacy state');
  await stop();signal.throwIfAborted();
  sql.exec('BEGIN IMMEDIATE');
  try {
    signal.throwIfAborted();
    sql.prepare('INSERT INTO state VALUES(1,1,?,?,1)').run(profile,panic==='1'?1:0);
    reentrantAbort();signal.throwIfAborted();
    sql.exec('COMMIT');
  }catch(e){sql.exec('ROLLBACK');throw e;}
  return {profile,panic:panic==='1'};
}
const waiting=defer(),entered=defer(),first=new AbortController();
const pending=syntheticMigration(legacy,first.signal,()=>{entered.resolve();return waiting.promise;});
await entered.promise;first.abort();waiting.resolve();await assert.rejects(pending);
assert.equal(sql.prepare('SELECT * FROM state').get(),undefined);
assert.deepEqual(legacy,{profile:'fast',panic:'1'});

const second=new AbortController();reentrantAbort=()=>second.abort();
await assert.rejects(syntheticMigration(legacy,second.signal,async()=>{}));
assert.equal(sql.prepare('SELECT * FROM state').get(),undefined);
assert.deepEqual(legacy,{profile:'fast',panic:'1'});

reentrantAbort=()=>{};
assert.deepEqual(await syntheticMigration(legacy,new AbortController().signal,async()=>{}),{profile:'fast',panic:true});
assert.deepEqual({...sql.prepare('SELECT revision,profile,panic,migrated FROM state').get()},
  {revision:1,profile:'fast',panic:1,migrated:1});
assert.deepEqual(legacy,{profile:'fast',panic:'1'});
sql.close();console.log('synthetic Windows settings migration cancellation: rollback and legacy preservation passed');
