// Служебный процесс для tests/attachment-six-lab.py. Синтетические данные в памяти.
import {readSync,writeSync} from "node:fs";
import {createHash} from "node:crypto";
import {attachmentCrypto,PART} from "../ui/altnet-ui/src/core/identity/attachmentCrypto";
import {keypair,fingerprint} from "../ui/altnet-ui/src/core/identity/accountCrypto";
import {refreshKeeperAvailability} from "../ui/altnet-ui/src/core/identity/keeperAvailability";
import {fileTransfer,peerTag} from "../ui/altnet-ui/src/core/identity/fileTransfer";
import {readRanges,routeLoad} from "../ui/altnet-ui/src/core/identity/rangeReader";
import {DownloadWindow,InterruptedRead} from "../ui/altnet-ui/src/core/identity/downloadWindow";
import {assemble,collectPair,recoverLane,stripeWidth} from "../ui/altnet-ui/src/core/identity/stripes";

function read(n) {
  const b=Buffer.alloc(n);
  for(let i=0;i<n;){
    const len=readSync(0,b,i,n-i);
    if(!len)throw Error("Конец входных данных");
    i+=len;
  }
  return b;
}
function write(b) {
  const bytes=Buffer.from(b);
  for(let i=0;i<bytes.length;)i+=writeSync(1,bytes,i,bytes.length-i);
}
async function main(){
  const cfg=JSON.parse(read(read(4).readUInt32BE()).toString());
  if(cfg.action==="identity"){
    const secret=await keypair();
    const id=await fingerprint(secret.x);
    write(JSON.stringify({secret,endpoint:{device:id,person:{id,profile:"fast",devices:[{id,key:secret.x}]}}}));
    return;
  }
  const {size,action,ids}=cfg;
  const unit=PART+16,w=stripeWidth(cfg.lanes??6),total=Math.ceil(size/PART);
  const fragments=(span)=>ids.map(i=>[i,read(span*w)]);
  if(action==="balance"){
    // Восемь ответов реальных служб. В первом плане резервные машины
    // отмечены как тарифицируемые, затем сравниваем равные условия.
    const devices=[0,1,2,3,4,5,8,9];
    const contacts=devices.map(j=>({id:ids[j],devices:[{id:ids[j]}]}));
    const tags=await Promise.all(contacts.map(({id})=>peerTag({id,device:id})));
    const signal=new AbortController().signal;
    const groups={strict:false,devices:{}};
    for(const j of [8,9])groups.devices[ids[j]]={network:0,machine:0,metered:true};
    globalThis.labAccount={
      getSnapshot:()=>({profiles:{fast:{id:ids[6],deviceId:ids[6],contacts}},
        reputation:{fast:contacts.map(({id})=>({kind:"person",id,mark:"trusted"}))}}),
      keeperGroups:async()=>groups,
      fileContact:()=>({owner:ids[6],signal,check:()=>{},box:{encode:async()=>({id:"a".repeat(64),bytes:new ArrayBuffer(size)})}})
    };
    const plans=[];
    const target=await peerTag({id:ids[7],device:ids[7]});
    globalThis.labRecords={linuxSites:true,batch:async(_,[{key,value}])=>{
      if(key==="reserveCapacity"&&value.target===target&&value.issuer===value.device){
        return [new TextEncoder().encode(JSON.stringify(cfg.rows[ids.indexOf(value.device)])).buffer];
      }
      if(key!=="send"||!value.stripe||!value.automatic||value.helpers.length!==8||
        Object.keys(value).some(k=>!["profile","issuer","device","automatic","stripe","helpers","id","bytes"].includes(k)))throw Error();
      const plan=value.helpers.map(t=>devices[tags.indexOf(t)]);
      if(plan.some(j=>j===undefined)||new Set(plan).size!==8)throw Error();
      plans.push(plan);
      return [new TextEncoder().encode("ok").buffer];
    }};
    const transfer=fileTransfer("fast",ids[7],ids[7],signal,"dm",undefined,true);
    await transfer.send(undefined,()=>{},"placement");
    groups.devices={};
    await transfer.send(undefined,()=>{},"placement");
    if(![8,9].every(j=>plans[0].slice(6).includes(j)&&plans[1].slice(0,6).includes(j)))throw Error();
    write(JSON.stringify({initial:plans[0],next:plans[1]}));
    return;
  }
  if(action==="place"){
    // Передаём ответы установленных клиентов по тому же контракту, что и панель.
    // Сначала проверяем назначение, затем send/receive ниже шифруют и сверяют весь файл.
    const contacts=ids.slice(0,6).map(id=>({id,devices:[{id}]}));
    const tags=await Promise.all(contacts.map(({id})=>peerTag({id,device:id})));
    const signal=new AbortController().signal;
    let groups={strict:false,devices:{}},selected;
    const target=await peerTag({id:ids[7],device:ids[7]});
    globalThis.labAccount={
      getSnapshot:()=>({profiles:{fast:{id:ids[6],deviceId:ids[6],contacts}},
        reputation:{fast:contacts.map(({id})=>({kind:"person",id,mark:"trusted"}))}}),
      keeperGroups:async()=>groups,
      fileContact:()=>({owner:ids[6],signal,check:()=>{},box:{encode:async()=>({id:"a".repeat(64),bytes:new ArrayBuffer(size)})}})
    };
    globalThis.labRecords={linuxSites:true,batch:async(_,[{key,value}])=>{
      if(key==="reserveCapacity"&&value.target===target&&value.issuer===value.device){
        const row=cfg.rows[ids.indexOf(value.device)];
        if(!row)throw Error();
        return [new TextEncoder().encode(JSON.stringify(row)).buffer];
      }
      if(key!=="send"||!value.stripe||!value.automatic||
        Object.keys(value).some(k=>!["profile","issuer","device","automatic","stripe","helpers","id","bytes"].includes(k)))throw Error();
      selected=value.helpers.map(t=>tags.indexOf(t));
      if(selected.length!==3||Math.min(...selected)<0||new Set(selected.map(j=>j>>1)).size!==3)throw Error();
      return [new TextEncoder().encode("ok").buffer];
    }};
    const transfer=fileTransfer("fast",ids[7],ids[7],signal,"dm",undefined,true);
    const check=()=>transfer.send(undefined,()=>{},"placement");
    await check();
    const auto=selected;
    groups={strict:true,devices:Object.fromEntries(contacts.map(({id},j)=>[id,{network:1+(j>>1),machine:0}]))};
    await check();
    const strict=selected;
    for(const device of Object.values(groups.devices))device.network=1;
    let refused=false;
    try{await check();}catch(e){if(!String(e).includes("Недостаточно хранителей"))throw e;refused=true;}
    if(!refused)throw Error();
    write(JSON.stringify({selected:auto,strict,refused,localHosts:3,profiles:6})+"\n");
    return;
  }
  if(action==="heal"){
    // Вне Firefox подменяем только хранилище тестовых контактов и IPC панели.
    // Реальные запросы выполняет установленный клиент в worker.py на каждой ВМ.
    const me=ids[cfg.self],source=ids[6],signal=new AbortController().signal;
    const contacts=ids.filter(id=>id!==me).map(id=>({id,device:id,devices:[{id}]}));
    globalThis.labAccount={
      getSnapshot:()=>({profiles:{fast:{id:me,deviceId:me,contacts}},
        reputation:{fast:[{kind:"person",id:source,mark:"trusted"}]}}),
      fileContact:()=>({signal,check:()=>{}})
    };
    globalThis.labRecords={linuxSites:true,batch:async(_,[{key,value}])=>{
      const {issuer,device,profile,bytes,...payload}=value;
      if(profile!=="fast"||issuer!==device||!ids.includes(issuer))throw Error();
      write(JSON.stringify({key,peer:ids.indexOf(issuer),payload,data:bytes?Buffer.from(bytes).toString("base64"):""})+"\n");
      const reply=JSON.parse(read(read(4).readUInt32BE()));
      if(!reply.ok)throw Error();
      return [Uint8Array.from(Buffer.from(reply.data,"base64")).buffer];
    }};
    const transfer=fileTransfer("fast",source,source,signal);
    const targets=new Map(await Promise.all(contacts.map(async c=>[await peerTag(c),c])));
    const [row]=await transfer.held(true);
    const misses=new Map(cfg.misses);
    const healed=await transfer.heal(row,targets,misses);
    write(JSON.stringify({healed,misses:[...misses]})+"\n");
    return;
  }
  if(action==="repair"){
    write(recoverLane(fragments(1),cfg.lost,6));
    return;
  }
  const box=attachmentCrypto(cfg.secret,cfg.me,cfg.peer,()=>{});
  const digest=createHash("sha256");
  if(action==="sendFilm"){
    const raw=read(size);
    const cid="cidv1-sha256-"+digest.update(raw).digest("hex");
    const writer=await box.writer(size,cid,"film",{scope:"dm",caption:"Тест видео",note:false});
    write(JSON.stringify({id:writer.id,header:writer.header})+"\n");
    for(let i=0;i<size;i+=PART*8)write(await writer.encrypt(raw.subarray(i,i+PART*8)));
    raw.fill(0);
    return;
  }
  if(action==="film"){
    // Список и первая выдача проходят через код клиента, включая отбор
    // разных ролей. Входное описание от автора здесь не подставляется.
    const ctrl=new AbortController(),signal=ctrl.signal;
    const contacts=ids.map(lane=>({id:String(lane+1).repeat(64),devices:[{id:String(lane+1).repeat(64)}]}));
    const sources=contacts.map((c,lane)=>({id:c.id,device:c.id,lane,lanes:6}));
    const waiting=new Map();
    const bridge=info=>{
      const msg=Buffer.from(JSON.stringify(info));
      const len=Buffer.alloc(5);len[0]=250;len.writeUInt32BE(msg.length,1);
      write(len);write(msg);
      const n=read(4).readUInt32BE();
      if(n>4*1024**2)throw Error();
      return Uint8Array.from(read(n)).buffer;
    };
    globalThis.labAccount={
      getSnapshot:()=>({profiles:{fast:{contacts}},reputation:{fast:contacts.map(c=>({id:c.id,kind:"person",mark:"trusted"}))}}),
      fileContact:()=>({box,signal,check:()=>signal.throwIfAborted()})
    };
    globalThis.labRecords={linuxSites:true,batch:async(_,[{key,value}])=>{
      if(key==="flow"){
        const {phase,bytes}=value;
        const data=bridge({phase,content:bytes?Buffer.from(bytes).toString("base64"):""});
        return [phase==="read"?data:JSON.parse(Buffer.from(data))];
      }
      const lane=sources.findIndex(p=>p.device===value.device),span=value.span??1;
      if(lane<0||waiting.has(lane)||waiting.size>=(key==="index"&&[...waiting.values()].every(w=>!w.span)?4:2)||
         (key!=="index"&&key!=="primeIndex"&&(key!=="pull"||value.id!==cfg.id)))throw Error();
      return [await new Promise(resolve=>{
        const prime=key==="primeIndex";
        if(prime&&(value.id||value.origin||value.part!==undefined))throw Error();
        const count=key==="index"||prime?0:span;
        waiting.set(lane,{resolve,span:count});
        write(Buffer.from([lane,count,value.part>>8,prime?1:value.part&255]));
      })];
    }};
    const transfer=fileTransfer("fast",cfg.peer.person.id,cfg.peer.device,signal,"dm",undefined,true);
    async function pump(answer){
      let finished=false;
      answer.then(()=>{finished=true},()=>{finished=true});
      while(!finished){
        await new Promise(resolve=>setImmediate(resolve));
        if(!waiting.size)continue;
        write(Buffer.from([255]));
        const code=read(1)[0],lane=code&127,job=waiting.get(lane);
        if(!job)throw Error();
        waiting.delete(lane);
        if(!job.span){
          const n=read(4).readUInt32BE();
          if(n>unit)throw Error();
          job.resolve(n?Uint8Array.from(read(n)).buffer:null);
        }else job.resolve(code>=128?"attachment-interrupted":Uint8Array.from(read(w*job.span)).buffer);
      }
      return answer;
    }
    // Два раунда фонового агента. Засекаем отдельно весь путь и ожидание
    // зрителя после открытия переписки. Идентификатор видео в запросы не входит.
    for(let i=0;i<(cfg.cold?0:2);i++){
      if(i)await new Promise(resolve=>setTimeout(resolve,2500));
      const count=await pump(refreshKeeperAvailability("fast",sources,signal,()=>true));
      if(count!==2)throw Error();
    }
    if(cfg.cold&&(!transfer.coldIndexBatch()||transfer.hasPreparedIndex()))throw Error();
    bridge({phase:"foreground",content:""});
    const warming=transfer.prepareVideoRoutes();
    let offer;
    // Повторный опрос, как у открытого списка в ContactFiles. В замер входят
    // все ожидания и неудачные запросы. Отправитель уже отключён.
    for(let poll=0;poll<4;poll++){
      if(poll)await new Promise(resolve=>setTimeout(resolve,15000));
      const items=await pump(transfer.list("list",false,async movies=>movies.some(m=>m.id===cfg.id)));
      offer=items.find(m=>m.id===cfg.id);
      if(offer&&new Set(offer.sources.map(s=>s.lane)).size>=4)break;
    }
    if(offer?.kind!=="film"||offer.size!==size||offer.delivery?.scope!=="dm")throw Error();
    const routes=await warming;
    if(routes.length>2)throw Error();
    bridge({phase:"indexed",content:"",partial:offer.partial===true,count:offer.sources.length,
      prepared:routes.filter(Boolean).length});
    const movie=await transfer.watch(offer);
    for(const [at,reserve,quality,stalled] of [[0,0,-1,false],[8.001,7,-1,false],[16.001,14,-1,false],
        [32.5,0,-1,false],[8.25,0,2,false],[16.001,1,-1,true]]){
      const part=await pump(movie.part(at,quality,{reserve,rate:1,stalled}));
      if(!(part.start<=at&&at<part.end&&part.bytes.length&&part.mime.includes("vp9")&&part.mime.includes("opus")))throw Error();
      bridge({phase:"frame",at,start:part.start,end:part.end,height:part.levels[part.quality],
        content:Buffer.from(part.bytes).toString("base64")});
    }
    movie.dispose();
    ctrl.abort();
    write(Buffer.from([253]));
    return;
  }
  if(action==="send"){
    const raw=Buffer.alloc(PART*8);
    for(let i=0;i<raw.length;i++)raw[i]=32+(i*17+(i>>10))%95;
    for(let pos=0;pos<size;pos+=raw.length)digest.update(raw.subarray(0,Math.min(raw.length,size-pos)));
    const cid="cidv1-sha256-"+digest.digest("hex");
    const writer=await box.writer(size,cid,"txt",{scope:"dm",caption:"Тест передачи",note:false});
    write(JSON.stringify({id:writer.id,header:writer.header})+"\n");
    for(let pos=0;pos<size;pos+=raw.length)write(await writer.encrypt(raw.subarray(0,Math.min(raw.length,size-pos))));
    raw.fill(0);
    return;
  }
  if(action!=="receive")throw Error();
  const meta=await box.inspect(cfg.id,cfg.header,false);
  if(meta.size!==size||meta.delivery?.caption!=="Тест передачи")throw Error();
  const decrypt=await box.reader(meta);
  // Сопоставляем прежние фиксированные пары с очередью из клиента.
  // В обоих случаях реальные чтения идут через установленный транспорт.
  const peers=ids.map(lane=>({lane,lanes:6,id:String(lane),device:String(lane)}));
  // Двоичный канал стенда. Генератор клиента сам задаёт смещения,
  // роли, порядок и паузы. Запись выдаём только после проверки GCM.
  if(cfg.schedule==="pipeline"){
    if(cfg.lanes!==6||peers.length!==6)throw Error();
    const waiting=new Map();
    let notify;
    const queue=readRanges({peers,from:0,total,lanes:6,window:new DownloadWindow(()=>{}),check:()=>{},
      load:routeLoad(new AbortController().signal,"fast"),
      read:(p,part,span)=>new Promise((resolve,reject)=>{
        if(waiting.has(p.lane)||waiting.size>=2)throw Error();
        waiting.set(p.lane,{resolve,reject,span});
        write(Buffer.from([p.lane,span,part>>8,part&255]));
        notify?.();
      })});
    let pos=0;
    for(;;){
      let ready=false;
      const next=queue.next();
      const finish=()=>{ready=true;notify?.();};
      next.then(finish,finish);
      while(!ready){
        await new Promise(resolve=>setImmediate(resolve));
        if(ready)break;
        if(!waiting.size){
          await new Promise(resolve=>{notify=resolve;});
          notify=undefined;
          continue;
        }
        write(Buffer.from([255]));
        const code=read(1)[0],lane=code&127,job=waiting.get(lane);
        if(!job)throw Error();
        waiting.delete(lane);
        if(code>=128)job.reject(new InterruptedRead());
        else job.resolve(Uint8Array.from(read(w*job.span)).buffer);
      }
      const result=await next;
      if(result.done)break;
      const {part,span,pair}=result.value;
      if(part!==pos)throw Error();
      const batch=assemble(pair,Math.min(span*PART,size-pos*PART)+16*span,6);
      for(let j=0;j<span;j++){
        const plain=await decrypt(pos+j,batch.slice(j*unit,(j+1)*unit));
        digest.update(plain);
        plain.fill(0);
      }
      write(Buffer.from([254,span]));
      write(batch);
      pos+=span;
    }
    if(waiting.size||pos!==total||"cidv1-sha256-"+digest.digest("hex")!==meta.cid)throw Error();
    write(Buffer.from([253]));
    return;
  }
  const times=new Map();
  const adaptive=["adaptive","routes"].includes(cfg.schedule)?new DownloadWindow(()=>{}):undefined;
  async function scheduled(span){
    if(cfg.lanes!==6||peers.length!==(cfg.schedule==="routes"?6:4))throw Error();
    const waiting=new Map();
    let notify;
    function fetch(p){
      if(waiting.has(p.lane)||waiting.size>=2)throw Error();
      write(Buffer.from([p.lane]));
      return new Promise((resolve,reject)=>{
        waiting.set(p.lane,{resolve,reject});
        notify?.();
      });
    }
    async function fixed(){
      const pair=[];
      for(let j=0;j<4;j+=2){
        const group=peers.slice(j,j+2);
        const data=await Promise.all(group.map(fetch));
        for(let n=0;n<2;n++)pair.push([group[n].lane,new Uint8Array(data[n])]);
      }
      return {pair,failed:new Set()};
    }
    const result=cfg.schedule==="fixed"?fixed():collectPair(peers,span,fetch,6,2,times,adaptive);
    let settled=false;
    const finish=()=>{settled=true;notify?.();};
    result.then(finish,finish);
    while(!settled){
      await new Promise(resolve=>setImmediate(resolve));
      if(settled)break;
      if(!waiting.size){
        // Во время паузы повторной попытки таймер должен сработать в Node.
        await new Promise(resolve=>{notify=resolve;});
        notify=undefined;
        continue;
      }
      if(adaptive)write(Buffer.from([255]));
      const code=read(1)[0],lane=code&127,done=waiting.get(lane);
      if(!done)throw Error();
      waiting.delete(lane);
      if(code>=128&&adaptive)done.reject(new InterruptedRead());
      else done.resolve(Uint8Array.from(read(w*span)).buffer);
    }
    const {pair,failed}=await result;
    if(failed.size||pair.length!==4||waiting.size)throw Error();
    return pair;
  }
  for(let pos=0;pos<total;){
    const span=adaptive?adaptive.span(total-pos):Math.min(8,total-pos);
    if(adaptive)write(Buffer.from([span]));
    const length=Math.min(span*PART,size-pos*PART)+16*span;
    const batch=assemble(cfg.schedule?await scheduled(span):fragments(span),length,cfg.lanes??6);
    for(let j=0;j<span;j++){
      const plain=await decrypt(pos+j,batch.slice(j*unit,(j+1)*unit));
      digest.update(plain);
      plain.fill(0);
    }
    write(batch);
    pos+=span;
    adaptive?.advance(w);
  }
  if("cidv1-sha256-"+digest.digest("hex")!==meta.cid)throw Error("Содержимое не совпало");
  write("OK");
}
main().catch(e=>{console.error(e.name);process.exitCode=1;});
