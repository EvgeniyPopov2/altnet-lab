import assert from 'node:assert/strict';
import {createTestNativePeerBinding} from '../browser/tor-browser/native/NativePeerBinding.experimental.mjs';
const owner={},issuer='a'.repeat(64),device='b'.repeat(64);
let resolveIntro;const delayed=new Promise(resolve=>{resolveIntro=resolve;});let first=true,closed=0;
const intro={issuer,device,certificate:'YWJj',generation:1,expires:100};
const binding=createTestNativePeerBinding({bindTimeoutMs:50,onBindTimeout:c=>{c.active=false;closed++;},
 isOwner:()=>true,isConnectionCurrent:c=>c.active,connectionSnapshot:()=> 'socket',readSnapshot:()=> 'row',clock:()=>1,
 inspectStoredIntro:()=>first?(first=false,delayed):Promise.resolve(intro),observedCertificate:async()=> 'YWJj',merge:async()=>({})});
const firstConnection={active:true};
await assert.rejects(binding.bind(owner,1,firstConnection,issuer,device),/binding timeout/);
assert.equal(closed,1);assert.equal(firstConnection.active,false);
resolveIntro(intro);await new Promise(resolve=>setTimeout(resolve,10));
assert.ok(await binding.bind(owner,1,{active:true},issuer,device));
console.log('timeout closes connection and late result cannot bind');
{
 let finish;const stalled=new Promise(resolve=>{finish=resolve;});let timeouts=0;
 const saturated=createTestNativePeerBinding({bindTimeoutMs:50,onBindTimeout:c=>{c.active=false;timeouts++;},
  isOwner:()=>true,isConnectionCurrent:c=>c.active,connectionSnapshot:()=> 'socket',readSnapshot:()=> 'row',clock:()=>1,
  inspectStoredIntro:()=>stalled,observedCertificate:async()=> 'YWJj',merge:async()=>({})});
 const pending=Array.from({length:64},()=>saturated.bind(owner,1,{active:true},issuer,device));
 const outcomes=await Promise.allSettled(pending);
 assert.equal(outcomes.filter(item=>item.status==='rejected'&&/binding timeout/.test(item.reason.message)).length,64);
 assert.equal(timeouts,64);
 await assert.rejects(saturated.bind(owner,1,{active:true},issuer,device),/invalid peer/);
 finish(intro);await new Promise(resolve=>setTimeout(resolve,10));
 assert.ok(await saturated.bind(owner,1,{active:true},issuer,device));
}
console.log('unsettled timed-out callbacks retain bounded slots until settled');
