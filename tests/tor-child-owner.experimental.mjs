/* Async launch race test with real owned child and synthetic socketpair. */
import {strict as assert} from 'node:assert';
import {spawn} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {createTestTorChildOwner} from '../browser/tor-browser/native/TorChildOwner.experimental.mjs';
const script=fileURLToPath(new URL('./tor-ack-child.experimental.py',import.meta.url));
const executable=process.platform==='win32'?'python':'python3';
const deferred=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
function spawnOwned(){
  const proc=spawn(executable,['-I','-B',script],{stdio:['pipe','pipe','pipe'],windowsHide:true});
  proc.stdout.setEncoding('utf8');proc.stderr.resume();proc.stdin.on('error',()=>{});
  let done=false,exitListener=()=>{};
  const exited=new Promise(resolve=>proc.once('close',(code,signal)=>{done=true;exitListener();resolve({terminated:true,eof:true,clean:code===0&&signal===null});}));
  return {write:line=>new Promise((resolve,reject)=>proc.stdin.write(line,error=>error?reject(error):resolve())),
    onData:fn=>proc.stdout.on('data',fn),onExit:fn=>{exitListener=fn;if(done)fn();},kill:()=>proc.kill(),
    wait:ms=>Promise.race([exited,new Promise((_,reject)=>setTimeout(()=>reject(Error('wait timed out')),ms))]),exited:()=>done};
}
// Lock before open never starts a child.
{
  let starts=0;const owner=createTestTorChildOwner({openOwned:()=>{starts++;return spawnOwned();}});
  assert.equal(await owner.lock(),true);await assert.rejects(owner.open());assert.equal(starts,0);
}
{
  let starts=0;const owner=createTestTorChildOwner({openOwned:()=>{starts++;return spawnOwned();}});
  const opening=owner.open(),cancelled=opening.then(()=>false,()=>true),locking=owner.lock();
  assert.equal(await locking,true);assert.equal(await cancelled,true);assert.equal(starts,0);
}
// A child already starting but whose handle arrives late is killed and reaped
// before lock succeeds; open itself must never report success.
{
  const child=spawnOwned(),ready=deferred(),owner=createTestTorChildOwner({openOwned:()=>ready.promise,timeoutMs:1000});
  const opening=owner.open(),cancelled=opening.then(()=>false,()=>true);await Promise.resolve();const locking=owner.lock();
  let acknowledged=false;locking.then(()=>{acknowledged=true;});await Promise.resolve();assert.equal(acknowledged,false);
  ready.resolve(child);assert.equal(await locking,true);assert.equal(await cancelled,true);assert.equal(child.exited(),true);
}
// Reentrant lock from inside the launcher must see the registered opening.
{
  const child=spawnOwned(),ready=deferred();let owner,nested,ack=false;
  owner=createTestTorChildOwner({openOwned:()=>{nested=owner.lock().then(()=>{ack=true;});return ready.promise;},timeoutMs:1000});
  const opening=owner.open(),cancelled=opening.then(()=>false,()=>true);await Promise.resolve();
  assert.ok(nested);await Promise.resolve();assert.equal(ack,false);ready.resolve(child);
  await nested;assert.equal(await cancelled,true);assert.equal(child.exited(),true);
}
// A handle arriving after timeout is still killed, but lock has already failed.
{
  const child=spawnOwned(),ready=deferred(),owner=createTestTorChildOwner({openOwned:()=>ready.promise,timeoutMs:100});
  const opening=owner.open(),cancelled=opening.then(()=>false,()=>true);await Promise.resolve();await assert.rejects(owner.lock());
  ready.resolve(child);assert.equal(await cancelled,true);await child.wait(1500);assert.equal(child.exited(),true);
}
// Timeout of open itself also rejects; the retained continuation still closes
// a handle that appears later, without reporting the owner as safely locked.
{
  const child=spawnOwned(),ready=deferred(),owner=createTestTorChildOwner({openOwned:()=>ready.promise,timeoutMs:100});
  await assert.rejects(owner.open());ready.resolve(child);await child.wait(1500);
  assert.equal(child.exited(),true);await assert.rejects(owner.lock());
}
// A late child that cannot be closed is never acknowledged as locked.
{
  const ready=deferred(),owner=createTestTorChildOwner({openOwned:()=>ready.promise,timeoutMs:100});
  const opening=owner.open(),cancelled=opening.then(()=>false,()=>true);await Promise.resolve();const locking=owner.lock();
  ready.resolve({kill(){throw Error('refused');},wait:async()=>false});
  await assert.rejects(locking);assert.equal(await cancelled,true);
}
// After normal open the owner closes the actual child through its pipe protocol.
{
  let child;const owner=createTestTorChildOwner({openOwned:()=>child=spawnOwned(),timeoutMs:1000});
  assert.equal(await owner.open(),true);assert.equal(await owner.send('a'.repeat(64)),true);
  assert.equal(await owner.lock(),true);assert.equal(child.exited(),true);assert.throws(()=>owner.send('b'.repeat(64)));
}
console.log('experimental child owner: lock before/during/after asynchronous open passed');
