/* Отдельная проверка порядка: синтетические записи, без IPC и сети Tor. */
import {strict as assert} from 'node:assert';
import {createNativeAckBarrier} from '../browser/tor-browser/native/NativeAckBarrier.experimental.mjs';

const id='c'.repeat(64);
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};
const a=deferred(),close=deferred();let count=0,closes=0,signals=[];
const gate=createNativeAckBarrier({wireId:id,isCurrent:()=>true,
  startWrite:(_id,signal)=>{signals.push(signal);count++;return a.promise;},
  closeConnection:()=>{closes++;return close.promise;}});
const first=gate.send(),firstResult=first.then(()=>false,()=>true);
await assert.rejects(gate.send());
let done=false;const lock=gate.lock().then(()=>{done=true;});
assert.equal(gate.lock(),gate.lock());
assert.equal(signals.length,1);assert.equal(count,1);assert(signals.every(signal=>signal.aborted));
await assert.rejects(gate.send());
await Promise.resolve();assert.equal(closes,1);assert.equal(done,false);
close.resolve();await Promise.resolve();assert.equal(done,false);
a.resolve();await lock;assert.equal(done,true);assert(await firstResult);

const writer=deferred();let rejected=false;
const failing=createNativeAckBarrier({wireId:id,isCurrent:()=>true,startWrite:()=>writer.promise,
  closeConnection:()=>Promise.reject(Error('не подтверждено'))});
const pending=failing.send().then(()=>false,()=>true);
const attempt=failing.lock().then(()=>{throw Error('ложное подтверждение');},()=>{rejected=true;});
await Promise.resolve();await Promise.resolve();assert.equal(rejected,false);
writer.reject(Error('остановлено'));await attempt;assert.equal(rejected,true);assert(await pending);
await assert.rejects(failing.send());await assert.rejects(failing.lock());

let permit=true,called=0;
const stale=createNativeAckBarrier({wireId:id,isCurrent:()=>permit,startWrite:()=>{called++;},closeConnection:()=>{}});
permit=false;await assert.rejects(stale.send());assert.equal(called,0);
await stale.lock();permit=true;await assert.rejects(stale.send());
console.log('PASS: повторная запись закрывает соединение, неуспешная остановка не подтверждается');
