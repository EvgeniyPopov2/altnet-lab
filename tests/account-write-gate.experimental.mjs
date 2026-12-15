import { strict as assert } from "node:assert";
import { DatabaseSync } from "node:sqlite";
import { createAccountWriteGate } from "../browser/tor-browser/native/AccountWriteGate.experimental.mjs";

// Real synchronous SQLite through a tiny mozStorage-shaped test adapter.
const raw=new DatabaseSync(":memory:");raw.exec("CREATE TABLE account_v1(slot INTEGER PRIMARY KEY,revision INTEGER NOT NULL,vault TEXT NOT NULL,book TEXT NOT NULL,reputation TEXT)");
let affectedRows=0,onWrite,onCommit;
const db={executeSimpleSQL(sql){if(sql==="COMMIT" && onCommit)onCommit();raw.exec(sql);},get affectedRows(){return affectedRows;},createStatement(sql){
  const params={};return {params,execute(){affectedRows=Number(raw.prepare(sql).run(params).changes);if(onWrite)onWrite();},finalize(){}};
}};
const row=()=>raw.prepare("SELECT * FROM account_v1 WHERE slot=1").get();
const encrypted="a.b.c.d.e",next=revision=>({revision,vault:encrypted,book:encrypted,reputation:encrypted});
const gate=createAccountWriteGate(db),one={},two={};await gate.setContext("anon",false);
let ticket=gate.verifiedUnlock(one,1);assert.equal(gate.run(one,1,ticket,0,next(1)),true);await gate.close();
assert.throws(()=>gate.run(one,1,ticket,1,next(2)));assert.equal(row().revision,1);
ticket=gate.verifiedUnlock(one,1);const other=gate.verifiedUnlock(two,2);await gate.close();
assert.throws(()=>gate.run(one,1,ticket,1,next(2)));assert.throws(()=>gate.run(two,2,other,1,next(2)));assert.equal(row().revision,1);
ticket=gate.verifiedUnlock(one,1);assert.throws(()=>gate.run(two,1,ticket,1,next(2)));assert.throws(()=>gate.run(one,2,ticket,1,next(2)));
await gate.setContext("fast",false);assert.throws(()=>gate.run(one,1,ticket,1,next(2)));await gate.setContext("anon",false);
assert.throws(()=>gate.run(one,1,ticket,1,next(2)));ticket=gate.verifiedUnlock(one,1);await gate.setContext("anon",true);
assert.throws(()=>gate.run(one,1,ticket,1,next(2)));await gate.setContext("anon",false);assert.throws(()=>gate.run(one,1,ticket,1,next(2)));
ticket=gate.verifiedUnlock(one,1);assert.equal(gate.run(one,1,ticket,0,next(1)),false);assert.equal(row().revision,1);
assert.throws(()=>gate.run(one,1,ticket,1,()=>Promise.resolve(true)));assert.equal(row().revision,1);
let pendingDuringWrite;onWrite=()=>{pendingDuringWrite=gate.close();};assert.throws(()=>gate.run(one,1,ticket,1,next(2)));onWrite=undefined;assert.equal(row().revision,1);await pendingDuringWrite;
assert.throws(()=>gate.run(one,1,ticket,1,next(2)));ticket=gate.verifiedUnlock(one,1);
onWrite=()=>{pendingDuringWrite=gate.setContext("fast",false);};assert.throws(()=>gate.run(one,1,ticket,1,next(2)));onWrite=undefined;assert.equal(row().revision,1);await pendingDuringWrite;
assert.throws(()=>gate.run(one,1,ticket,1,next(2)));await gate.setContext("anon",false);ticket=gate.verifiedUnlock(one,1);
assert.equal(gate.run(one,1,ticket,1,next(2)),true);assert.equal(row().revision,2);
// Even if COMMIT re-enters JS before physical commit, lock cannot acknowledge
// until that commit returns. Old tickets are revoked immediately.
let acknowledged=false, pendingClose;
onCommit=()=>{pendingClose=gate.close();pendingClose.then(()=>{acknowledged=true;});assert.equal(acknowledged,false);};
assert.equal(gate.run(one,1,ticket,2,next(3)),true);onCommit=undefined;
assert.equal(row().revision,3);assert.throws(()=>gate.run(one,1,ticket,3,next(4)));
assert.throws(()=>gate.verifiedUnlock(one,1));
assert.equal(acknowledged,false);await pendingClose;assert.equal(acknowledged,true);
raw.close();console.log("experimental SQLite model passed; lock acknowledgement follows reentrant COMMIT");
