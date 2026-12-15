/* Isolated ordering model. No real Tor, Gecko IPC, or socket. */
import {strict as assert} from 'node:assert';
import {createNativeAckBarrier} from '../browser/tor-browser/native/NativeAckBarrier.experimental.mjs';
const id='a'.repeat(64),deferred=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
let sent=0,closed=0,current=true;
const make=overrides=>createNativeAckBarrier({wireId:id,isCurrent:()=>current,startWrite:async()=>{sent++;},closeConnection:async()=>{closed++;},...overrides});
// Lock after commit, before sending: no write can start.
let barrier=make();await barrier.lock();await assert.rejects(barrier.send());assert.equal(sent,0);assert.equal(closed,1);
// Lock during write revokes the permit immediately, closes the connection and
// waits for the writer to settle; a cancelled write never reports success.
const writing=deferred(),started=deferred();let receivedSignal;
barrier=make({startWrite:(_id,signal)=>{sent++;receivedSignal=signal;started.resolve();return writing.promise;}});
const inFlight=barrier.send();await started.promise;let acknowledged=false;
const lock=barrier.lock().then(()=>{acknowledged=true;});assert.equal(receivedSignal.aborted,true);
await Promise.resolve();assert.equal(acknowledged,false);writing.resolve();await assert.rejects(inFlight);await lock;assert.equal(acknowledged,true);
// A synchronous reentrant lock in startWrite sees the already-registered write.
const nestedWrite=deferred();let nestedLock,nestedAck=false;
barrier=make({startWrite:()=>{nestedLock=barrier.lock().then(()=>{nestedAck=true;});return nestedWrite.promise;}});
const nestedSend=barrier.send();await Promise.resolve();assert.equal(nestedAck,false);nestedWrite.resolve();
await assert.rejects(nestedSend);await nestedLock;assert.equal(nestedAck,true);
// Failed shutdown stays closed and must not acknowledge the lock.
barrier=make({closeConnection:async()=>{throw Error('still alive');}});
await assert.rejects(barrier.lock());await assert.rejects(barrier.send());
// A changed owner or previously closed connection cannot initiate a write.
current=false;barrier=make();await assert.rejects(barrier.send());current=true;
// One wire id gets only one send attempt per connection; a partial write
// forces close, and retry belongs to a fresh connection and a fresh barrier.
let attempts=0;
barrier=make({startWrite:async()=>{attempts++;throw Error('partial frame');}});
await assert.rejects(barrier.send());await barrier.lock();await assert.rejects(barrier.send());assert.equal(attempts,1);
barrier=make({startWrite:async()=>{attempts++;}});assert.equal(await barrier.send(),true);
await assert.rejects(barrier.send());await barrier.lock();assert.equal(attempts,2);
console.log('experimental native ACK barrier: lock, cancellation and writer ordering passed');
