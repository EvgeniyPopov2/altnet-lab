// Узкая граница между процессом транспорта и панелью.
import {test} from "node:test";
import {createHash} from "node:crypto";
import assert from "node:assert/strict";
import {runMailbox} from "../browser/tor-browser/native/MailWorker.mjs";

async function connectedWorker(listeningForAck=false,apply,own=false,cards=false,mirror={}){
  const action={op:"queue",issuer:"a".repeat(64),device:"b".repeat(64),kind:"content",id:"subject"};
  const job={token:"signed",hash:"c".repeat(64)};
  const peer={issuer:action.issuer,device:action.device,local:{key:"private"},jobs:[]};
  const route={index:0,local:peer.local,cert:"pin",auth:"permission",host:"onion",expires:Math.floor(Date.now()/1000)+100,jobs:[]};
  const snapshot={peers:[peer],routes:[route],receipts:new Set()};
  if(cards){
    peer.cards=true;
    route.showcase={token:"private-card",items:[]};
    if(cards==="cold")route.knownItems=[siteCid];
    if(cards==="replica"||cards==="twoDevices")snapshot.replicaScope="3".repeat(64);
    if(cards===2 || cards==="twoDevices" || cards==="twoOwners"){
      if(typeof cards==="string")route.showcase.items=[siteCid];
      snapshot.peers.push({...peer,issuer:cards==="twoDevices"?peer.issuer:"d".repeat(64),device:"e".repeat(64)});
      snapshot.routes.push({...route,index:1,host:"second"});
    }
  }
  if(cards==="reserve"){
    snapshot.replicaScope="3".repeat(64);
    route.expires+=100000;
    for(const index of [1,2]){
      snapshot.peers.push({...peer,issuer:String(index).repeat(64),device:String(index).repeat(64)});
      snapshot.routes.push({...route,index,host:"copy"+index});
    }
  }
  if(own){
    peer.own=true;delete peer.local;
    snapshot.routes[0]={index:0,deviceSync:true,expires:route.expires,jobs:[],
      meet:{listen:true,key:"key",client:"client",server:"server",auth:"auth",startup:{key:"first"}}};
    action.op="mark";
  }
  const fresh=structuredClone(snapshot);
  if(listeningForAck)route.meet={listen:true};
  if(!own){
    fresh.routes[0].jobs.push(job);
    fresh.peers[0].jobs.push({kind:action.kind,id:action.id,hash:job.hash,saved:false});
  }
  const writes=[],scheduled=new Map();
  let release,done,written;
  const updated=new Promise(resolve=>{written=resolve;});
  const child={
    stdin:{write:async data=>{
      const event=JSON.parse(data);
      writes.push(event);
      if(event.seq===2)written();
    },close:async()=>release("")},
    stdout:{readString:()=>new Promise(resolve=>{release=resolve;})},
    wait:async()=>({exitCode:0}),kill:()=>assert.fail(),
  };
  const runtime={saveMirror:mirror.save,spawn:async()=>child,guard:()=>{},changed:()=>{},failedRollback:()=>assert.fail(),
    after:(fn,delay)=>{scheduled.set(delay,fn);return delay;},cancel:id=>scheduled.delete(id)};
  const tick=()=>new Promise(resolve=>setImmediate(resolve));
  const emit=async event=>{
    const previous=release;
    previous(JSON.stringify(event)+"\n");
    await tick();
    // Смена соли при чтении тома тоже требует асинхронной проверки метки.
    // Дождаться следующего readString, иначе тест теряет сообщение с блоком.
    if(event.type==="replicas" && event.offer){
      for(let i=0;i<100 && release===previous;i++)await new Promise(r=>setTimeout(r,5));
      assert.notEqual(release,previous);
    }
  };
  const worker=runMailbox({verifyMirror:mirror.verify,verifyAttachment:async bytes=>{if(new Uint8Array(bytes)[0])throw Error();},routes:async()=>snapshot,device:async()=>({review:0,packet:null}),apply:event=>{
    if(apply)return apply(event);
    if(listeningForAck && event.type==="introAck")return "linked";
    assert.fail("old vault");
  }},runtime);
  scheduled.get(500)();await tick();
  await emit({type:"listening"});
  const box={apply:async event=>{done=event.hash;},device:async()=>{
    done="updated";return {review:0,packet:"alt-device-sync-v2.updated",version:"new-version"};
  }};
  return {worker,writes,scheduled,action,job,fresh,emit,updated,done:()=>done,attach:()=>worker.attach(box,fresh,runtime,action)};
}

test("вложение через Tor отбрасывает неполный ответ и различает обрыв и отказ",async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const {worker,emit,writes,action}=await connectedWorker(false,undefined,false,true);
  try{
    const pull=()=>worker.attachment(action.issuer,action.device,{part:3,span:4},()=>{});
    const first=pull();
    assert.equal(writes.at(-1).lookup,1);
    await emit({type:"site",lookup:1,index:0,size:2,chunk:"AQ"});
    await emit({type:"site",lookup:1,index:0,end:false,retryable:true});
    assert.equal(await first,"attachment-interrupted");
    const again=pull();
    await emit({type:"site",lookup:2,index:0,size:2,chunk:"AgM"});
    await emit({type:"site",lookup:2,index:0,end:true});
    assert.deepEqual([...new Uint8Array(await again)],[2,3]);
    const denied=assert.rejects(pull());
    await emit({type:"site",lookup:3,index:0,end:false});
    await denied;
  }finally{await worker.close();}
});

test("счётчики передачи и приоритет звонка не содержат адресов и не меняют контакты",async()=>{
  const {worker,emit,writes}=await connectedWorker(false,undefined,false,"replica");
  try{
    const data={cpu:86,battery:null,draining:null,free:4100,flags:["cpu"],link:"unknown",limit:1024,hold:false,full:false};
    await emit({type:"resources",data});
    assert.deepEqual(worker.transfers().resources,data);
    await emit({type:"traffic",incoming:1234,outgoing:7});
    await emit({type:"traffic",incoming:66,outgoing:99});
    assert.equal(worker.transfers().incomingBytes,1300);
    assert.equal(worker.transfers().outgoingBytes,106);
    worker.setVoicePriority(true);
    worker.setVoicePriority(true);
    worker.setVoicePriority(false);
    assert.deepEqual(writes.slice(1),[{voicePriority:true},{voicePriority:false}]);
  }finally{await worker.close();}
});

const siteCid="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq";
test("автоприём требует свежую подпись, совпадение CID и полную проверку сайта",async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const steps=[];
  const {worker,emit,writes}=await connectedWorker(false,()=>({changed:false,cids:[siteCid]}),false,"replica",{
    verify:async(bytes,cid)=>{steps.push(["check",bytes.byteLength,cid]);},
    save:async(cid,bytes,current)=>{current();steps.push(["save",cid,[...new Uint8Array(bytes)]]);}
  });
  const seed={type:"seed",index:0,cid:siteCid,bytes:2};
  await emit(seed);
  await emit({type:"showcase",seq:1,index:0});
  for(const bad of [{index:2},{cid:"b"+"a".repeat(58)},{bytes:0},{bytes:75*1024*1024}])await emit({...seed,...bad});
  assert.equal(writes.filter(w=>w.lookup).length,0);
  await emit(seed);await emit(seed);
  assert.deepEqual(writes.filter(w=>w.lookup),[{index:0,lookup:1,cid:siteCid,mirror:2}]);
  assert.equal(worker.hold(),false);
  await emit({type:"site",lookup:1,index:0,size:2,chunk:"AQI"});
  await emit({type:"site",lookup:1,index:0,end:true});
  assert.deepEqual(steps,[["check",2,siteCid],["save",siteCid,[1,2]]]);
  assert.doesNotMatch(JSON.stringify(worker.status()),/bafyreie|private-card/);
  await worker.close();
});
test("смена подписанной подборки и повреждённый архив отменяют сохранение",async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  let saves=0,checks=0;
  const {worker,emit}=await connectedWorker(false,e=>({changed:true,cids:e.seq===2?[]:[siteCid]}),false,"replica",{
    verify:async()=>{checks++;throw Error("broken");},save:async()=>saves++
  });
  const seed={type:"seed",index:0,cid:siteCid,bytes:2};
  await emit({type:"showcase",seq:1,index:0});
  await emit(seed);
  await emit({type:"showcase",seq:2,index:0});
  await emit({type:"site",lookup:1,index:0,size:2,chunk:"AQI"});
  await emit({type:"showcase",seq:3,index:0});
  await emit(seed);
  await emit({type:"site",lookup:2,index:0,size:1,chunk:"AQ"});
  await emit(seed);
  await emit({type:"site",lookup:3,index:0,size:2,chunk:"AQI"});
  await emit({type:"site",lookup:3,index:0,end:true});
  assert.equal(checks,1);
  assert.equal(saves,0);
  await worker.close();
});
test("части сохраняются только после проверки полного CAR и назначения пары",async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const steps=[];
  const {worker,emit,writes}=await connectedWorker(false,()=>({cids:[siteCid]}),false,"replica",{
    verify:async(bytes,cid)=>{steps.push(["check",bytes.byteLength,cid]);},
    save:async(cid,bytes,current,group)=>{current();steps.push(["pair",group]);}
  });
  await emit({type:"showcase",seq:1,index:0});
  let lookup=0;
  for(const group of [null,true,3,0]){
    await emit({type:"seed",index:0,cid:siteCid,bytes:2,striped:true});
    assert.equal(writes.at(-1).striped,true);
    await emit({type:"site",lookup:++lookup,index:0,size:2,chunk:"AQI"});
    await emit({type:"site",lookup,index:0,end:true,group});
  }
  assert.deepEqual(steps,[["check",2,siteCid],["pair",0]]);
  await worker.close();
});
test("пары ищутся без контакта издателя и не засчитываются как целые копии",async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const checks=[];
  const {worker,emit,writes}=await connectedWorker(false,()=>({cids:[]}),false,"twoOwners",{
    verify:async(car,cid)=>{checks.push([car.byteLength,cid]);}
  });
  for(const index of [0,1]){
    await emit({type:"showcase",seq:1+index,index});
    const salt=String(index).repeat(32);
    const tag=createHash("sha256").update("altnet-stripe-v1:"+index+":"+salt+":"+siteCid).digest("hex");
    await emit({type:"replicas",index,offer:{salt,tags:[tag]}});
  }
  assert.equal(await worker.copyReport(siteCid),0);
  assert.equal(await worker.copyReport(siteCid,true),2);
  const result=worker.lookup(siteCid,()=>{});
  await t.waitFor(()=>assert.equal(writes.at(-1).lookup,1));
  assert.deepEqual(writes.at(-1).parts,[[0,0],[1,1]]);
  await emit({type:"site",index:0,lookup:1,size:2,chunk:"AQI"});
  await emit({type:"site",index:0,lookup:1,end:true});
  assert.equal((await result).byteLength,2);
  assert.deepEqual(checks,[[2,siteCid]]);
  await worker.close();
});
const stripeOffer=(group,salt="b".repeat(32))=>({salt,tags:[
  createHash("sha256").update("altnet-stripe-v1:"+group+":"+salt+":"+siteCid).digest("hex")
]});

test("компактная пара не передаётся как CAR, счётчик переживает передачу буфера",async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const saves=[];
  const {worker,emit}=await connectedWorker(false,()=>({cids:[siteCid]}),false,"replica",{
    verify:async()=>assert.fail("нельзя открывать часть как сайт"),
    save:async(cid,car,current,group,packed)=>{
      current();
      saves.push([cid,group,packed,car.byteLength]);
      structuredClone(car,{transfer:[car]});
    }
  });
  await emit({type:"showcase",seq:1,index:0});
  let lookup=0;
  for(const packed of [undefined,"?", "b".repeat(64)]){
    await emit({type:"seed",index:0,cid:siteCid,bytes:1024,striped:true});
    await emit({type:"site",lookup:++lookup,index:0,size:580,chunk:Buffer.alloc(580).toString("base64url")});
    await emit({type:"site",lookup,index:0,end:true,group:0,packed});
  }
  assert.deepEqual(saves,[[siteCid,0,"b".repeat(64),580]]);
  assert.equal(worker.transfers().placedBytes,580);
  await worker.close();
});

