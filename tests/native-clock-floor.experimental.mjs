/* Persistent synthetic clock floor; full database rollback remains possible. */
import {strict as assert} from 'node:assert';
import {DatabaseSync} from 'node:sqlite';
import {createTestNativeClockFloor} from '../browser/tor-browser/native/NativeClockFloor.experimental.mjs';
const raw=new DatabaseSync(':memory:');let affected=0,current=100;
const storage={executeSimpleSQL:sql=>raw.exec(sql),get affectedRows(){return affected;},createStatement(sql){
  const stmt=raw.prepare(sql),params={};return {params,execute(){affected=Number(stmt.run({':floor':params.floor}).changes);},finalize(){}};}};
let floor=createTestNativeClockFloor({storage,clock:()=>current});
assert.equal(floor.now(),100);current=120;assert.equal(floor.now(),120);current=119;assert.throws(()=>floor.now());
// Recreating the owner against the same DB does not reset the floor.
floor=createTestNativeClockFloor({storage,clock:()=>current});assert.throws(()=>floor.now());current=120;assert.equal(floor.now(),120);
// The floor uses a separate database: an account transaction rollback cannot
// erase a later time that was already observed by the native owner.
const account=new DatabaseSync(':memory:');account.exec('BEGIN IMMEDIATE');current=130;assert.equal(floor.now(),130);account.exec('ROLLBACK');
current=129;assert.throws(()=>floor.now());account.close();
raw.close();console.log('experimental native clock floor: rollback rejected across owner restart');
