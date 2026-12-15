/* Синтетическая проверка синхронного отзыва внутри доверенных callbacks. */
import {strict as assert} from 'node:assert';
import {createTestNativePeerBinding} from '../browser/tor-browser/native/NativePeerBinding.experimental.mjs';

const issuer='a'.repeat(64),device='b'.repeat(64),id='c'.repeat(64),owner={},connection={};
for(const where of ['owner','connection','socket','clock','snapshot']){
  let binding,armed=false,reentered=false,committed=false;
  const enter=name=>{if(armed&&!reentered&&where===name){reentered=true;binding.invalidate();}};
  binding=createTestNativePeerBinding({onBindTimeout:()=>{},
    isOwner:()=>{enter('owner');return true;},isConnectionCurrent:()=>{enter('connection');return true;},
    connectionSnapshot:()=>{enter('socket');return 'socket';},clock:()=>{enter('clock');return 1;},
    readSnapshot:()=>{enter('snapshot');return 'state';},
    inspectStoredIntro:async()=>({issuer,device,certificate:'YWJj',generation:1,expires:100}),
    observedCertificate:async()=> 'YWJj',
    merge:async(_owner,_inner,_message,_guard,beforeCommit)=>{
      armed=true;beforeCommit();committed=true;return {wireId:id,committed:true,state:'state'};
    },
  });
  const token=await binding.bind(owner,1,connection,issuer,device);
  await assert.rejects(binding.receive(owner,1,token,{id,token:'synthetic'}));
  assert.equal(reentered,true,where);assert.equal(committed,false,where);
}
for(const where of ['owner','connection','socket','clock','snapshot']){
  let binding,armed=false,reentered=false;
  const enter=name=>{if(armed&&!reentered&&where===name){reentered=true;binding.invalidate();}};
  binding=createTestNativePeerBinding({onBindTimeout:()=>{},
    isOwner:()=>{enter('owner');return true;},isConnectionCurrent:()=>{enter('connection');return true;},
    connectionSnapshot:()=>{enter('socket');return 'socket';},clock:()=>{enter('clock');return 1;},
    readSnapshot:()=>{enter('snapshot');return 'state';},
    inspectStoredIntro:async()=>({issuer,device,certificate:'YWJj',generation:1,expires:100}),
    observedCertificate:async()=> 'YWJj',
    merge:async()=>({wireId:id,committed:false,state:'state'}),
  });
  const token=await binding.bind(owner,1,connection,issuer,device);
  const receipt=await binding.receive(owner,1,token,{id,token:'synthetic'});
  armed=true;assert.throws(()=>receipt.checkBeforeAck(),undefined,where);assert.equal(reentered,true,where);
}
console.log('PASS: синхронный отзыв внутри callbacks запрещает commit и ACK');