test("замена требует два независимых объявления, полного проверенного сайта и действующего согласия",async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const saves=[],verified=[];
  const {worker,emit,writes}=await connectedWorker(false,()=>({cids:[]}),false,"reserve",{
    verify:async(car,cid)=>{verified.push([car.byteLength,cid]);},
    save:async(cid,car,current,group,packed,repair)=>{current();saves.push([cid,group,packed,repair]);}
  });
  const hint={cid:siteCid,group:1,bytes:72};
  const inventory=(index,g,repair)=>emit({type:"replicas",index,offer:g===null?null:stripeOffer(g),repair});
  for(let i=0;i<3;i++)await emit({type:"showcase",seq:i+1,index:i});
  await inventory(0,0,hint);
  await inventory(1,0);
  await inventory(2,1);
  await inventory(1,2);
  await new Promise(resolve=>setTimeout(resolve,20));
  assert.equal(writes.filter(w=>w.lookup).length,0);
  await inventory(2,null);
  await inventory(0,0,hint);
  await t.waitFor(()=>assert.equal(writes.at(-1).lookup,1));
  assert.deepEqual(writes.at(-1).parts,[[0,0],[1,2]]);
  assert.deepEqual(writes.at(-1).repair,hint);
  worker.cancelRepair();
  await emit({type:"site",lookup:1,index:0,size:8,chunk:"AAAAAAAAAAA"});
  await emit({type:"site",lookup:1,index:0,end:true,repairBytes:144});
  assert.equal(saves.length,0);
  await inventory(0,0,hint);
  await t.waitFor(()=>assert.equal(writes.at(-1).lookup,2));
  await emit({type:"site",lookup:2,index:0,size:8,chunk:"AAAAAAAAAAA"});
  await emit({type:"site",lookup:2,index:0,end:true,repairBytes:144});
  assert.deepEqual(verified,[[8,siteCid]]);
  assert.deepEqual(saves,[[siteCid,1,undefined,true]]);
  assert.deepEqual(worker.transfers(),{placedBytes:0,repairBytes:144,repaired:1});
  await worker.close();
});

test("два устройства одного владельца не составляют две независимые пары для замены",async()=>{
  const {worker,emit,writes}=await connectedWorker(false,()=>({cids:[]}),false,"twoDevices",{save:()=>assert.fail()});
  for(let i=0;i<2;i++)await emit({type:"showcase",seq:i+1,index:i});
  await emit({type:"replicas",index:1,offer:stripeOffer(2)});
  await emit({type:"replicas",index:0,offer:stripeOffer(0),repair:{cid:siteCid,group:1,bytes:72}});
  await new Promise(resolve=>setTimeout(resolve,20));
  assert.equal(writes.filter(w=>w.lookup).length,0);
  await worker.close();
});
const replicaOffer=(cid,salt="1".repeat(32))=>({salt,tags:[
  createHash("sha256").update("altnet-replica-v1:"+salt+":"+cid).digest("hex")
]});
test("копия по рекомендации требует действующее объявление и проверку архива",async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const steps=[];
  const {worker,emit,writes}=await connectedWorker(false,()=>({changed:false,cids:[]}),false,"replica",{
    verify:async(bytes,cid)=>{steps.push(["check",bytes.byteLength,cid]);},
    save:async(cid,bytes,current,group,packed,repair,via)=>{current();steps.push(["save",via,repair,group,packed]);}
  });
  const seed={type:"seed",index:0,cid:siteCid,bytes:2,via:true};
  await emit({type:"showcase",seq:1,index:0});
  assert.deepEqual(writes.at(-1).verified,[]);
  await emit(seed);
  await emit({type:"replicas",index:0,offer:replicaOffer("b"+"a".repeat(58))});
  await emit(seed);
  await new Promise(resolve=>setTimeout(resolve,12));
  assert.equal(writes.filter(w=>w.lookup).length,0);
  const recommendation={cid:siteCid,bytes:2};
  for(const lookup of [1,2,3,4]){
    await emit({type:"replicas",index:0,offer:replicaOffer(siteCid),recommendation});
    await emit(seed);
    for(let i=0;i<80&&writes.at(-1).lookup!==lookup;i++)await new Promise(r=>setTimeout(r,5));
    assert.deepEqual(writes.at(-1),{index:0,cid:siteCid,lookup,replica:true,via:true,mirror:2});
    await emit({type:"site",lookup,index:0,size:2,chunk:"AQI"});
    // Соль меняется при каждом опросе. Действующим остаётся только точно
    // такое же назначение, подтверждённое новой меткой хранения.
    const renewal=replicaOffer(siteCid,"2".repeat(32));
    if(lookup===1)await emit({type:"replicas",index:0,offer:null});
    if(lookup===2)await emit({type:"replicas",index:0,offer:renewal});
    if(lookup===3)await emit({type:"replicas",index:0,offer:renewal,recommendation:{...recommendation,bytes:3}});
    if(lookup===4)await emit({type:"replicas",index:0,offer:renewal,recommendation});
    await emit({type:"site",lookup,index:0,end:true});
    if(lookup<4)assert.deepEqual(steps,[]);
  }
  assert.deepEqual(steps,[["check",2,siteCid],["save",true,false,undefined,undefined]]);
  assert.equal(worker.transfers().viaBytes,2);
  assert.equal(worker.transfers().placedBytes,0);
  await worker.close();
});
test("подтверждение через Tor не увеличивает число владельцев и снимается вместе с объявлением",async()=>{
  const {worker,emit}=await connectedWorker(false,()=>({changed:false,cids:[]}),false,"twoDevices");
  await emit({type:"showcase",seq:1,index:0});
  await emit({type:"replicas",index:0,offer:replicaOffer(siteCid),indirect:siteCid});
  const first=await worker.copyHealth(siteCid);
  assert.equal(first.indirect,true);
  assert.equal(first.full,1);
  assert.equal(first.owners,1);
  assert.equal(first.tolerated,0);
  await emit({type:"replicas",index:0,offer:replicaOffer(siteCid)});
  assert.equal((await worker.copyHealth(siteCid)).indirect,undefined);
  await worker.close();
});
test("резерв требует разрешения, отсутствия автора и единственного хранителя",async t=>{
  const before=Date.now;
  let now=before();
  Date.now=()=>now;
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>{Date.now=before;delete globalThis.ChromeUtils;});
  let saves=0,checks=0;
  const {worker,emit,writes}=await connectedWorker(false,e=>({changed:false,cids:e.index?[]:[siteCid]}),false,"reserve",{
    verify:async()=>checks++,save:async(cid,car,current)=>{current();saves++;}
  });
  const inventory=index=>emit({type:"replicas",index,offer:replicaOffer(siteCid)});
  const grant=async()=>{
    await emit({type:"seed",index:0,cid:siteCid,bytes:2});
    const {lookup}=writes.at(-1);
    await emit({type:"site",lookup,index:0,standby:true});
    await emit({type:"site",lookup,index:0,end:true});
    assert.equal(worker.standbyCount(),1);
  };
  for(let index=0;index<=2;index++)await emit({type:"showcase",seq:index+1,index});
  await inventory(1);
  assert.equal(writes.filter(w=>w.lookup).length,0);
  await grant();
  now+=179999;
  await inventory(1);
  now++;
  await inventory(2);
  assert.equal(writes.filter(w=>w.lookup).length,1);
  now+=150001;
  await inventory(2);
  await new Promise(resolve=>setTimeout(resolve,12));
  assert.deepEqual(writes.at(-1),{index:2,cid:siteCid,lookup:2,replica:true,mirror:2});
  await emit({type:"site",lookup:2,index:2,size:2,chunk:"AQI"});
  await emit({type:"site",lookup:2,index:2,end:true});
  assert.equal(checks,1);
  assert.equal(saves,1);
  assert.equal(worker.standbyCount(),0);
  await grant();
  await emit({type:"replicas",index:0,offer:null});
  assert.equal(worker.standbyCount(),0);
  await grant();
  worker.cancelStandby();
  assert.equal(worker.standbyCount(),0);
  await grant();
  now+=86400000;
  assert.equal(worker.standbyCount(),0);
  await worker.close();
});
test("расчёт учитывает независимых владельцев и реальное расположение пар",async t=>{
  const {worker,emit}=await connectedWorker(false,()=>({cids:[]}),false,"reserve");
  for(let index=0;index<3;index++){
    await emit({type:"showcase",seq:index+1,index});
    await emit({type:"replicas",index,offer:stripeOffer(index)});
  }
  const check=()=>worker.copyHealth(siteCid,false);
  const h=await check();
  assert.equal(h.tolerated,1);
  assert.deepEqual(h.groups,[1,1,1]);
  assert.equal(h.full,0);
  assert.equal(h.stableGroups,3);
  assert.equal(JSON.stringify(h).includes(siteCid),false);
  await emit({type:"replicas",index:1,offer:{...stripeOffer(0),relief:true}});
  const repeated=await check();
  assert.deepEqual(repeated.groups,[2,0,1]);
  assert.equal(repeated.tolerated,0);
  assert.equal(repeated.relief,1);
  assert.equal(repeated.available,true);
  await emit({type:"replicas",index:2,offer:null});
  assert.equal((await check()).available,false);
  const later=Date.now()+151000;
  t.mock.method(Date,"now",()=>later);
  assert.equal((await check()).owners,0);
  await worker.close();
});
test("оценка надёжности совпадает с перебором всех отключений при смешанном хранении",async()=>{
  // Один маршрут может не иметь сайта, хранить весь архив либо одну из трёх пар.
  const choices=[null,"full",0,1,2];
  for(const [kind,owners] of [["reserve",[0,1,2]],["twoDevices",[0,0]]]){
    const {worker,emit}=await connectedWorker(false,()=>({cids:[]}),false,kind);
    const count=new Set(owners).size;
    for(const index of owners.keys())await emit({type:"showcase",seq:index+1,index});
    for(let n=0;n<choices.length**owners.length;n++){
      const rows=owners.map((_,i)=>choices[Math.floor(n/choices.length**i)%choices.length]);
      for(const [index,row] of rows.entries()){
        const offer=row===null?null:row==="full"?replicaOffer(siteCid):stripeOffer(row);
        await emit({type:"replicas",index,offer});
      }
      let firstFailure=count;
      for(let mask=0;mask<2**count;mask++){
        const remaining=new Set(rows.filter((value,i)=>value!==null && !(mask & (1<<owners[i]))));
        if(remaining.has("full") || remaining.size>=2)continue;
        const lost=mask.toString(2).split("1").length-1;
        firstFailure=Math.min(firstFailure,lost);
      }
      const h=await worker.copyHealth(siteCid,false);
      assert.deepEqual([h.available,h.tolerated],[firstFailure>0,Math.max(0,firstFailure-1)],
        JSON.stringify({owners,rows}));
    }
    await worker.close();
  }
});
test("при чтении чередуются свободные хранители, перегруженный остаётся запасным",async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const {worker,emit,writes}=await connectedWorker(false,()=>({cids:[]}),false,"reserve");
  for(let index=0;index<3;index++){
    await emit({type:"showcase",seq:index+1,index});
    const offer=replicaOffer(siteCid);
    if(index===0)offer.relief=true;
    await emit({type:"replicas",index,offer});
  }
  const h=await worker.copyHealth(siteCid,false);
  assert.deepEqual([h.full,h.stableFull,h.relief,h.tolerated],[3,2,1,2]);
  let lookup=0;
  for(const index of [1,2,1,0]){
    if(lookup===3)for(const peer of [1,2])await emit({type:"replicas",index:peer,offer:null});
    const result=worker.lookup(siteCid,()=>{});
    lookup++;
    await t.waitFor(()=>assert.equal(writes.at(-1).lookup,lookup));
    assert.equal(writes.at(-1).index,index);
    await emit({type:"site",lookup,index,size:1,chunk:"AQ"});
    await emit({type:"site",lookup,index,end:true});
    await result;
  }
  await worker.close();
});
test("счётчик автора различает владельцев и учитывает только объявления о нужном CID",async()=>{
  for(const kind of ["twoDevices","twoOwners"]){
    const {worker,emit,writes}=await connectedWorker(false,()=>({changed:false,cids:[]}),false,kind);
    const [a,b]=writes[0];
    assert.equal(a.group===b.group,kind==="twoDevices");
    assert.equal(await worker.copyReport("b"+"a".repeat(58)),null);
    assert.equal(await worker.copyReport(siteCid),0);
    for(let index=0;index<2;index++){
      await emit({type:"showcase",seq:index+1,index});
      await emit({type:"replicas",index,offer:replicaOffer(siteCid)});
    }
    assert.equal(await worker.copyReport(siteCid),kind==="twoDevices"?1:2);
    assert.equal((await worker.copyHealth(siteCid)).tolerated,kind==="twoDevices"?0:1);
    await emit({type:"replicas",index:1,offer:null});
    assert.equal(await worker.copyReport(siteCid),1);
    await emit({type:"replicas",index:0,offer:replicaOffer("b"+"a".repeat(58))});
    assert.equal(await worker.copyReport(siteCid),0);
    await worker.close();
    await assert.rejects(worker.copyReport(siteCid));
  }
});
test("временная цель видна только для своей действующей публикации",async t=>{
  const {worker,emit}=await connectedWorker(false,()=>({cids:[]}),false,"twoOwners");
  const now=Date.now();
  await emit({type:"demand",cid:siteCid,seconds:10});
  assert.equal((await worker.copyHealth(siteCid)).target,3);
  assert.equal((await worker.copyHealth(siteCid,false)).target,undefined);
  const clock=t.mock.method(Date,"now",()=>now+11000);
  assert.equal((await worker.copyHealth(siteCid)).target,undefined);
  clock.mock.restore();
  await worker.close();
});
test("при перегрузке хранителя сначала обращаемся к автору по подтверждённой карточке",async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const {worker,emit,writes}=await connectedWorker(false,e=>({cids:e.index?[siteCid]:[]}),false,"twoOwners");
  for(let index=0;index<2;index++)await emit({type:"showcase",seq:index+1,index});
  await emit({type:"replicas",index:0,offer:{...replicaOffer(siteCid),relief:true}});
  const result=worker.lookup(siteCid,()=>{});
  await t.waitFor(()=>assert.equal(writes.at(-1).lookup,1));
  assert.equal(writes.at(-1).index,1);
  await emit({type:"site",lookup:1,index:1,size:1,chunk:"Ag"});
  await emit({type:"site",lookup:1,index:1,end:true,reused:true});
  await result;
  assert.equal(worker.transfers().reused,1);
  await worker.close();
});
test("холодный поиск ждёт объявление хранителя без карточки автора, старые метки истекают",async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const {worker,emit,writes,scheduled}=await connectedWorker(false,()=>({changed:false,cids:[]}),false,"replica");
  const result=worker.lookup(siteCid,()=>{});
  await emit({type:"showcase",seq:1,index:0});
  scheduled.get(500)();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(writes.filter(w=>w.lookup).length,0);
  await emit({type:"replicas",index:0,offer:replicaOffer(siteCid)});
  // При получении объявления поиск просыпается сразу, без срабатывания таймера.
  await t.waitFor(()=>assert.equal(writes.at(-1).lookup,1));
  assert.deepEqual(writes.at(-1),{cid:siteCid,index:0,lookup:1,replica:true});
  await emit({type:"site",lookup:1,index:0,size:1,chunk:"Ag"});
  await emit({type:"site",lookup:1,index:0,end:true});
  assert.deepEqual([...new Uint8Array(await result)],[2]);
  // Время жизни маршрута в стенде ниже 150 с. Переходим к границе
  // за счёт объявления, полученного до текущего момента.
  const past=Date.now()-151000;
  const now=t.mock.method(Date,"now",()=>past);
  await emit({type:"replicas",index:0,offer:replicaOffer(siteCid)});
  now.mock.restore();
  await assert.rejects(worker.lookup(siteCid,()=>{}));
  assert.equal(writes.filter(w=>w.lookup).length,1);
  await worker.close();
});
for(const empty of [true,false]){
  test("поиск нового ролика ждёт обновления "+(empty?"пустого":"устаревшего")+" списка без рассылки CID",async t=>{
    globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
    t.after(()=>delete globalThis.ChromeUtils);
    const {worker,emit,writes,scheduled}=await connectedWorker(false,()=>({cids:[]}),false,"replica");
    await emit({type:"showcase",seq:1,index:0});
    await emit({type:"replicas",index:0,offer:empty?null:replicaOffer("b"+"a".repeat(58))});
    await assert.rejects(worker.lookup(siteCid,()=>{}));
    scheduled.delete(500); // В тестовом планировщике остался отработавший таймер запуска.
    const result=worker.lookup(siteCid,()=>{},undefined,true);
    await t.waitFor(()=>assert.ok(scheduled.has(500)));
    assert.equal(writes.filter(w=>w.lookup).length,0);
    await emit({type:"replicas",index:0,offer:replicaOffer(siteCid)});
    await t.waitFor(()=>assert.equal(writes.at(-1).lookup,1));
    assert.deepEqual(writes.at(-1),{cid:siteCid,index:0,lookup:1,replica:true});
    await emit({type:"site",lookup:1,index:0,size:1,chunk:"Ag"});
    await emit({type:"site",lookup:1,index:0,end:true});
    assert.deepEqual([...new Uint8Array(await result)],[2]);
    await worker.close();
  });
}

