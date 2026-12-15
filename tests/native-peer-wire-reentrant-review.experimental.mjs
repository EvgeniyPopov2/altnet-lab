/* Синтетическая проверка reentry на входном объекте; без сети и реального TLS. */
import assert from 'node:assert/strict';
import {createTestNativePeerBinding} from '../browser/tor-browser/native/NativePeerBinding.experimental.mjs';
const issuer='a'.repeat(64),device='b'.repeat(64),one='c'.repeat(64),two='d'.repeat(64),owner={},connection={};
const intro={issuer,device,certificate:'YWJj',generation:1,expires:100};
function fixture(){let calls=[];
  const binding=createTestNativePeerBinding({isOwner:()=>true,isConnectionCurrent:()=>true,connectionSnapshot:()=> 'socket',
    readSnapshot:()=> 'row',clock:()=>1,onBindTimeout:()=>{},inspectStoredIntro:async()=>intro,
    observedCertificate:async()=> 'YWJj',merge:async(_owner,_inner,wire,guard,before)=>{
      guard();before();calls.push(wire.id);return {wireId:wire.id,committed:false,state:'row'};}});
  return {binding,calls};
}
{
  const {binding,calls}=fixture(),token=await binding.bind(owner,1,connection,issuer,device);
  let nested,nestedOutcome,entered=false;
  const wire=new Proxy({id:one,token:'one'},{ownKeys(target){
    if(!entered){entered=true;nested=binding.receive(owner,1,token,{id:two,token:'two'});nestedOutcome=nested.then(()=>true,()=>false);}
    return Reflect.ownKeys(target);
  }});
  let outer=true;try{await binding.receive(owner,1,token,wire);}catch{outer=false;}
  const inner=await nestedOutcome;
  assert.equal(outer,true);assert.equal(inner,false);assert.deepEqual(calls,[one]);
}
{
  const {binding,calls}=fixture(),token=await binding.bind(owner,1,connection,issuer,device);let triggered=false;
  const wire=new Proxy({id:one,token:'one'},{ownKeys(target){
    if(!triggered){triggered=true;binding.release(owner,1,token);}return Reflect.ownKeys(target);
  }});
  await assert.rejects(binding.receive(owner,1,token,wire));assert.deepEqual(calls,[]);
}
{
  const {binding,calls}=fixture(),token=await binding.bind(owner,1,connection,issuer,device);let triggered=false;
  const wire=new Proxy({id:one,token:'one'},{getOwnPropertyDescriptor(target,key){
    if(!triggered){triggered=true;binding.invalidate();}return Reflect.getOwnPropertyDescriptor(target,key);
  }});
  await assert.rejects(binding.receive(owner,1,token,wire));assert.deepEqual(calls,[]);
}
console.log('reentrant wire cannot swap, release or invalidate an active receive');
