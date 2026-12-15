/* Синтетическая проверка привязки; ни TLS-сокеты, ни Tor не используются. */
import assert from 'node:assert/strict';
import {createTestNativePeerBinding} from '../browser/tor-browser/native/NativePeerBinding.experimental.mjs';
const defer=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
const issuer='a'.repeat(64),device='b'.repeat(64),id='c'.repeat(64),owner={},connection={};
let now=9;
const intro={issuer,device,certificate:'YWJj',generation:1,expires:10};
const common={isOwner:()=>true,isConnectionCurrent:()=>true,connectionSnapshot:()=> 'synthetic-lease',clock:()=>now,readSnapshot:()=> 'row-snapshot',
  inspectStoredIntro:async()=>intro};
{
  const entered=defer(),certificate=defer();
  const binding=createTestNativePeerBinding({onBindTimeout:()=>{},...common,observedCertificate:()=>{entered.resolve();return certificate.promise;},
    merge:async()=>({wireId:id,committed:true})});
  const pending=binding.bind(owner,1,connection,issuer,device);
  await entered.promise;now=10;certificate.resolve('YWJj');
  await assert.rejects(pending);
}
{
  now=9;
  const binding=createTestNativePeerBinding({onBindTimeout:()=>{},...common,observedCertificate:async()=> 'YWJj',merge:async()=>({wireId:id})});
  const token=await binding.bind(owner,1,connection,issuer,device);
  await assert.rejects(binding.receive(owner,1,token,{id,token:'synthetic'}));
}
{
  now=9;let state='row-with-existing-statement';
  const binding=createTestNativePeerBinding({onBindTimeout:()=>{},...common,readSnapshot:()=>state,observedCertificate:async()=> 'YWJj',
    merge:async(_owner,_inner,_message,_guard,beforeCommit)=>{
      beforeCommit();
      // Имитирует параллельное удаление после проверки дубликата.
      state='row-without-statement';return {wireId:id,committed:false,state:'row-with-existing-statement'};
    }});
  const token=await binding.bind(owner,1,connection,issuer,device);
  await assert.rejects(binding.receive(owner,1,token,{id,token:'synthetic'}));
}
{
  now=9;let state='before';
  const binding=createTestNativePeerBinding({onBindTimeout:()=>{},...common,readSnapshot:()=>state,observedCertificate:async()=> 'YWJj',
    merge:async(_owner,_inner,_message,_guard,beforeCommit)=>{
      beforeCommit();state='row-after-parallel-delete';
      return {wireId:id,committed:true,state:'exact-committed-row'};
    }});
  const token=await binding.bind(owner,1,connection,issuer,device);
  await assert.rejects(binding.receive(owner,1,token,{id,token:'synthetic'}));
}
{
  now=9;let observations=0;const entered=defer(),certificate=defer();
  const binding=createTestNativePeerBinding({onBindTimeout:()=>{},...common,observedCertificate:()=>{
    if(++observations===1)return Promise.resolve('YWJj');entered.resolve();return certificate.promise;
  },merge:async()=>({wireId:id,committed:false,state:'row-snapshot'})});
  const token=await binding.bind(owner,1,connection,issuer,device);
  const inFlight=binding.receive(owner,1,token,{id,token:'synthetic'});
  await entered.promise;binding.release(owner,1,token);certificate.resolve('YWJj');
  await assert.rejects(inFlight);await assert.rejects(binding.receive(owner,1,token,{id,token:'synthetic'}));
  await binding.bind(owner,1,connection,issuer,device);
}
console.log('expired bind, stale CAS receipt and released connection are rejected');