test("холодный ввод адреса будит до двух пар без CID и ждёт проверенного хранителя",async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const {worker,emit,writes}=await connectedWorker(false,()=>({cids:[]}),false,"reserve");
  const result=worker.lookup(siteCid,()=>{},undefined,true,true);
  await t.waitFor(()=>assert.ok(writes.at(-1).refreshOffers));
  assert.deepEqual(writes.at(-1),{refreshOffers:[0,1]});
  await emit({type:"replicas",index:1,offer:replicaOffer(siteCid)});
  assert.equal(writes.some(row=>row.lookup),false);
  await emit({type:"showcase",seq:1,index:1});
  assert.equal(writes.some(row=>row.lookup),false);
  await emit({type:"replicas",index:1,offer:replicaOffer(siteCid)});
  await t.waitFor(()=>assert.equal(writes.at(-1).lookup,1));
  assert.deepEqual(writes.at(-1),{lookup:1,index:1,cid:siteCid,replica:true});
  await emit({type:"site",lookup:1,index:1,size:1,chunk:"Ag"});
  await emit({type:"site",lookup:1,index:1,end:true});
  assert.equal((await result).byteLength,1);
  await worker.close();
});

test("явный поиск запрашивает только список копий без CID и объединяет повторы",async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const {worker,emit,writes,scheduled}=await connectedWorker(false,()=>({cids:[]}),false,"replica");
  await emit({type:"showcase",seq:1,index:0});
  await emit({type:"replicas",index:0,offer:null});
  const result=worker.lookup(siteCid,()=>{},undefined,true,true);
  await t.waitFor(()=>assert.ok(writes.at(-1).refreshOffers));
  assert.deepEqual(writes.at(-1),{refreshOffers:[0]});
  assert.equal(writes.some(row=>row.lookup),false);
  scheduled.get(500)();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(writes.filter(row=>row.refreshOffers).length,1);
  await emit({type:"replicas",index:0,offer:replicaOffer(siteCid)});
  await t.waitFor(()=>assert.equal(writes.at(-1).lookup,1));
  assert.equal(writes.at(-1).cid,siteCid);
  await emit({type:"site",lookup:1,index:0,size:1,chunk:"Ag"});
  await emit({type:"site",lookup:1,index:0,end:true});
  assert.equal((await result).byteLength,1);
  await worker.close();
});

test("повтор обновления при пропаже объявления ограничен одним запросом за 30 с и двумя раундами",async t=>{
  const {worker,emit,writes,scheduled}=await connectedWorker(false,()=>({cids:[]}),false,"replica");
  await emit({type:"showcase",seq:1,index:0});
  await emit({type:"replicas",index:0,offer:null});
  const now=Date.now();
  let elapsed=0;
  t.mock.method(Date,"now",()=>now+elapsed);
  const result=worker.lookup(siteCid,()=>{},undefined,true,true);
  await t.waitFor(()=>assert.ok(scheduled.has(500)));
  for(const [ms,count] of [[29000,1],[31000,2],[65000,2]]){
    elapsed=ms;
    scheduled.get(500)();
    await new Promise(resolve=>setImmediate(resolve));
    assert.deepEqual(writes.filter(row=>row.refreshOffers),Array.from({length:count},()=>({refreshOffers:[0]})));
    assert.equal(writes.some(row=>row.lookup),false);
  }
  elapsed=76000;
  scheduled.get(500)();
  await assert.rejects(result);
  await worker.close();
});

for(const cancelled of [true,false]){
  test("поиск новой публикации прекращается "+(cancelled?"при отмене":"по истечении времени"),async t=>{
    const {worker,emit,writes,scheduled}=await connectedWorker(false,()=>({cids:[]}),false,"replica");
    await emit({type:"showcase",seq:1,index:0});
    await emit({type:"replicas",index:0,offer:null});
    let active=true;
    const result=worker.lookup(siteCid,()=>{if(!active)throw Error("cancel");},undefined,true);
    await t.waitFor(()=>assert.ok(scheduled.has(500)));
    if(cancelled)active=false;
    else {
      const now=Date.now();
      t.mock.method(Date,"now",()=>now+76000);
    }
    scheduled.get(500)();
    await assert.rejects(result);
    t.mock.restoreAll();
    assert.equal(writes.filter(w=>w.lookup).length,0);
    await worker.close();
  });
}

