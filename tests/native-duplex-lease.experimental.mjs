/* Test-only duplex integration. Real Python + loopback mTLS in one case;
 * native binding/CAS are test callbacks, not Gecko, Tor or the product. */
import {strict as assert} from 'node:assert';
import {spawn} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {createTestDuplexLease} from '../browser/tor-browser/native/NativeDuplexLease.experimental.mjs';
const wire={id:'a'.repeat(64),token:'synthetic-signed-document'};
const script=fileURLToPath(new URL('./local-mtls-lease-child.experimental.py',import.meta.url));
const executable=process.platform==='win32'?'python':'python3';
const defer=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
function spawnOwned(ingress=false){
  const selected=ingress?fileURLToPath(new URL('./local-mtls-ingress-child.experimental.py',import.meta.url)):script;
  const proc=spawn(executable,['-B',selected],{stdio:['pipe','pipe','pipe'],windowsHide:true});
  proc.stdout.setEncoding('utf8');proc.stderr.resume();proc.stdin.on('error',()=>{});
  let done=false,exitListener=()=>{};const exited=new Promise(resolve=>proc.once('close',(code,signal)=>{done=true;exitListener();resolve({terminated:true,eof:true,clean:code===0&&signal===null});}));
  return {write:line=>new Promise((resolve,reject)=>proc.stdin.write(line,error=>error?reject(error):resolve())),
    onData:fn=>proc.stdout.on('data',fn),onExit:fn=>{exitListener=fn;if(done)fn();},kill:()=>proc.kill(),
    wait:ms=>Promise.race([exited,new Promise((_,reject)=>setTimeout(()=>reject(Error('wait timed out')),ms))]),exited:()=>done};
}
// Real mTLS inbound frame arrives, but a pending privileged commit is revoked
// before completion: no ACK is sent, and lock waits for the callback.
{
  const {createHash}=await import('node:crypto'),token='alt://reputation/v1/c3ludGhldGlj';
  const incoming={id:createHash('sha256').update(token).digest('hex'),token};
  const child=spawnOwned(true),entered=defer(),release=defer();let revoked=false;
  const owner=createTestDuplexLease({child,timeoutMs:4000,allowQaInjection:true,ownerCurrent:()=>true,invalidate:()=>{revoked=true;},bind:async()=>({}),
    commit:async(_binding,message)=>{entered.resolve();await release.promise;return {wireId:message.id,committed:true};}});
  await owner.open();const receipt=owner.waitForReceipt().then(()=>false,()=>true);
  await owner.injectForQa(incoming);await entered.promise;let done=false;const lock=owner.lock().then(()=>{done=true;return true;});
  await Promise.resolve();assert.equal(revoked,true);assert.equal(done,false);release.resolve();assert.equal(await receipt,true);assert.equal(await lock,true);
}
// Real TLS/pipe path. Certificate, recipient and commit remain synthetic.
{
  const child=spawnOwned();let actual;
  const owner=createTestDuplexLease({child,timeoutMs:4000,ownerCurrent:()=>true,invalidate:()=>{},
    bind:async connection=>{actual=connection;assert.match(connection.lease,/^[a-f0-9]{64}$/);assert.ok(connection.certificate.length>128);return {};},
    commit:async(_binding,message)=>({wireId:message.id,committed:true})});
  assert.equal(await owner.open(),true);assert.equal(await owner.receive(wire),true);assert.equal(await owner.lock(),true);
  assert.equal(actual.active,false);assert.equal(child.exited(),true);
}
// While a native commit is pending, lock revokes first, closes the child and
// waits for the callback; a late callback can never enqueue an ACK.
{
  const child=spawnOwned(),entered=defer(),release=defer();let revoked=false;
  const owner=createTestDuplexLease({child,timeoutMs:4000,ownerCurrent:()=>true,invalidate:()=>{revoked=true;},bind:async()=>({}),
    commit:async(_binding,message)=>{entered.resolve();await release.promise;return {wireId:message.id,committed:true};}});
  await owner.open();const work=owner.receive(wire),result=work.then(()=>false,()=>true);await entered.promise;
  let done=false;const lock=owner.lock().then(()=>{done=true;return true;});await Promise.resolve();
  assert.equal(revoked,true);assert.equal(done,false);release.resolve();assert.equal(await result,true);assert.equal(await lock,true);
}
// Real mTLS writer is waiting: lock cancels the unsent ACK before closure.
{
  const child=spawnOwned(),owner=createTestDuplexLease({child,timeoutMs:4000,ownerCurrent:()=>true,invalidate:()=>{},bind:async()=>({}),
    commit:async(_binding,message)=>({wireId:message.id,committed:true})});
  await owner.open();const send=owner.receive(wire,1000),result=send.then(()=>false,()=>true);
  await new Promise(resolve=>setTimeout(resolve,100));assert.equal(await owner.lock(),true);assert.equal(await result,true);
}
// Refusing native invalidation means lock must fail, even after child closure.
{
  const child=spawnOwned(),owner=createTestDuplexLease({child,timeoutMs:4000,ownerCurrent:()=>true,invalidate:()=>{throw Error('locked state unavailable');},
    bind:async()=>({}),commit:async(_b,m)=>({wireId:m.id,committed:true})});
  await owner.open();await assert.rejects(owner.lock());await child.wait(4000);
}
// Native gate may await the terminal child barrier. Resolve it only after
// confirmed child exit/EOF, without circularly waiting on gate first.
{
  const child=spawnOwned(),stopped=defer();let callback=false;
  const owner=createTestDuplexLease({child,timeoutMs:4000,ownerCurrent:()=>true,invalidate:()=>stopped.promise,
    onTerminated:()=>{assert.equal(child.exited(),true);callback=true;stopped.resolve();},bind:async()=>({}),commit:async(_b,m)=>({wireId:m.id,committed:true})});
  await owner.open();assert.equal(await owner.lock(),true);assert.equal(callback,true);
}
console.log('experimental duplex owner: real loopback mTLS and lock ordering passed');
