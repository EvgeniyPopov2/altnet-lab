/* Синтетическая проверка отказа блокировки; без настоящего процесса и Tor. */
import assert from 'node:assert/strict';
import {createTestDuplexLease} from '../browser/tor-browser/native/NativeDuplexLease.experimental.mjs';
const defer=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
const entered=defer(),release=defer();let data,exit;
const child={
  onData:fn=>{data=fn;},onExit:fn=>{exit=fn;},kill:()=>{},
  wait:async()=>({terminated:true,eof:true,clean:true}),
  write:line=>{const message=JSON.parse(line);queueMicrotask(()=>{
    if(message.op==='open')data(JSON.stringify({id:message.id,status:'ready',lease:'a'.repeat(64),generation:1,peerDER:'YWJj',fixtureDER:'YWJj'})+'\n');
    else if(message.op==='lock'){data(JSON.stringify({id:message.id,status:'closed'})+'\n');exit();}
  });},
};
const owner=createTestDuplexLease({child,timeoutMs:100,ownerCurrent:()=>true,
  bind:async()=>{entered.resolve();await release.promise;return {};},commit:async()=>({}),
  invalidate:async()=>{throw Error('synthetic native revoke failure');}});
const opening=owner.open(),openingDone=opening.catch(()=>{});await entered.promise;
const locking=owner.lock(),lockDone=locking.then(()=> 'confirmed',()=> 'rejected');
try {
  const outcome=await Promise.race([lockDone,new Promise(resolve=>setTimeout(()=>resolve('hung'),500))]);
  assert.equal(outcome,'rejected');
} finally {release.resolve();await openingDone;await lockDone;}
{
  let onData,onExit,commits=0,nested,attempted=false;
  const secondChild={onData:f=>{onData=f;},onExit:f=>{onExit=f;},kill:()=>{},
    wait:async()=>({terminated:true,eof:true,clean:true}),
    write:line=>{const message=JSON.parse(line);queueMicrotask(()=>{
      if(message.op==='open')onData(JSON.stringify({id:message.id,status:'ready',lease:'a'.repeat(64),generation:1,peerDER:'YWJj',fixtureDER:'YWJj'})+'\n');
      if(message.op==='ack')onData(JSON.stringify({id:message.id,status:'sent'})+'\n');
      if(message.op==='lock'){onData(JSON.stringify({id:message.id,status:'closed'})+'\n');onExit();}
    });},
  };
  const current=createTestDuplexLease({child:secondChild,timeoutMs:1000,ownerCurrent:()=>true,invalidate:()=>{},
    bind:async()=>({}),commit:async(_binding,message)=>{commits++;return {wireId:message.id,committed:true};}});
  await current.open();
  const input=new Proxy({id:'c'.repeat(64),token:'one'}, {ownKeys(target){
    if(!attempted){attempted=true;try{nested=current.receive({id:'d'.repeat(64),token:'two'}).catch(()=>{});}catch{}}
    return Reflect.ownKeys(target);
  }});
  try {await current.receive(input).catch(()=>{});if(nested)await nested;assert.equal(commits,1);}
  finally {await current.lock().catch(()=>{});}
}
{
  let onData,onExit,commits=0,locking,attempted=false;
  const child3={onData:f=>{onData=f;},onExit:f=>{onExit=f;},kill:()=>{},
    wait:async()=>({terminated:true,eof:true,clean:true}),
    write:line=>{const message=JSON.parse(line);queueMicrotask(()=>{
      if(message.op==='open')onData(JSON.stringify({id:message.id,status:'ready',lease:'a'.repeat(64),generation:1,peerDER:'YWJj',fixtureDER:'YWJj'})+'\n');
      if(message.op==='lock'){onData(JSON.stringify({id:message.id,status:'closed'})+'\n');onExit();}
    });},
  };
  const current=createTestDuplexLease({child:child3,timeoutMs:1000,ownerCurrent:()=>true,invalidate:()=>{},
    bind:async()=>({}),commit:async(_binding,message)=>{commits++;return {wireId:message.id,committed:true};}});
  await current.open();
  const input=new Proxy({id:'c'.repeat(64),token:'one'}, {ownKeys(target){
    if(!attempted){attempted=true;locking=current.lock();}
    return Reflect.ownKeys(target);
  }});
  try {const received=current.receive(input);await assert.rejects(received);}
  catch(error) {if(!locking)throw error;}
  await locking;
  assert.equal(commits,0);
}
{
  let onData,onExit,current,locking,first=true;const writes=[];
  const child4={onData:f=>{onData=f;},onExit:f=>{onExit=f;},kill:()=>{},
    wait:async()=>({terminated:true,eof:true,clean:true}),
    write:line=>{const message=JSON.parse(line);writes.push(message.op);queueMicrotask(()=>{
      if(message.op==='lock'){onData(JSON.stringify({id:message.id,status:'closed'})+'\n');onExit();}
      if(message.op==='open')onData(JSON.stringify({id:message.id,status:'ready',lease:'a'.repeat(64),generation:1,peerDER:'YWJj',fixtureDER:'YWJj'})+'\n');
    });},
  };
  current=createTestDuplexLease({child:child4,timeoutMs:1000,ownerCurrent:()=>{
    if(first){first=false;locking=current.lock();locking.catch(()=>{});}return true;
  },invalidate:()=>{},bind:async()=>({}),commit:async()=>({})});
  await current.open().catch(()=>{});if(locking)await locking.catch(()=>{});
  assert.equal(writes.includes('open'),false);
}
{
  let onData,onExit,current,locking,trigger=false;const writes=[];
  const child5={onData:f=>{onData=f;},onExit:f=>{onExit=f;},kill:()=>{},
    wait:async()=>({terminated:true,eof:true,clean:true}),
    write:line=>{const message=JSON.parse(line);writes.push(message.op);queueMicrotask(()=>{
      if(message.op==='open')onData(JSON.stringify({id:message.id,status:'ready',lease:'a'.repeat(64),generation:1,peerDER:'YWJj',fixtureDER:'YWJj'})+'\n');
      if(message.op==='lock'){onData(JSON.stringify({id:message.id,status:'closed'})+'\n');onExit();}
      if(message.op==='ack')onData(JSON.stringify({id:message.id,status:'sent'})+'\n');
    });},
  };
  current=createTestDuplexLease({child:child5,timeoutMs:1000,ownerCurrent:()=>{
    if(trigger){trigger=false;locking=current.lock();locking.catch(()=>{});}return true;
  },invalidate:()=>{},bind:async()=>({}),commit:async(_b,m)=>{trigger=true;return {wireId:m.id,committed:true};}});
  await current.open();
  try {await current.receive({id:'c'.repeat(64),token:'one'});}catch{}
  if(locking)await locking.catch(()=>{});
  assert.equal(writes.includes('ack'),false);
}
{
  let onData,onExit,live=true,ackId;const entered=defer();
  const child6={onData:f=>{onData=f;},onExit:f=>{onExit=f;},kill:()=>{onExit();},
    wait:async()=>({terminated:true,eof:true,clean:true}),
    write:line=>{const message=JSON.parse(line);queueMicrotask(()=>{
      if(message.op==='open')onData(JSON.stringify({id:message.id,status:'ready',lease:'a'.repeat(64),generation:1,peerDER:'YWJj',fixtureDER:'YWJj'})+'\n');
      if(message.op==='ack'){ackId=message.id;entered.resolve();}
    });},
  };
  const current=createTestDuplexLease({child:child6,timeoutMs:1000,ownerCurrent:()=>live,
    invalidate:()=>{},bind:async()=>({}),commit:async(_b,m)=>({wireId:m.id,committed:true})});
  await current.open();const processing=current.receive({id:'c'.repeat(64),token:'one'});
  await entered.promise;live=false;onData(JSON.stringify({id:ackId,status:'sent'})+'\n');
  await assert.rejects(processing);
}
console.log('failed native revoke cannot be hidden behind a stalled bind');