test("первое открытие через единственную копию переживает разрыв до начала передачи",async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const {worker,emit,writes,scheduled}=await connectedWorker(false,()=>({cids:[]}),false,"replica");
  const result=worker.lookup(siteCid,()=>{});
  await emit({type:"showcase",seq:1,index:0});
  await emit({type:"replicas",index:0,offer:replicaOffer(siteCid)});
  // При получении объявления поиск просыпается сразу, без срабатывания таймера.
  await t.waitFor(()=>assert.equal(writes.at(-1).lookup,1));
  await emit({type:"site",lookup:1,index:0,end:false,retryable:true});
  await emit({type:"replicas",index:0,offer:replicaOffer(siteCid,"2".repeat(32))});
  scheduled.get(750)();
  await t.waitFor(()=>assert.equal(writes.at(-1).lookup,2));
  assert.deepEqual(writes.at(-1),{cid:siteCid,index:0,lookup:2,replica:true});
  await emit({type:"site",lookup:1,index:0,size:1,chunk:"Ag"});
  await emit({type:"site",lookup:2,index:0,size:1,chunk:"AQ"});
  await emit({type:"site",lookup:2,index:0,end:true});
  assert.deepEqual([...new Uint8Array(await result)],[1]);
  await worker.close();
});
for(const scenario of ["withdraw","changed","denied","partial","close","limit","deadline"]){
  test("ограничение повтора чтения сайта: "+scenario,async t=>{
    globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
    t.after(()=>delete globalThis.ChromeUtils);
    const {worker,emit,writes,scheduled}=await connectedWorker(false,()=>({cids:[]}),false,"replica");
    await emit({type:"showcase",seq:1,index:0});
    await emit({type:"replicas",index:0,offer:replicaOffer(siteCid)});
    let active=true;
    const result=assert.rejects(worker.lookup(siteCid,()=>{if(!active)throw Error();}));
    await t.waitFor(()=>assert.equal(writes.at(-1).lookup,1));
    if(scenario==="partial")await emit({type:"site",lookup:1,index:0,size:2,chunk:"AQ"});
    if(scenario==="deadline"){
      const later=Date.now()+119000;
      t.mock.method(Date,"now",()=>later);
    }
    await emit({type:"site",lookup:1,index:0,end:false,retryable:scenario!=="denied"});
    if(scenario==="withdraw")await emit({type:"replicas",index:0,offer:null});
    if(scenario==="changed")await emit({type:"replicas",index:0,offer:replicaOffer("b"+"a".repeat(58))});
    if(scenario==="close")active=false;
    if(["partial","denied","deadline"].includes(scenario))assert.equal(scheduled.has(750),false);
    else scheduled.get(750)();
    if(scenario==="limit"){
      await t.waitFor(()=>assert.equal(writes.at(-1).lookup,2));
      await emit({type:"site",lookup:2,index:0,end:false,retryable:true});
    }
    await result;
    assert.equal(writes.filter(w=>w.lookup && w.cid).length,scenario==="limit"?2:1);
    if(scenario==="deadline")assert.deepEqual(writes.at(-1),{lookup:1,cancel:true});
    await worker.close();
  });
}
test("смена области хранения исключает повторное использование процесса Tor",async()=>{
  const s=await connectedWorker(false,null,false,"replica");
  assert.ok(s.worker.hold());
  s.fresh.replicaScope="4".repeat(64);
  assert.equal(s.attach(),false);
  await s.worker.close();
});
test("автор недоступен, CID уходит только подтверждённому хранителю после совпадения",async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const {worker,emit,writes}=await connectedWorker(false,()=>({changed:false,cids:[]}),false,2);
  const offer=replicaOffer(siteCid);
  await emit({type:"replicas",index:0,offer});
  await emit({type:"showcase",seq:1,index:0});
  await assert.rejects(worker.lookup(siteCid,()=>{}));
  await emit({type:"showcase",seq:2,index:1});
  await emit({type:"replicas",index:1,offer});
  await assert.rejects(worker.lookup("b"+"a".repeat(58),()=>{}));
  assert.equal(writes.filter(w=>w.lookup).length,0);
  const result=worker.lookup(siteCid,()=>{});
  await t.waitFor(()=>assert.equal(writes.at(-1).lookup,1));
  assert.deepEqual(writes.at(-1),{cid:siteCid,index:1,lookup:1,replica:true});
  await emit({type:"site",lookup:1,index:1,size:2,chunk:"AQI"});
  await emit({type:"site",lookup:1,index:1,end:true});
  assert.deepEqual([...new Uint8Array(await result)],[1,2]);
  const status=JSON.stringify(worker.status());
  for(const field of [siteCid,offer.salt,offer.tags[0]])assert.ok(!status.includes(field));
  await emit({type:"replicas",index:1,offer:null});
  await assert.rejects(worker.lookup(siteCid,()=>{}));
  assert.equal(writes.filter(w=>w.lookup).length,1);
  await worker.close();
});
async function keeperPair(t,mode="reserve"){
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const base=Date.now();
  let elapsed=0;
  t.mock.method(Date,"now",()=>base+elapsed);
  const s=await connectedWorker(false,()=>({cids:[]}),false,mode);
  const update=(index,cid=siteCid,salt="1",relief=false)=>s.emit({type:"replicas",index,
    offer:cid===null?null:{...replicaOffer(cid,salt.repeat(32)),...(relief?{relief:true}:{})}});
  for(const index of [0,1]){
    await s.emit({type:"showcase",seq:index+1,index});
    await update(index);
  }
  elapsed=5000;
  const open=(scope=()=>{})=>s.worker.lookup(siteCid,scope,"start",true,true);
  const sent=()=>s.writes.filter(w=>w.lookup && w.cid);
  const polls=()=>s.writes.filter(w=>w.refreshOffers);
  const finish=async(index,lookup=1)=>{
    await s.emit({type:"site",lookup,index,size:1,chunk:"Ag"});
    await s.emit({type:"site",lookup,index,end:true});
  };
  return {...s,open,update,sent,polls,finish,advance:ms=>{elapsed+=ms;}};
}

for(const winner of [0,1])test("хранители отвечают параллельно, CID получает только первый подтвердивший "+winner,async t=>{
  const s=await keeperPair(t);
  const result=s.open();
  await t.waitFor(()=>assert.equal(s.polls().length,1));
  assert.deepEqual(s.polls(),[{refreshOffers:[0,1]}]);
  assert.equal(s.sent().length,0);
  await s.update(winner,siteCid,"2");
  await t.waitFor(()=>assert.equal(s.sent().length,1));
  assert.deepEqual(s.sent()[0],{lookup:1,index:winner,cid:siteCid,select:"start",replica:true});
  await s.update(1-winner,siteCid,"3");
  await s.update(winner,siteCid,"4");
  await s.finish(winner);
  assert.equal((await result).byteLength,1);
  assert.equal(s.sent().length,1);
  const stats=s.worker.transfers();
  assert.equal(stats.keeperSearches,1);
  assert.equal(stats.keeperMatches,1);
  assert.equal(stats.keeperPageRequests,1);
  assert.ok(!JSON.stringify(stats).includes(siteCid));
  await s.worker.close();
});

for(const mode of ["missing","withdraw","cancel","voice","timeout","close","revokeRead"]){
  test("поиск двух копий сохраняет ограничения при "+mode,async t=>{
    const s=await keeperPair(t);
    let valid=true;
    const opening=s.open(()=>{if(!valid)throw Error();});
    const blocked=["close","cancel","voice"].includes(mode);
    const result=blocked?assert.rejects(opening):opening;
    await t.waitFor(()=>assert.equal(s.polls().length,1));
    if(mode==="close")await s.worker.close();
    if(mode==="voice")s.worker.setVoicePriority(true);
    if(mode==="cancel")valid=false;
    if(mode==="timeout"){
      s.advance(6100);
      s.scheduled.get(500)();
    }else if(mode!=="close"){
      await s.update(0,mode==="withdraw"?null:mode==="missing"?"other":siteCid,"2");
      if(["missing","withdraw"].includes(mode)){
        assert.equal(s.sent().length,0);
        await s.update(1,siteCid,"3");
      }
    }
    if(!blocked){
      await t.waitFor(()=>assert.equal(s.sent().length,1));
      if(mode==="revokeRead"){
        await s.update(0,"other","3");
        await s.emit({type:"site",lookup:1,index:0,size:1,chunk:"AQ"});
        await t.waitFor(()=>assert.equal(s.sent().length,2));
        assert.ok(s.writes.some(e=>e.cancel && e.lookup===1));
      }
      const index=mode==="timeout"?0:1;
      assert.equal(s.sent().at(-1).index,index);
      await s.finish(index,s.sent().length);
      assert.deepEqual([...new Uint8Array(await result)],[2]);
    }else{
      await result;
      assert.equal(s.sent().length,0);
    }
    assert.equal(s.polls().length,1);
    await s.worker.close();
  });
}

test("две открытые вкладки делят один опрос, отмена одной не лишает вторую ответа",async t=>{
  const s=await keeperPair(t);
  let live=true;
  const cancelled=assert.rejects(s.open(()=>{if(!live)throw Error();}));
  const current=s.open();
  await t.waitFor(()=>assert.equal(s.polls().length,1));
  live=false;
  await s.update(1,siteCid,"2");
  await cancelled;
  await t.waitFor(()=>assert.equal(s.sent().length,1));
  assert.equal(s.sent()[0].index,1);
  await s.finish(1);
  await current;
  assert.equal(s.polls().length,1);
  await s.worker.close();
});

test("обычное чтение без разрешения на опрос не будит дополнительные пары",async t=>{
  const s=await keeperPair(t);
  const current=s.worker.lookup(siteCid,()=>{},"start",true,false);
  await t.waitFor(()=>assert.equal(s.sent().length,1));
  assert.equal(s.polls().length,0);
  await s.finish(0);
  await current;
  await s.worker.close();
});

for(const mode of ["sameOwner","fresh","relief"]){
  test("лишний опрос хранителей исключён для "+mode,async t=>{
    const s=await keeperPair(t,mode==="sameOwner"?"twoDevices":"reserve");
    if(mode!=="sameOwner")await s.update(1,siteCid,"2",mode==="relief");
    const result=s.open();
    await t.waitFor(()=>assert.equal(s.sent().length,1));
    assert.equal(s.sent()[0].index,mode==="fresh"?1:0);
    assert.deepEqual(s.polls(),[]);
    await s.finish(s.sent()[0].index);
    await result;
    await s.worker.close();
  });
}

for(const alternate of [true,false])test("переключаем пустой старт только при подтверждённом запасном CID "+alternate,async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const {worker,emit,writes,scheduled}=await connectedWorker(false,()=>({changed:true,cids:[]}),false,2);
  for(const index of [0,1]){
    await emit({type:"showcase",seq:index+1,index});
    await emit({type:"replicas",index,offer:replicaOffer(index && !alternate?"another":siteCid)});
  }
  const result=worker.lookup(siteCid,()=>{},"start");
  await t.waitFor(()=>assert.ok(scheduled.has(6000)));
  await scheduled.get(6000)();
  const index=Number(alternate),lookup=index+1;
  await t.waitFor(()=>assert.equal(writes.at(-1).lookup,lookup));
  assert.equal(writes.at(-1).index,index);
  assert.equal(writes.filter(w=>w.cancel).length,index);
  await emit({type:"site",lookup,index,size:1,chunk:"AQ"});
  await emit({type:"site",lookup,index,end:true});
  assert.equal((await result).byteLength,1);
  await worker.close();
});
for(const first of [["one"],["one","two"]])test("поиск второй копии без передачи CID и остановки видео, блоков "+first.length,async t=>{
  const s=await keeperPair(t);
  const playback={};
  const read=ids=>s.worker.lookupVolume(siteCid,()=>{},ids,async()=>{},{playback});
  const advertise=index=>s.emit({type:"replicas",index,selective:true,offer:replicaOffer(siteCid)});
  await advertise(0);
  await s.update(1,null);
  const opening=read(first);
  await t.waitFor(()=>assert.equal(s.sent().length,1));
  assert.deepEqual(s.polls(),[{refreshOffers:[1]}]);
  assert.equal(s.sent()[0].index,0);
  assert.deepEqual(s.sent()[0].select,first);
  await s.finish(0);
  assert.equal((await opening).length,1);
  // До нового совпадения CID запросы получает только первый владелец.
  s.advance(31000);
  const next=read(["three","four"]);
  await t.waitFor(()=>assert.equal(s.sent().length,2));
  assert.equal(s.sent()[1].index,0);
  await s.finish(0,2);
  await next;
  await advertise(1);
  const together=read(["five","six"]);
  await t.waitFor(()=>assert.equal(s.sent().length,4));
  assert.deepEqual(s.sent().slice(-2).map(w=>[w.index,w.select]),[[0,["five"]],[1,["six"]]]);
  await s.finish(0,3);
  await s.finish(1,4);
  assert.equal((await together).length,2);
  assert.equal(s.polls().length,1);
  const stats=s.worker.transfers();
  assert.equal(stats.playbackPolls,1);
  assert.equal(stats.playbackFirstPairMs,31000);
  assert.equal(stats.dualReads,1);
  assert.ok(!JSON.stringify(stats).includes(siteCid));
  await s.worker.close();
});
for(const mode of ["фон","нет карточки","нет прав","тот же владелец","разгрузка","недавний ответ","устаревший клиент","звонок","отмена","другая вкладка"])
test("нет лишнего опроса при просмотре через Tor — "+mode,async t=>{
  const s=await keeperPair(t,mode==="нет прав"?2:mode==="тот же владелец"?"twoDevices":"reserve");
  await s.emit({type:"replicas",index:0,selective:true,offer:replicaOffer(siteCid)});
  if(mode==="нет карточки"){
    // Третий контакт подключён, но его карточка не проверена.
    await s.emit({type:"replicas",index:1,selective:true,offer:{...replicaOffer("other"),relief:true}});
  }else if(["разгрузка","недавний ответ","устаревший клиент"].includes(mode)){
    const offer=replicaOffer("other");
    if(mode==="разгрузка")offer.relief=true;
    await s.emit({type:"replicas",index:1,selective:mode!=="устаревший клиент",offer});
    if(mode!=="недавний ответ")s.advance(4000);
  }else await s.update(1,null);
  const read=()=>s.worker.lookupVolume(siteCid,()=>{if(mode==="отмена")throw Error();},
    ["a","b"],async()=>{},mode==="фон"?{}:{playback:{}});
  if(mode==="звонок")s.worker.setVoicePriority(true);
  if(["звонок","отмена"].includes(mode))await assert.rejects(read());
  else {
    for(let i=1;i<=(mode==="другая вкладка"?2:1);i++){
      const part=read();
      await t.waitFor(()=>assert.equal(s.sent().length,i));
      await s.finish(0,i);
      await part;
    }
  }
  assert.equal(s.polls().length,mode==="другая вкладка"?1:0);
  await s.worker.close();
});

