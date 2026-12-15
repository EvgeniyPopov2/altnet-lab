/* Синтетическая проверка гонок; настоящего IPC или Tor здесь нет. */
import assert from 'node:assert/strict';
import {createWindowsSecurityContext} from '../browser/tor-browser/native/WindowsSecurityContext.experimental.mjs';

const owner={},inner=17;
let state={profile:'anon',panic:false,revision:0,sessionLocked:false},owned=true,release,fail=false,commits=0;
const gate=createWindowsSecurityContext({
  read:()=>({...state}),isOwner:(a,b)=>a===owner&&b===inner&&owned,
  stopTor:()=>fail?Promise.reject(Error('Tor remains running')):new Promise(resolve=>{release=resolve;}),
  compareAndSet:(before,after,guard)=>{
    if(!guard()||JSON.stringify(state)!==JSON.stringify(before))return false;
    state={...after};commits++;return true;
  },
});

const request={profile:'fast',panic:false};
const pending=gate.change(owner,inner,0,request);
request.profile='not-a-profile';request.panic=true;
release();
assert.deepEqual(await pending,{profile:'fast',panic:false,revision:1,sessionLocked:true});
assert.deepEqual(state,{profile:'fast',panic:false,revision:1,sessionLocked:true});

const previous={...state};
const revoked=gate.change(owner,inner,1,{profile:'anon',panic:true});
gate.revoke();release();await assert.rejects(revoked);
assert.deepEqual(state,previous);assert.equal(commits,1);
assert.throws(()=>gate.snapshot(owner,inner));

let failedCommits=0;
const failing=createWindowsSecurityContext({read:()=>({...state}),isOwner:()=>owned,
  stopTor:async()=>{throw Error('Tor remains running');},
  compareAndSet:()=>{failedCommits++;return true;},
});
fail=true;
await assert.rejects(failing.change(owner,inner,1,{profile:'anon',panic:true}));
assert.equal(failedCommits,0);
assert.throws(()=>failing.snapshot(owner,inner));

let nested,started=0,resolveProxy,profileReads=0;
let proxyRow={profile:'anon',panic:false,revision:0,sessionLocked:false};
const proxyGate=createWindowsSecurityContext({read:()=>({...proxyRow}),isOwner:(a,b)=>a===owner&&b===inner,
  stopTor:()=>{started++;return new Promise(resolve=>{resolveProxy=resolve;});},
  compareAndSet:(before,after,guard)=>{if(!guard()||JSON.stringify(before)!==JSON.stringify(proxyRow))return false;proxyRow={...after};return true;},
});
const hostile=new Proxy({profile:'fast',panic:false},{getOwnPropertyDescriptor(target,key){
  if(!nested)nested=proxyGate.change(owner,inner,0,{profile:'anon',panic:true});
  return Reflect.getOwnPropertyDescriptor(target,key);
}});
const outer=proxyGate.change(owner,inner,0,hostile);
await assert.rejects(nested);assert.equal(started,1);resolveProxy();
assert.deepEqual(await outer,{profile:'fast',panic:false,revision:1,sessionLocked:true});

const getterGate=createWindowsSecurityContext({read:()=>({...proxyRow}),isOwner:()=>true,
  stopTor:()=>{throw Error('must not start');},compareAndSet:()=>{throw Error('must not write');}});
const getterPayload={get profile(){profileReads++;return 'anon';},panic:true};
await assert.rejects(getterGate.change(owner,inner,1,getterPayload));
assert.equal(profileReads,0);assert.throws(()=>getterGate.snapshot(owner,inner));
console.log('Windows context snapshots, cancellation and failed stop: isolated checks passed');
