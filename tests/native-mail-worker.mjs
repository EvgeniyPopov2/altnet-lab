// Узкая граница между процессом транспорта и панелью.
import {test} from "node:test";
import {createHash} from "node:crypto";
import assert from "node:assert/strict";
import {runMailbox} from "../browser/tor-browser/native/MailWorker.mjs";

async function connectedWorker(listeningForAck=false,apply,own=false){
  const action={op:"queue",issuer:"a".repeat(64),device:"b".repeat(64),kind:"content",id:"subject"};
  const job={token:"signed",hash:"c".repeat(64)};
  const peer={issuer:action.issuer,device:action.device,local:{key:"private"},jobs:[]};
  const route={index:0,local:peer.local,cert:"pin",auth:"permission",host:"onion",expires:Math.floor(Date.now()/1000)+100,jobs:[]};
  const snapshot={peers:[peer],routes:[route],receipts:new Set()};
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
  const runtime={spawn:async()=>child,guard:()=>{},changed:()=>{},failedRollback:()=>assert.fail(),
    after:(fn,delay)=>{scheduled.set(delay,fn);return delay;},cancel:id=>scheduled.delete(id)};
  const tick=()=>new Promise(resolve=>setImmediate(resolve));
  const emit=async event=>{release(JSON.stringify(event)+"\n");await tick();};
  const worker=runMailbox({routes:async()=>snapshot,device:async()=>({review:0,packet:null}),apply:event=>{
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