for (const mode of ["параллельно","при начатой передаче","при молчании второго","при отказе второго","при отзыве копии","при исчезновении тома","при обновлении объявления"])
test("две части видео от разных владельцев "+mode,async t=>{
  const fallback=mode!=="параллельно" && mode!=="при обновлении объявления" && mode!=="при начатой передаче";
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const {worker,emit,writes,scheduled}=await connectedWorker(false,()=>({changed:true,cids:[]}),false,2);
  for(const index of [0,1]){
    await emit({type:"showcase",seq:index+1,index});
    await emit({type:"replicas",selective:true,index,offer:replicaOffer(siteCid)});
  }
  const ids=["first","second"];
  const result=worker.lookupVolume(siteCid,()=>{},ids,async(data,cid,want)=>{
    assert.equal(cid,siteCid);
    assert.deepEqual([...data],[ids.indexOf(want[0])+1]);
  });
  const requests=()=>writes.filter(v=>v.lookup&&!v.cancel);
  await t.waitFor(()=>assert.equal(requests().length,2));
  assert.deepEqual(requests().map(v=>[v.index,v.select]),[[0,["first"]],[1,["second"]]]);
  async function answer(index,lookup,chunk){
    await emit({type:"site",lookup,index,size:1,chunk});
    await emit({type:"site",lookup,index,end:true});
  }
  await answer(0,1,"AQ");
  if(fallback){
    if(mode==="при молчании второго"){
      await t.waitFor(()=>assert.ok(scheduled.has(3000)));
      scheduled.get(3000)();
      assert.deepEqual(writes.at(-1),{lookup:2,cancel:true});
    }else if(mode==="при отказе второго")await emit({type:"site",lookup:2,index:1,end:false});
    else {
      await emit({type:"replicas",selective:true,index:1,offer:mode==="при отзыве копии"?null:replicaOffer("other","2".repeat(32))});
      await answer(1,2,"Ag");
    }
    await t.waitFor(()=>assert.equal(requests().length,3));
    assert.equal(requests()[2].index,0);
    assert.deepEqual(requests()[2].select,["second"]);
    await answer(0,3,"Ag");
  }else{
    if(mode==="при обновлении объявления"){
      for(const salt of ["2","3"])await emit({type:"replicas",selective:true,index:1,offer:replicaOffer(siteCid,salt.repeat(32))});
    }
    if(mode==="при начатой передаче"){
      await t.waitFor(()=>assert.ok(scheduled.has(3000)));
      await emit({type:"site",lookup:2,index:1,size:1,chunk:"Ag"});
      scheduled.get(3000)();
      assert.equal(writes.filter(w=>w.cancel).length,0);
      await emit({type:"site",lookup:2,index:1,end:true});
    }else await answer(1,2,"Ag");
    assert.equal(requests().length,2);
  }
  assert.deepEqual((await result).map(v=>new Uint8Array(v)[0]),[1,2]);
  assert.equal(worker.transfers().dualReads??0,fallback?0:1);
  await worker.close();
});
for(const mode of ["один владелец","старая версия","разгрузка","другой CID"])
test("диапазон Tor остаётся у одного источника, если у второго "+mode,async t=>{
  const s=await keeperPair(t,mode==="один владелец"?"twoDevices":2);
  for(const index of [0,1]){
    const offer=replicaOffer(index && mode==="другой CID"?"other":siteCid);
    if(index && mode==="разгрузка")offer.relief=true;
    await s.emit({type:"replicas",index,selective:!index || mode!=="старая версия",offer});
  }
  const ids=["first","second","third"];
  const result=s.worker.lookupVolume(siteCid,()=>{},ids,async(_data,cid,want)=>{
    assert.equal(cid,siteCid);
    assert.deepEqual(want,ids);
  });
  await t.waitFor(()=>assert.ok(s.sent().length));
  assert.deepEqual(s.sent().map(r=>[r.index,r.select]),[[0,ids]]);
  await s.finish(0);
  assert.equal((await result).length,1);
  assert.equal(s.sent().length,1);
  assert.equal(s.worker.transfers().parallelBlocks??0,0);
  await s.worker.close();
});
test("некорректный диапазон Tor отклонён до отправки идентификаторов",async t=>{
  const s=await keeperPair(t,2);
  for(const ids of [[],["a","a"],Array.from({length:65},(_,i)=>String(i))])
    await assert.rejects(s.worker.lookupVolume(siteCid,()=>{},ids,async()=>{}));
  assert.deepEqual(s.sent(),[]);
  await s.worker.close();
});
test("большой диапазон с одного источника продолжается у появившегося хранителя",async t=>{
  const s=await keeperPair(t);
  await s.update(1,null);
  await s.emit({type:"replicas",index:0,selective:true,offer:replicaOffer(siteCid)});
  const ids=Array.from({length:18},(_,i)=>"key"+i);
  const seen=[];
  const result=s.worker.lookupVolume(siteCid,()=>{},ids,async(_,cid,group,exact)=>{
    assert.equal(cid,siteCid);
    assert.ok(exact);
    seen.push(...group);
  });
  const reply=async({lookup,index})=>{
    await s.emit({type:"site",index,lookup,size:1,chunk:"Ag"});
    await s.emit({type:"site",index,lookup,end:true});
  };
  await t.waitFor(()=>assert.ok(s.sent()[0]));
  assert.equal(s.sent()[0].select.length,8);
  await reply(s.sent()[0]);
  await t.waitFor(()=>assert.ok(s.sent()[1]));
  await s.emit({type:"replicas",index:1,selective:true,offer:replicaOffer(siteCid)});
  await s.emit({type:"site",index:0,lookup:s.sent()[1].lookup,size:2,chunk:"AQ"});
  await s.emit({type:"site",index:0,lookup:s.sent()[1].lookup,end:false});
  for(let at=2;seen.length<ids.length;at++){
    await t.waitFor(()=>assert.ok(s.sent()[at]));
    assert.equal(s.sent()[at].index,1);
    await reply(s.sent()[at]);
  }
  await result;
  assert.deepEqual(seen,ids);
  assert.deepEqual(s.worker.transfers().lastRecovery,
    {blocks:18,requested:26,reassigned:8,retained:8,discardedBytes:1,replacements:1});
  await s.worker.close();
});
test("при отказе обеих копий Tor без подтверждённой замены диапазон закрывается",async t=>{
  const s=await keeperPair(t);
  for(const index of [0,1])await s.emit({type:"replicas",index,selective:true,offer:replicaOffer(siteCid)});
  const result=s.worker.lookupVolume(siteCid,()=>{},["a","b","c","d"],async()=>{});
  const rejected=assert.rejects(result);
  await t.waitFor(()=>assert.equal(s.sent().length,2));
  for(const {lookup,index} of s.sent())await s.emit({type:"site",lookup,index,end:false});
  await rejected;
  assert.equal(s.sent().length,2);
  assert.equal(s.worker.transfers().lastRecovery,undefined);
  await s.worker.close();
});
for(const mode of ["уступил","ошибка","отзыв"])
test("резерв при следующем чтении видео Tor, "+mode,async t=>{
  const s=await keeperPair(t,2);
  for(const index of [0,1])
    await s.emit({type:"replicas",index,selective:true,offer:replicaOffer(siteCid)});
  const read=()=>s.worker.lookupVolume(siteCid,()=>{},["a","b"],async()=>{});
  const first=read();
  await t.waitFor(()=>assert.equal(s.sent().length,2));
  await s.finish(0);
  if(mode==="ошибка")await s.emit({type:"site",lookup:2,index:1,end:false});
  else {
    await t.waitFor(()=>assert.ok(s.scheduled.has(3000)));
    s.scheduled.get(3000)();
  }
  await t.waitFor(()=>assert.equal(s.sent().length,3));
  await s.finish(0,3);
  await first;
  assert.equal(s.worker.transfers().deferredParts??0,Number(mode!=="ошибка"));
  if(mode==="отзыв")await s.update(1,null);
  for(const delta of [5500,700]){
    s.advance(delta);
    const start=s.sent().length;
    const result=read();
    await t.waitFor(()=>assert.ok(s.sent()[start]));
    const all=s.sent().slice(start);
    assert.deepEqual(all.map(r=>r.index),mode==="уступил" && delta===700?[0,1]:[0]);
    for(const r of all)await s.finish(r.index,r.lookup);
    await result;
  }
  await s.worker.close();
});
for(const mode of ["обрыв","зависание","отзыв","другой CID","разгрузка","одновременный отказ"])
test("замена во время чтения Tor, "+mode,async t=>{
  const s=await keeperPair(t);
  for(const index of [0,1]){
    await s.emit({type:"replicas",index,selective:true,offer:replicaOffer(siteCid)});
  }
  const ids=Array.from({length:16},(_,i)=>"item"+i),done=new Set();
  const result=s.worker.lookupVolume(siteCid,()=>{},ids,async(_,cid,group,exact)=>{
    assert.equal(cid,siteCid);
    assert.ok(exact);
    for(const id of group){
      assert.ok(!done.has(id));
      done.add(id);
    }
  });
  const reply=async({lookup,index})=>{
    await s.emit({type:"site",index,lookup,size:1,chunk:"Ag"});
    await s.emit({type:"site",index,lookup,end:true});
  };
  await t.waitFor(()=>assert.equal(s.sent().length,2));
  await reply(s.sent()[0]);
  await t.waitFor(()=>assert.equal(s.sent().length,3));
  const pending=s.sent()[1],next=s.sent()[2];
  await s.emit({type:"site",index:pending.index,lookup:pending.lookup,size:2,chunk:"AQ"});
  // Третий контакт появился уже во время чтения, до этого его не было в списке.
  await s.emit({type:"showcase",seq:3,index:2});
  const offer=replicaOffer(mode==="другой CID"?"other":siteCid);
  if(mode==="разгрузка")offer.relief=true;
  await s.emit({type:"replicas",index:2,selective:true,offer});
  if(mode==="отзыв")await s.emit({type:"replicas",index:2,offer:null});
  const spare=!["другой CID","разгрузка","отзыв"].includes(mode);
  if(mode==="зависание"){
    // В планировщике один таймер на задержку. Передаём первые байты последней порции.
    await s.emit({type:"site",index:next.index,lookup:next.lookup,size:2,chunk:"AQ"});
    s.advance(16000);
    s.scheduled.get(500)();
    await t.waitFor(()=>assert.ok(s.writes.some(w=>w.lookup===next.lookup && w.cancel)));
    await s.emit({type:"site",index:pending.index,lookup:pending.lookup,size:2,chunk:"Ag"});
    await s.emit({type:"site",index:pending.index,lookup:pending.lookup,end:true});
  }else{
    await s.emit({type:"site",index:pending.index,lookup:pending.lookup,end:false});
    if(spare)await t.waitFor(()=>assert.ok(s.sent()[3]));
    if(mode==="одновременный отказ")await s.emit({type:"site",index:next.index,lookup:next.lookup,end:false});
    else await reply(next);
  }
  for(let at=3;done.size<ids.length;at++){
    await t.waitFor(()=>assert.ok(s.sent()[at]));
    const req=s.sent()[at];
    assert.ok(req.select.every(k=>!done.has(k)));
    if(!spare)assert.equal(req.index,0);
    await reply(req);
  }
  await result;
  assert.equal(s.sent().some(r=>r.index===2),spare);
  const rec=s.worker.transfers().lastRecovery;
  assert.ok(rec.retained>=2 && rec.discardedBytes>0);
  assert.equal(rec.requested,rec.blocks+rec.reassigned);
  assert.equal(rec.replacements,Number(spare));
  assert.deepEqual([...done].sort(),ids.slice().sort());
  await s.worker.close();
});
for(const mode of ["полная","отказ","лишнее","блокировка","звонок"])
test("адаптивные порции Tor, "+mode,async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const {worker,emit,writes}=await connectedWorker(false,()=>({changed:true,cids:[]}),false,2);
  for(const index of [0,1]){
    await emit({type:"showcase",seq:index+1,index});
    await emit({type:"replicas",index,selective:true,offer:replicaOffer(siteCid)});
  }
  const ids=Array.from({length:16},(_,i)=>"block"+i);
  let locked=false;
  const accepted=[];
  const result=worker.lookupVolume(siteCid,()=>{if(locked)throw Error();},ids,async(data,cid,want,exact)=>{
    assert.equal(cid,siteCid);
    assert.ok(exact);
    if(data[0]===9)throw Error();
    accepted.push(...want);
  });
  const requests=()=>writes.filter(r=>r.lookup&&!r.cancel);
  const answer=async(request,ok=true,invalid=false)=>{
    const {lookup,index}=request;
    assert.equal(request.partsOnly,true);
    if(ok)await emit({type:"site",lookup,index,size:1,chunk:invalid?"CQ":"AA"});
    await emit({type:"site",lookup,index,end:ok});
  };
  await t.waitFor(()=>assert.equal(requests().length,2));
  if(mode==="звонок" || mode==="блокировка"){
    const rejected=assert.rejects(result);
    if(mode==="звонок")worker.setVoicePriority(true);
    else locked=true;
    for(const r of requests())await answer(r);
    await rejected;
    assert.equal(requests().length,2);
    assert.deepEqual(accepted,[]);
  }else{
    // Второй контакт ещё читает свою порцию. Первый продолжает брать свободные.
    let at=0;
    while(accepted.length<14){
      await t.waitFor(()=>assert.ok(requests()[at]));
      const request=requests()[at];
      assert.equal(request.index,0);
      await answer(request);
      at=at?at+1:2;
    }
    await answer(requests()[1],mode!=="отказ",mode==="лишнее");
    if(mode!=="полная"){
      await t.waitFor(()=>assert.ok(requests()[at]));
      assert.deepEqual(requests()[at].select,requests()[1].select);
      assert.equal(requests()[at].index,0);
      await answer(requests()[at]);
    }
    await result;
    assert.deepEqual(accepted.sort(),ids.slice().sort());
    const report=worker.transfers();
    if(mode==="полная"){
      assert.equal(report.parallelBlocks,16);
      assert.deepEqual(report.lastSplit,[14,2]);
    }else assert.equal(report.reassignedBlocks,2);
  }
  await worker.close();
});
test("если копия недоступна, пробуем подтверждённую публикацию того же CID",async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const {worker,emit,writes}=await connectedWorker(false,e=>({changed:true,cids:e.index?[]:[siteCid]}),false,2);
  for(let index=0;index<2;index++)await emit({type:"showcase",seq:index+1,index});
  await emit({type:"replicas",index:1,offer:replicaOffer(siteCid)});
  const result=worker.lookup(siteCid,()=>{});
  await t.waitFor(()=>assert.equal(writes.at(-1).lookup,1));
  assert.deepEqual(writes.at(-1),{cid:siteCid,index:1,lookup:1,replica:true});
  await emit({type:"site",lookup:1,index:1,end:false,retryable:true});
  assert.deepEqual(writes.at(-1),{cid:siteCid,index:0,lookup:2});
  await emit({type:"site",lookup:2,index:0,size:1,chunk:"AQ"});
  await emit({type:"site",lookup:2,index:0,end:true});
  assert.deepEqual([...new Uint8Array(await result)],[1]);
  await worker.close();
});
test("CID запрашивается только после верификации и не попадает в состояние панели",async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const {worker,emit,writes}=await connectedWorker(false,()=>({changed:true,cids:[siteCid]}),false,true);
  const scope=()=>{};
  await assert.rejects(worker.lookup(siteCid,scope));
  assert.equal(writes.length,1);
  await emit({type:"showcase",seq:1,index:0});
  assert.equal(worker.status().peers[0].cardReady,true);
  assert.doesNotMatch(JSON.stringify(worker.status()),/private-card|bafyreie/);
  await assert.rejects(worker.lookup("b"+"a".repeat(58),scope));
  const result=worker.lookup(siteCid,scope);
  assert.deepEqual(writes.at(-1),{lookup:1,index:0,cid:siteCid});
  assert.equal(worker.hold(),false);
  await emit({type:"site",lookup:1,index:0,size:3,chunk:"AQI"});
  await emit({type:"site",lookup:1,index:0,size:3,chunk:"Aw"});
  await emit({type:"site",lookup:1,index:0,end:true});
  assert.deepEqual([...new Uint8Array(await result)],[1,2,3]);
  await worker.close();
  await assert.rejects(worker.lookup(siteCid,scope));
});
test("после входа ждём свежую карточку, локальный индекс остаётся у родителя",async()=>{
  const {worker,emit,writes,scheduled}=await connectedWorker(false,()=>({changed:false,cids:[siteCid]}),false,"cold");
  assert.doesNotMatch(JSON.stringify(writes),/knownItems|bafyreie/);
  const result=assert.rejects(worker.lookup(siteCid,()=>{}));
  assert.equal(writes.length,1);
  await emit({type:"showcase",seq:1,index:0});
  scheduled.get(500)();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(writes.at(-1).cid,siteCid);
  await emit({type:"site",lookup:1,index:0,end:false});
  await result;
  await worker.close();
});
test("резервный источник получает CID только после отказа первого и лишь пока CID есть в его карточке",async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const {worker,emit,writes}=await connectedWorker(false,e=>({changed:true,cids:e.seq===3?[]:[siteCid]}),false,2);
  for(let index=0;index<2;index++)await emit({type:"showcase",seq:index+1,index});
  const result=worker.lookup(siteCid,()=>{});
  assert.equal(writes.filter(w=>w.cid).length,1);
  await emit({type:"site",lookup:1,index:0,end:false});
  assert.deepEqual(writes.at(-1),{cid:siteCid,index:1,lookup:2});
  await emit({type:"site",lookup:2,index:1,size:1,chunk:"Ag"});
  await emit({type:"site",lookup:2,index:1,end:true});
  assert.deepEqual([...new Uint8Array(await result)],[2]);
  await emit({type:"showcase",seq:3,index:1});
  const refused=assert.rejects(worker.lookup(siteCid,()=>{}));
  await emit({type:"site",lookup:3,index:0,end:false});
  await refused;
  assert.deepEqual(writes.filter(w=>w.cid).map(w=>w.index),[0,1,0]);
  await worker.close();
});
test("чужой маршрут, смена вкладки, неполный или слишком большой пакет отменяют чтение",async()=>{
  const {worker,emit}=await connectedWorker(false,()=>({changed:false,cids:[siteCid]}),false,true);
  await emit({type:"showcase",seq:1,index:0});
  let lookup=0;
  for(const payload of [{end:true},{size:72*1024*1024+1,chunk:"AA"},{index:3,end:true},{size:8,chunk:"AA"}]){
    let active=true;
    const refused=assert.rejects(worker.lookup(siteCid,()=>{if(!active)throw Error();}));
    if(payload.size===8)active=false;
    await emit({type:"site",lookup:++lookup,index:0,...payload});
    await refused;
  }
  await worker.close();
});
const idle=seq=>({type:"device",index:0,seq,token:null,receipt:null});
test("пустой опрос во время правки ждёт новое хранилище, срок Tor не продлевается",async()=>{
  const s=await connectedWorker(false,null,true);
  assert.equal(s.worker.hold(),false);
  await s.emit(idle(1));
  assert.ok(s.worker.hold());
  const expires=s.fresh.routes[0].expires;
  s.fresh.routes[0].expires+=60;
  s.fresh.routes[0].meet.startup.key="next";
  await s.emit(idle(2));
  assert.equal(s.writes.length,2);
  assert.ok(s.attach());
  assert.equal(s.worker.status().peers[0].expires,expires);
  assert.notEqual(s.worker.status().peers[0].state,"synced");
  s.scheduled.get(0)();
  await s.updated;
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(s.done(),"updated");
  assert.equal(s.writes.at(-1).packet,"alt-device-sync-v2.updated");
  assert.equal(s.worker.status().peers[0].state,"sending");
  assert.equal(s.worker.hold(),false);
  await s.worker.close();
});
test("при смене ключей, устройств, прав или вида правки нельзя сохранить канал своих устройств",async()=>{
  for(const change of [
    ...["key","client","server","auth","listen"].map(k=>s=>s.fresh.routes[0].meet[k]="changed"),
    s=>s.fresh.routes[0].expires--,s=>s.fresh.peers[0].own=false,s=>s.fresh.peers[0].issuer="other",
    s=>s.fresh.peers[0].device="other",s=>s.fresh.routes=[],s=>s.fresh.routes[0].deviceSync=false,
    s=>s.action.kind="person",s=>s.action.op="queue"]){
    const s=await connectedWorker(false,null,true);
    await s.emit(idle(1));
    assert.ok(s.worker.hold());change(s);
    assert.equal(s.attach(),false);
    await s.worker.close();
  }
});
test("блокировка закрывает отложенный опрос без квитанции, документ не ждёт разблокировки",async()=>{
  for(const token of [null,"alt-device-sync-v2.packet"]){
    const s=await connectedWorker(false,null,true);
    await s.emit(idle(1));
    assert.ok(s.worker.hold());
    await s.emit({...idle(2),token});
    if(token)assert.equal(s.attach(),false);
    await s.worker.close();
    assert.equal(s.writes.filter(w=>w.seq===2).length,0);
    assert.equal(s.done(),undefined);
  }
});

