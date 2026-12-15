/* Синтетический reentrant lock у доверенных callback; без IPC, сети и Tor. */
import assert from 'node:assert/strict';
import {createTestNativePeerBinding} from '../browser/tor-browser/native/NativePeerBinding.experimental.mjs';
const issuer='a'.repeat(64),device='b'.repeat(64),id='c'.repeat(64),owner={},connection={};
const intro={issuer,device,certificate:'YWJj',generation:1,expires:100};

{
  let binding,trigger=false;
  binding=createTestNativePeerBinding({onBindTimeout:()=>{},isOwner:()=>true,isConnectionCurrent:()=>true,connectionSnapshot:()=> 'socket',
    readSnapshot:()=>{if(trigger){trigger=false;binding.invalidate();}return 'row';},clock:()=>1,
    inspectStoredIntro:async()=>intro,observedCertificate:async()=> 'YWJj',
    merge:async(_owner,_inner,_wire,guard,before)=>{guard();before();return {wireId:id,committed:false,state:'row'};}});
  const token=await binding.bind(owner,1,connection,issuer,device);
  const receipt=await binding.receive(owner,1,token,{id,token:'synthetic'});
  trigger=true;
  assert.throws(()=>receipt.checkBeforeAck());
}
{
  let binding,trigger=false,writes=0;
  binding=createTestNativePeerBinding({onBindTimeout:()=>{},isOwner:()=>true,isConnectionCurrent:()=>true,connectionSnapshot:()=> 'socket',
    readSnapshot:()=> 'row',clock:()=>{if(trigger){trigger=false;binding.invalidate();}return 1;},
    inspectStoredIntro:async()=>intro,observedCertificate:async()=> 'YWJj',
    merge:async(_owner,_inner,_wire,guard,before)=>{
      before();trigger=true;guard();writes++;
      return {wireId:id,committed:true,state:'row'};
    }});
  const token=await binding.bind(owner,1,connection,issuer,device);
  await assert.rejects(binding.receive(owner,1,token,{id,token:'synthetic'}));
  assert.equal(writes,0);
}
{
  let binding,armed=false,writes=0;
  binding=createTestNativePeerBinding({onBindTimeout:()=>{},isOwner:()=>true,isConnectionCurrent:()=>true,connectionSnapshot:()=> 'socket',
    readSnapshot:()=>{if(armed){armed=false;binding.invalidate();}return 'row';},clock:()=>1,
    inspectStoredIntro:async()=>intro,observedCertificate:async()=> 'YWJj',
    merge:async(_owner,_inner,_wire,_guard,before)=>{armed=true;before();writes++;return {wireId:id,committed:true,state:'row'};}});
  const token=await binding.bind(owner,1,connection,issuer,device);
  await assert.rejects(binding.receive(owner,1,token,{id,token:'synthetic'}));assert.equal(writes,0);
}
{
  let binding,armed=false;
  binding=createTestNativePeerBinding({onBindTimeout:()=>{},isOwner:()=>{if(armed){armed=false;binding.invalidate();}return true;},
    isConnectionCurrent:()=>true,connectionSnapshot:()=> 'socket',readSnapshot:()=> 'row',clock:()=>1,
    inspectStoredIntro:async()=>intro,observedCertificate:async()=> 'YWJj',
    merge:async()=>({wireId:id,committed:false,state:'row'})});
  const token=await binding.bind(owner,1,connection,issuer,device);
  const receipt=await binding.receive(owner,1,token,{id,token:'synthetic'});
  armed=true;assert.throws(()=>receipt.checkBeforeAck());
}
{
  let binding,calls=0;
  binding=createTestNativePeerBinding({onBindTimeout:()=>{},isOwner:()=>true,isConnectionCurrent:()=>true,connectionSnapshot:()=> 'socket',
    readSnapshot:()=>{if(++calls===2)binding.invalidate();return 'row';},clock:()=>1,
    inspectStoredIntro:async()=>intro,observedCertificate:async()=> 'YWJj',merge:async()=>({})});
  await assert.rejects(binding.bind(owner,1,connection,issuer,device));
}
console.log('reentrant native callbacks cannot authorize after revocation');
