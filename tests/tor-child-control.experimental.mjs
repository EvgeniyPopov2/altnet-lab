/* Real child and OS pipes, synthetic socketpair only; no Gecko/Tor. */
import {strict as assert} from 'node:assert';
import {spawn} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {createTestTorChildControl} from '../browser/tor-browser/native/TorChildControl.experimental.mjs';
const script=fileURLToPath(new URL('./tor-ack-child.experimental.py',import.meta.url));
const executable=process.platform==='win32'?'python':'python3';
const wire='a'.repeat(64);
function spawnOwned(hang=false){
  const proc=spawn(executable,['-I','-B',script,...(hang?['--hang-lock']:[])],{stdio:['pipe','pipe','pipe'],windowsHide:true});
  proc.stdout.setEncoding('utf8');let done=false,exitListener=()=>{};
  // Node's 'close' occurs after process exit AND all stdout/stderr EOF.
  const exited=new Promise(resolve=>proc.once('close',(code,signal)=>{done=true;exitListener();resolve({terminated:true,eof:true,clean:code===0&&signal===null});}));
  proc.stderr.resume();proc.stdin.on('error',()=>{});
  return {write:line=>new Promise((resolve,reject)=>proc.stdin.write(line,error=>error?reject(error):resolve())),
    onData:fn=>proc.stdout.on('data',fn),onExit:fn=>{exitListener=fn;if(done)fn();},kill:()=>proc.kill(),
    wait:ms=>Promise.race([exited,new Promise((_,reject)=>setTimeout(()=>reject(Error('wait timed out')),ms))]),
    closeInput:()=>proc.stdin.end(),exited:()=>done};
}
async function open(hang=false){let child;const gate=await createTestTorChildControl({openOwned:async()=>child=spawnOwned(hang),timeoutMs:800});return {gate,child};}
// Completed write on the owned stream, followed by confirmed child shutdown.
{
  const {gate,child}=await open();assert.equal(await gate.send(wire),true);assert.equal(await gate.lock(),true);assert.equal(child.exited(),true);
}
// Lock while sending cancels it, closes the stream, and waits for child exit.
{
  const {gate,child}=await open(),send=gate.send(wire,500),result=send.then(()=>false,()=>true);
  assert.equal(await gate.lock(),true);assert.equal(await result,true);assert.equal(child.exited(),true);
  assert.throws(()=>gate.send(wire));
}
// Lock before sending never writes a frame.
{
  const {gate}=await open();assert.equal(await gate.lock(),true);assert.throws(()=>gate.send(wire));
}
// Lost control pipe/child exit fails closed; no lock success is invented.
{
  const {gate,child}=await open(),send=gate.send(wire,500),result=send.then(()=>false,()=>true);
  child.kill();await child.wait(1500);assert.equal(await result,true);await assert.rejects(gate.lock());
}
// An unresponsive child is killed after timeout, but lock is not confirmed.
{
  const {gate,child}=await open(true);await assert.rejects(gate.lock());await child.wait(1500);assert.equal(child.exited(),true);
}
// Parent EOF ends the synthetic child, which closes its socketpair itself.
{
  const {gate,child}=await open();child.closeInput();await child.wait(1500);assert.throws(()=>gate.send(wire));
}
// Even if a child says "closed", extra complete/partial output or a dirty
// exit must never be treated as a successful lock.
for(const suffix of ['{"id":999,"status":"sent"}\n','{"id":999']){
  let onData=()=>{},onExit=()=>{};
  const fake={onData:f=>{onData=f;},onExit:f=>{onExit=f;},kill(){},wait:async()=>({terminated:true,eof:true,clean:true}),
    write:async line=>{const {id}=JSON.parse(line);queueMicrotask(()=>{onData(JSON.stringify({id,status:'closed'})+'\n'+suffix);onExit();});}};
  const gate=await createTestTorChildControl({openOwned:async()=>fake,timeoutMs:100});await assert.rejects(gate.lock());
}
{
  let onData=()=>{},onExit=()=>{};
  const fake={onData:f=>{onData=f;},onExit:f=>{onExit=f;},kill(){},wait:async()=>({terminated:true,eof:true,clean:true}),
    write:async line=>{const {id}=JSON.parse(line);queueMicrotask(()=>{onData(JSON.stringify({id,status:'closed'})+'\r\n');onData('{');onExit();});}};
  const gate=await createTestTorChildControl({openOwned:async()=>fake,timeoutMs:100});await assert.rejects(gate.lock());
}
{
  let onData=()=>{},onExit=()=>{};
  const fake={onData:f=>{onData=f;},onExit:f=>{onExit=f;},kill(){},wait:async()=>false,
    write:async line=>{const {id}=JSON.parse(line);queueMicrotask(()=>{onData(JSON.stringify({id,status:'closed'})+'\n');onExit();});}};
  const gate=await createTestTorChildControl({openOwned:async()=>fake,timeoutMs:100});await assert.rejects(gate.lock());
}
console.log('experimental owned child: real pipes, socketpair, lock, EOF and timeout passed');