test("после потери квитанции привязки проверенный документ открывает ответ без перезапуска Tor",async()=>{
  const s=await connectedWorker(true,()=>true);
  assert.equal(s.worker.hold(),false);
  await s.emit({type:"incoming",seq:1,index:0,hash:"d".repeat(64),token:"verified"});
  assert.equal(s.writes.at(-1).ok,true);
  assert.ok(s.worker.hold());
  assert.ok(s.attach());
  await s.scheduled.get(0)();
  assert.deepEqual(s.writes.at(-1),{index:0,enqueue:s.job});
  await s.worker.close();
});

test("ошибка записи при незавершённой привязке не разрешает удержать канал",async()=>{
  const s=await connectedWorker(true,()=>{throw Error("disk");});
  await s.emit({type:"incoming",seq:1,index:0,hash:"d".repeat(64),token:"invalid"});
  assert.equal(s.writes.at(-1).ok,false);
  assert.equal(s.worker.hold(),false);
  await s.worker.close();
});

test("принимающая сторона сохраняет Tor только после подтверждения привязки",async()=>{
  const s=await connectedWorker(true);
  assert.equal(s.worker.hold(),false);
  await s.emit({type:"introAck",seq:1,index:0,hash:"c".repeat(64)});
  assert.equal(s.writes.at(-1).linked,true);
  assert.ok(s.worker.hold());
  assert.ok(s.attach());
  await s.scheduled.get(0)();
  assert.deepEqual(s.writes.at(-1),{index:0,enqueue:s.job});
  await s.worker.close();
});

test("подтверждённая отправка использует готовый канал и новое хранилище",async()=>{
  const s=await connectedWorker();
  assert.ok(s.worker.hold());
  assert.ok(s.attach());
  assert.equal(s.worker.hold(),false);
  await s.scheduled.get(0)();
  assert.deepEqual(s.writes[1],{index:0,enqueue:s.job});
  assert.equal(s.worker.status().peers[0].jobs[0].saved,false);
  await s.emit({type:"saved",seq:1,index:0,hash:s.job.hash,reused:true});
  assert.equal(s.done(),s.job.hash);
  assert.equal(s.worker.status().peers[0].jobs[0].saved,true);
  assert.equal(s.worker.status().peers[0].jobs[0].reused,true);
  assert.doesNotMatch(JSON.stringify(s.worker.status()),/permission|private|signed|onion/);
  await s.worker.close();
});

test("измерения доставки содержат только длительности и счётчики задания",async()=>{
  const expected={attempts:2,refreshes:2,spares:2,renewals:1,renewalWins:1,routeMs:50100,secureMs:834,receiptMs:1211};
  for(const [extra,ok] of [[{},true],[{attempts:0},false],[{receiptMs:-1},false],
    [{routeMs:"private"},false],[{renewals:3},false],[{renewalWins:2},false]]){
    const s=await connectedWorker();
    assert.ok(s.worker.hold()&&s.attach());
    await s.scheduled.get(0)();
    await s.emit({type:"saved",seq:1,index:0,hash:s.job.hash,timing:{...expected,...extra,host:"hidden.onion"}});
    const job=s.worker.status().peers[0].jobs[0];
    assert.equal(job.saved,true);
    assert.deepEqual(job.timing,ok?expected:undefined);
    if(ok){
      job.timing.routeMs=1;
      assert.deepEqual(s.worker.status().peers[0].jobs[0].timing,expected);
    }
    await s.worker.close();
  }
});

test("результат восстановления содержит только признаки успешной попытки",async()=>{
  const s=await connectedWorker();
  assert.ok(s.worker.hold());
  assert.ok(s.attach());
  await s.scheduled.get(0)();
  assert.equal(s.worker.status().peers[0].jobs[0].recovery,undefined);
  await s.emit({type:"saved",seq:1,index:0,hash:s.job.hash,refreshed:true,
    descriptor:"private-data",parallel:true,recovered:true,host:"hidden.onion"});
  const state=s.worker.status();
  const info=state.peers[0].jobs[0].recovery;
  assert.deepEqual(info,{descriptor:false,parallel:true,recovered:true});
  assert.doesNotMatch(JSON.stringify(state),/private-data|hidden|onion|token|hash/);
  info.recovered=false;
  assert.equal(s.worker.status().peers[0].jobs[0].recovery.recovered,true);
  await s.worker.close();
});

test("замена адресата, ключей, срока действия или содержимого исключает повторное использование",async()=>{
  for(const change of [s=>s.fresh.routes[0].host="other",s=>s.fresh.routes[0].cert="other",
    s=>s.fresh.routes[0].auth="new",s=>s.fresh.routes[0].expires=0,s=>s.fresh.routes[0].local.key="other",
    s=>s.fresh.peers[0].issuer="other",s=>s.fresh.peers[0].device="other",s=>s.action.id="other",
    s=>s.fresh.routes[0].jobs.push(s.job),s=>s.fresh.routes[0].meet={}]) {
    const s=await connectedWorker();
    assert.ok(s.worker.hold());change(s);
    assert.equal(s.attach(),false);
    await s.worker.close();
    assert.ok(!s.writes.some(row=>row.enqueue));
  }
});

test("закрытие до записи команды и истечение ожидания отменяют отправку",async()=>{
  for(const expired of [true,false]){
    const s=await connectedWorker();
    assert.ok(s.worker.hold());
    if(expired){
      s.scheduled.get(30000)();
      assert.equal(s.attach(),false);
    }else{
      assert.ok(s.attach());
      assert.equal(s.scheduled.has(30000),false);
    }
    await s.worker.close();
    await s.scheduled.get(0)?.();
    assert.ok(!s.writes.some(row=>row.enqueue));
  }
});

async function exchange({kind="intro",paired=false,expired=false,fail=false,sequence=1,reason,bootstrap,receipt,own=false,startup=false}={}){
  const expires=Math.floor(Date.now()/1000)+(expired?-1:600);
  const local={key:"local-secret",expires};
  const meet={offer:"opaque-offer",key:"meeting-secret"};
  if(startup)Object.assign(meet,{listen:startup!=="dial",startup:{key:"startup-secret",auth:"auth-secret"}});
  const route=paired?{index:0,host:"test-destination",local,jobs:[],expires}:{index:0,meet,expires,jobs:[]};
  const hash="c".repeat(64);
  const peer={issuer:"a".repeat(64),device:"b".repeat(64),local,remote:paired?"remote-secret":undefined,
    meeting:!paired,offer:meet.offer,jobs:reason?[{kind:"person",id:"d".repeat(64),hash,saved:false}]:[]};
  if(own){peer.own=true;delete peer.local;route.deviceSync=true;}
  if(reason)route.jobs=[{hash,token:"secret-token"}];
  if(receipt)peer.jobs.push({kind:"content",id:"fixture",hash,saved:true});
  const receipts=new Set(receipt==="current"?[peer.jobs[0]]:[]);
  const events=[...(bootstrap??[{type:"listening"}]),{type:kind,index:0,seq:sequence,hash,token:"secret-token",reason}];
  const snapshots=[];
  const writes=[],applied=[],signals=[];
  let start,finish,exited=false;
  const done=new Promise(resolve=>{finish=resolve;});
  const proc={
    stdin:{write:async data=>{writes.push(JSON.parse(data));},close:async()=>{}},
    stdout:{readString:async()=>{
      snapshots.push(worker.status());
      return events.length?JSON.stringify(events.shift())+"\n":"";
    }},
    wait:async()=>{exited=true;return {exitCode:0};}, kill:()=>assert.fail("Неожиданная остановка процесса"),
  };
  let readCount=0;
  const worker=runMailbox({
    routes:async()=>({routes:[readCount++?{...route,host:"test-destination",local,auth:"test-auth",cert:"test-cert"}:route],peers:[peer],receipts}),
    device:async(index,token,known)=>{
      applied.push({index,token,known});
      if(fail)throw Error("disk");
      return {packet:known?null:"alt-device-sync-v2.snapshot",version:"private-version",review:0,changed:!!token};
    },
    apply:async event=>{
      applied.push(event.type);
      if(fail)throw Error("disk");
      return kind==="intro"?"linked":true;
    },
  },{
    spawn:async()=>proc,
    after:(fn,delay)=>{if(delay===500)start=fn;else if(exited)finish();},
    guard:()=>{},cancel:()=>{},changed:()=>signals.push("changed"),failedRollback:()=>assert.fail(),
  });
  start();
  await done;
  const status=worker.status();
  await worker.close();
  assert.equal(writes.length>=1,true);
  return {status,applied,ack:writes[1],signals,snapshots,writes};
}
test("квитанция прежней версии материала не подтверждает изменение или отзыв",async()=>{
  for(const receipt of ["old","current"]){
    const {status}=await exchange({kind:"incoming",paired:true,receipt});
    const job=status.peers[0].jobs[0];
    assert.equal(job.saved,receipt==="current");
    assert.equal(job.outdated,receipt==="old");
    assert.doesNotMatch(JSON.stringify(job),/secret|hash|token/);
  }
});
test("панель видит только тип моста после подтверждения и очищает его после разрыва",async()=>{
  for(const transport of ["obfs4","webtunnel","snowflake"]){
    const {snapshots,status,applied}=await exchange({bootstrap:[
      {type:"bridge"},{type:"listening",transport,address:"secret.example.onion"},
    ]});
    assert.equal(snapshots[1].phase,"bridge");
    assert.equal(snapshots[1].transport,null);
    assert.equal(snapshots[2].phase,"listening");
    assert.equal(snapshots[2].transport,transport);
    assert.equal(status.transport,null);
    assert.deepEqual(applied,["intro"]);
    assert.doesNotMatch(JSON.stringify(snapshots),/secret|onion/);
  }
});
test("после выбора моста нельзя объявить обычный Tor или раскрыть адрес",async()=>{
  for(const bootstrap of [
    [],
    [{type:"bridge"}],
    [{type:"bridge"},{type:"policy"}],
    [{type:"bridge"},{type:"listening",transport:"obfs4"},{type:"policy"}],
    [{type:"listening"},{type:"closed"}],
    [{type:"bridge"},{type:"listening",transport:"obfs4"},{type:"listening"}],
    [{type:"bridge"},{type:"listening"}],
    [{type:"listening",transport:"obfs4"}],
    [{type:"bridge"},{type:"listening",transport:"secret.example.onion"}],
  ]){
    const {status,snapshots,applied}=await exchange({bootstrap});
    assert.equal(status.transport,null);
    assert.deepEqual(applied,[]);
    assert.doesNotMatch(JSON.stringify(snapshots),/secret|onion/);
  }
});
test("панель получает только краткий статус встречи и ни одного секрета",async()=>{
  const {status,applied,signals,ack}=await exchange();
  assert.deepEqual(Object.keys(status.peers[0]).sort(),["device","expires","issuer","jobs","state"]);
  assert.equal(status.peers[0].state,"linking");
  assert.doesNotMatch(JSON.stringify(status),/secret|offer|token|key|auth/);
  assert.deepEqual(applied,["intro"]);
  assert.deepEqual(signals,[]);
  assert.equal(ack.seq,1);
  assert.equal(ack.ok,true);
  assert.equal(ack.linked,true);
  assert.equal(ack.route.host,"test-destination");
  assert.equal(ack.route.meet,undefined);
  assert.deepEqual(ack.route.jobs,[]);
});
test("при отказе хранилища нет подтверждения привязки",async()=>{
  const result=await exchange({fail:true});
  assert.deepEqual(result.ack,{seq:1,ok:false,linked:false});
  assert.deepEqual(result.signals,[]);
});
test("статус показывает только известную причину сбоя без адреса, конверта и хеша",async()=>{
  for(const reason of ["route","secure","receipt","local","secret.example.onion"]){
    const {status}=await exchange({kind:"retry",paired:true,reason});
    assert.equal(status.peers[0].jobs[0].reason,reason.includes(".")?undefined:reason);
    assert.doesNotMatch(JSON.stringify(status),/secret|onion|token|hash/);
  }
});
test("встреча не даёт разрешения на приём или подтверждение оценок",async()=>{
  for(const kind of ["incoming","saved"]){
    const {ack,applied}=await exchange({kind});
    assert.equal(ack,undefined);
    assert.deepEqual(applied,[]);
  }
});
test("после завершения встречи события привязки не принимаются",async()=>{
  for(const options of [{paired:true},{paired:true,kind:"introAck"},{expired:true},{sequence:2}]){
    const {applied,ack}=await exchange(options);
    assert.equal(ack,undefined);
    assert.deepEqual(applied,[]);
  }
});
test("квитанция относится к отправленному пакету своей пары, сбой записи не подтверждается",async()=>{
  const token="alt-device-sync-v2.snapshot";
  const first={type:"device",index:0,seq:1,token,receipt:null};
  const receipt=createHash("sha256").update(token).digest("hex");
  const two=hash=>[{type:"listening"},first,{...first,seq:2,receipt:hash,token:null}];
  const ok=await exchange({own:true,bootstrap:two(receipt)});
  assert.deepEqual(ok.applied,[{index:0,token,known:null},{index:0,token:null,known:"private-version"}]);
  assert.equal(ok.writes[2].ok,true);
  assert.equal(ok.writes[2].packet,null);
  assert.equal(ok.status.peers[0].state,"synced");
  assert.doesNotMatch(JSON.stringify(ok.snapshots),/snapshot|secret|private-version/);
  const wrong=await exchange({own:true,bootstrap:two("0".repeat(64))});
  assert.equal(wrong.applied.length,1);
  assert.equal(wrong.writes[2].ok,false);
  const failed=await exchange({own:true,fail:true,bootstrap:[{type:"listening"},first]});
  assert.equal(failed.ack.ok,false);
  assert.deepEqual(failed.signals,[]);
});
test("временная встреча доступна только принимающей паре, статус не содержит ключей",async()=>{
  const first={type:"device",index:0,seq:1,token:null,receipt:null,startup:true};
  const boot=event=>[{type:"listening"},event];
  const ok=await exchange({own:true,startup:true,bootstrap:boot(first)});
  assert.equal(ok.applied.length,1);
  assert.equal(ok.status.peers[0].startup,true);
  assert.doesNotMatch(JSON.stringify(ok.snapshots),/secret/);
  for(const [enabled,value] of [[false,true],[true,1],[true,{}],[true,"secret"]]){
    const invalid=await exchange({own:true,startup:enabled,bootstrap:boot({...first,startup:value})});
    assert.deepEqual(invalid.applied,[]);
  }
});
test("обратное подключение начинает принимающая сторона, сама попытка не подтверждает синхронизацию",async()=>{
  const probe={type:"deviceProbe",index:0,attempt:1};
  const run=(own,startup)=>exchange({own,startup,bootstrap:[{type:"listening"},probe,{...probe,attempt:2}]});
  const ok=await run(true,true);
  assert.equal(ok.status.peers[0].probes,2);
  assert.equal(ok.status.peers[0].lastSeen,0);
  assert.equal(ok.status.peers[0].state,"connecting");
  assert.deepEqual(ok.applied,[]);
  for(const [own,startup] of [[false,true],[true,"dial"],[true,false]]){
    const invalid=await run(own,startup);
    assert.equal(invalid.status.peers[0].probes,undefined);
  }
});
test("устройство и контакт не могут подтверждать пакеты друг друга",async()=>{
  const first={type:"device",index:0,seq:1,token:"alt-device-sync-v2.example",receipt:null};
  for(const options of [{paired:true},{},{own:true,expired:true}]){
    const result=await exchange({...options,bootstrap:[{type:"listening"},first]});
    assert.equal(result.ack,undefined);
    assert.deepEqual(result.applied,[]);
  }
  const contact=await exchange({own:true,kind:"intro"});
  assert.equal(contact.ack,undefined);assert.deepEqual(contact.applied,[]);
});
test("принятая оценка даёт сигнал обновления без смены маршрута",async()=>{
  const {status,ack,signals}=await exchange({paired:true,kind:"incoming"});
  assert.equal(status.peers[0].state,"paired");
  assert.deepEqual(ack,{seq:1,ok:true,linked:false});
  assert.deepEqual(signals,["changed"]);
});

for(const mode of ["временный отказ","отзыв","запрет","постоянная ошибка","занято"])test("автокопия без второй передачи — "+mode,async t=>{
  globalThis.ChromeUtils={base64URLDecode:s=>Buffer.from(s,"base64url")};
  t.after(()=>delete globalThis.ChromeUtils);
  const saves=[];
  let checks=0;
  const s=await connectedWorker(false,e=>({cids:e.seq===2?[]:[siteCid]}),false,"replica",{
    verify:async()=>{checks++;},
    save:async(cid,car,current)=>{
      current();
      saves.push([...new Uint8Array(car)]);
      if(mode==="запрет")throw Error();
      if(mode!=="занято" && (saves.length===1 || mode==="постоянная ошибка"))throw Object.assign(Error(),{retryMirror:true});
    }
  });
  const seed={type:"seed",index:0,cid:siteCid,bytes:2};
  await s.emit({type:"showcase",seq:1,index:0});
  if(mode==="занято"){
    const opening=s.worker.lookup(siteCid,()=>{},"start");
    await t.waitFor(()=>assert.ok(s.writes.some(w=>w.select==="start")));
    await s.emit(seed);
    assert.ok(!s.writes.some(w=>w.mirror));
    await s.emit({type:"site",lookup:1,index:0,size:1,chunk:"Ag"});
    await s.emit({type:"site",lookup:1,index:0,end:true});
    await opening;
  }else await s.emit(seed);
  const {lookup}=s.writes.find(w=>w.mirror);
  await s.emit({type:"site",index:0,lookup,size:2,chunk:"AQI"});
  await s.emit({type:"site",index:0,lookup,end:true});
  if(mode==="отзыв")await s.emit({type:"showcase",index:0,seq:2});
  if(!["запрет","занято"].includes(mode)){
    s.scheduled.get(1500)();
    await new Promise(resolve=>setImmediate(resolve));
    if(mode==="постоянная ошибка"){
      s.scheduled.get(6000)();
      await new Promise(resolve=>setImmediate(resolve));
    }
  }
  assert.equal(s.writes.filter(w=>w.mirror).length,1);
  assert.equal(checks,1);
  const attempts=mode==="постоянная ошибка"?3:mode==="временный отказ"?2:1;
  assert.deepEqual(saves,Array.from({length:attempts},()=>[1,2]));
  const stats=s.worker.transfers();
  const success=mode==="временный отказ"||mode==="занято";
  assert.equal(stats.placedBytes,success?2:0);
  assert.equal(stats.copyWriteErrors??0,success?0:1);
  assert.equal(stats.copyRetries??0,mode==="отзыв"?1:attempts-1);
  await s.worker.close();
});

async function rateBlock(t,s,index,ms,options={}){
  const n=options.before??s.sent().length;
  const reply=options.reply??s.worker.lookup(siteCid,()=>{},["asset"]);
  await t.waitFor(()=>assert.equal(s.sent().length,n+1));
  const {lookup,index:actual}=s.sent().at(-1);
  assert.equal(actual,index);
  const chunk=Buffer.alloc(32768,options.corrupt?1:0).toString("base64url");
  s.advance(ms);
  for(let i=0;i<2;i++)await s.emit({type:"site",index,lookup,size:65536,chunk});
  await s.emit({type:"site",index,lookup,end:true});
  if(!options.corrupt)return reply;
  return {reply};
}

for(const mode of ["смена","тот же","близкие","срок","перегрузка","отзыв","повреждение","видео","новая скорость"])
test("измерение скорости по проверенным блокам — "+mode,async t=>{
  const s=await keeperPair(t);
  const fast=mode==="тот же"?1:0;
  const begin=await rateBlock(t,s,0,fast?800:100);
  assert.equal(begin.byteLength,65536);
  if(mode==="повреждение"){
    const {reply}=await rateBlock(t,s,1,1,{corrupt:true});
    assert.equal(s.worker.transfers().speedSamples,1);
    await rateBlock(t,s,0,110,{reply,before:2});
    assert.equal(s.worker.transfers().speedChoices,undefined);
    await s.worker.close();
    return;
  }
  await rateBlock(t,s,1,fast?100:mode==="близкие"?115:800);
  assert.equal(s.worker.transfers().speedSamples,2);
  if(mode==="перегрузка")await s.update(0,siteCid,"4",true);
  if(mode==="отзыв")await s.update(0,null);
  if(mode==="срок")s.advance(91000);
  const chosen=mode==="срок"?0:["близкие","перегрузка","отзыв"].includes(mode)?1:fast;
  const reply=mode==="видео"?s.worker.lookupVolume(siteCid,()=>{},["a","b"],async(data,cid,want)=>{
    assert.deepEqual(want,["a","b"]);
    assert.equal(data.byteLength,65536);
  }):undefined;
  await rateBlock(t,s,chosen,mode==="новая скорость"?4000:100,{reply});
  const stats=s.worker.transfers();
  if(["смена","тот же","видео","новая скорость"].includes(mode)){
    assert.equal(stats.speedChoices,1);
    assert.equal(stats.chosenKiBps,640);
    assert.equal(stats.alternativeKiBps,80);
    if(mode==="видео")assert.deepEqual(s.sent()[2].select,["a","b"]);
  }else assert.equal(stats.speedChoices,undefined);
  if(mode==="новая скорость"){
    await rateBlock(t,s,0,4000);
    await rateBlock(t,s,0,4000);
    await rateBlock(t,s,1,250);
  }
  assert.doesNotMatch(JSON.stringify(s.worker.transfers()),/bafyr|private-card|issuer|onion/);
  await s.worker.close();
});

for(const mode of ["один владелец","давний ответ","повторное объявление","отзыв во время чтения","молчание"])
test("условия измерения пропускной способности — "+mode,async t=>{
  const s=await keeperPair(t,mode==="один владелец"?"twoDevices":"reserve");
  await rateBlock(t,s,0,500);
  if(mode==="давний ответ")s.advance(11000);
  if(mode==="один владелец" || mode==="давний ответ"){
    await rateBlock(t,s,0,400);
  }else{
    const reply=s.worker.lookup(siteCid,()=>{},["asset"]);
    await t.waitFor(()=>assert.equal(s.sent().length,2));
    assert.equal(s.sent()[1].index,1);
    if(mode==="молчание"){
      await s.scheduled.get(6000)();
      assert.deepEqual(s.writes.filter(w=>w.cancel),[{lookup:2,cancel:true}]);
    }else{
      const chunk=Buffer.alloc(32768).toString("base64url");
      await s.emit({type:"site",lookup:2,index:1,size:65536,chunk});
      await s.scheduled.get(6000)();
      assert.equal(s.writes.filter(w=>w.cancel).length,0);
      await s.update(1,mode==="повторное объявление"?siteCid:null,"4");
      s.advance(20);
      await s.emit({type:"site",lookup:2,index:1,size:65536,chunk});
      await s.emit({type:"site",lookup:2,index:1,end:true});
    }
    if(mode==="повторное объявление"){
      assert.equal((await reply).byteLength,65536);
      assert.equal(s.sent().length,2);
    }else{
      assert.equal(s.worker.transfers().speedSamples,1);
      await rateBlock(t,s,0,300,{reply,before:2});
    }
  }
  assert.equal(s.worker.transfers().speedSamples,2);
  assert.equal(s.worker.transfers().speedChoices,undefined);
  await s.worker.close();
});
