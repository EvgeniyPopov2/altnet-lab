// Три одноразовых профиля. SSH управляет сценарием, содержимое передаётся по выбранному маршруту.
import assert from "node:assert/strict";
import {createInterface} from "node:readline";
import {createServer,connect,isIPv6} from "node:net";
import {once} from "node:events";
import {randomUUID} from "node:crypto";
import {channelTargets} from "../ui/altnet-ui/src/core/communities/channelFiles";
import {jointFilms,jointTitle,jointEntry} from "../ui/altnet-ui/src/core/communities/jointFilms";
import {dutyPreview} from "../ui/altnet-ui/src/core/communities/server";
import {ticket} from "../ui/altnet-ui/src/core/communities/management";
import {previewGroup} from "../ui/altnet-ui/src/core/communities/preview";
import {hello,sentMirror,makeMirror,receiveMirror,keeperFor} from "../ui/altnet-ui/src/core/communities/keepers";
import {collectRelay,redeem} from "../ui/altnet-ui/src/core/communities/rooms";
import {collectBallot} from "../ui/altnet-ui/src/core/communities/council";
import {grant,receiveBoard} from "../ui/altnet-ui/src/core/communities/succession";
import {renameAccount,groupCommand,recoverAccount,invitation,updateInvitation,createAccount,communityData,lockAccount,roomExchange,unlockAccount} from "../ui/altnet-ui/src/core/identity/account";
import {applyEdit,activate,checkedStore,emptyRooms,enqueueText,hosted,mergeLetter,readyPacket,
  receiveBatch,snapshotFor,streamFor,boardFrom} from "../ui/altnet-ui/src/core/communities/rooms";
import {enrollGroup,watchRoom} from "../ui/altnet-ui/src/core/communities/groups";
import {defaults,eventRows,notify,reminders} from "../ui/altnet-ui/src/core/communities/alerts";
const tag="c123456789012345",peer=({person,device})=>({id:person.id,device});
let i,ips,profile,onion,port,session,owner,peers,server,s=emptyRooms();
let backup,recoveryCode,lastOld;
let helper,vault,secret,frozen,sidePort,sideOnion;
const packets=[],answers=[];
const host=()=>hosted(s,tag);
const edit=e=>{s=applyEdit(s,owner,tag,e);};
const move=m=>edit({op:"forum",channel:1,move:m});
const root=()=>peer(peers[0]);
const board=()=>boardFrom(s,tag,root());
function accept(socket){
  socket.on("error",()=>socket.destroy());
  const tor=profile==="anon",index=ips.indexOf(socket.remoteAddress);
  if(tor?socket.remoteAddress!=="127.0.0.1":index<1)return socket.destroy();
  socket.setTimeout(12000,()=>socket.destroy());
  let msg="";
  socket.on("data",chunk=>{
    msg+=chunk.toString("ascii");
    if(msg.length>60004)return socket.destroy();
    if(!msg.endsWith("\n"))return;
    const id=+msg[1];
    if(![1,2].includes(id)||(!tor&&id!==index))return socket.destroy();
    if(msg[0]==="B")return socket.end(packets[id]);
    if(msg[0]==="R"&&msg.startsWith("alt://community/v1/",2)){
      answers[id]=msg.slice(2,-1);return socket.end("ok");
    }
    socket.destroy();
  });
}
async function request(command,side){
  const address=side?sideOnion:onion;
  const tor=profile==="anon";
  const socket=connect(tor?{host:"127.0.0.1",port:9050}:{host:ips[side?1:0],localAddress:ips[i],family:6,port:side?sidePort:port});
  socket.setTimeout(35000,()=>socket.destroy(Error("timeout")));
  try{
    await once(socket,"connect");
    if(tor){
      assert(/^[a-z2-7]{56}\.onion$/.test(address));
      async function take(n){
        while(socket.readableLength<n){
          if(socket.destroyed||socket.readableEnded)throw Error("EOF");
          await once(socket,"readable");
        }
        return socket.read(n);
      }
      socket.write(Buffer.from([5,1,0]));assert((await take(2)).equals(Buffer.from([5,0])));
      socket.write(Buffer.from([5,1,0,3,address.length,...Buffer.from(address),1,187]));
      const resp=await take(4);
      assert(resp[0]===5&&resp[1]===0&&[1,4].includes(resp[3]));await take(resp[3]===1?6:18);
    }
    socket.write(command+"\n");
    let value="";
    for await(const buf of socket){value+=buf.toString("ascii");assert(value.length<=60000);}
    assert(value.length);return value;
  }finally{socket.destroy();}
}
async function wire(cmd,side=false){
  for(let n=0;;n++)try{return await request(cmd,side);}catch(e){
    if(n===3||profile!=="anon")throw e;
    await new Promise(resolve=>setTimeout(resolve,2500));
  }
}
function seal(j,packet){
  return roomExchange(session,profile,peers[j].person,peers[j].device,true,packet);
}
async function open(j,token){
  const {person,device}=peers[j];
  assert(!token.includes(tag)&&!token.includes("Орбита"));
  await assert.rejects(roomExchange(session,profile==="fast"?"anon":"fast",person,device,false,token));
  await assert.rejects(roomExchange(session,profile,person,device,false,token.slice(0,100)+(token[100]==="a"?"b":"a")+token.slice(101)));
  return roomExchange(session,profile,person,device,false,token);
}
async function persist(){
  const raw=JSON.stringify(checkedStore(s)),encoded=await communityData(session,profile,"write",raw,"channels");
  assert(!encoded.includes(tag)&&!encoded.includes("Орбита"));
  s=checkedStore(JSON.parse(await communityData(session,profile,"read",encoded,"channels")));
  assert.equal(JSON.stringify(s),raw);
}
async function publish(){
  for(const j of [1,2]){
    const p=peer(peers[j]),b=snapshotFor(host(),p);
    assert(!JSON.stringify(b).includes(peers[3-j].person.id));
    assert(!JSON.stringify(b).includes("book"));
    packets[j]=await seal(j,b);s=activate(s,p,b);
  }
  await persist();return true;
}
async function collect(j){
  const p=peer(peers[j]),packet=await open(j,answers[j]);
  const after=receiveBatch(s,owner,p,packet);
  assert.notEqual(after,s);s=after;
  assert.equal(receiveBatch(s,owner,p,packet),s);
}
async function step(q){
  if(q.op==="new"){
    i=q.index;ips=q.ips;profile=q.profile;
    assert(["fast","anon"].includes(profile)&&ips.every(ip=>isIPv6(ip)&&/^2[0-9a-f]{2}:/.test(ip)));
    const callsign="Орбита"+i;
    secret=randomUUID();
    ({session,vault,backup,recoveryCode}=await createAccount({name:"Участник",callsign,fastName:"Участник",fastCallsign:callsign,password:secret,deviceName:"Стенд"}));
    if(i===0){
      const previous=session;
      ({session,vault}=await renameAccount(previous,{profile,name:"Участник",callsign,showcase:{glyph:"wave",palette:"amber",bio:"",
        items:[{cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq",title:"#c123456789012347 ◈1a Клуб"}]}}));
      lockAccount(previous);
    }
    return {card:invitation(session,profile),person:session.personas[profile],device:session.deviceIds[profile]};
  }
  if(q.op==="setup"){
    peers=q.peers;
    if(i){onion=q.onion;port=q.port;return true;}
    owner={...peers[0].person,primary:true,deviceId:peers[0].device,contacts:peers.slice(1).map(x=>x.person)};
    edit({op:"group",group:{name:"Орбита",about:"Проверка",icon:5},create:true});
    edit({op:"channel",name:"Редакция",min:"moderator"});
    for(const j of [1,2])edit({op:"grant",peer:peer(peers[j]),role:j===1?"moderator":"writer"});
    move({kind:"topic",name:"Клуб",id:0,icon:2});
    const topic=host().forum.topics[0].id;
    move({kind:"poll",topic,title:"Когда",multi:false,options:["Пт","Сб"]});
    move({kind:"tasks",topic,title:"Сбор",items:["Зал","Музыка"]});
    await publish();
    server=createServer(accept);server.maxConnections=6;
    server.listen(profile==="anon"?0:17938,profile==="anon"?"127.0.0.1":ips[0]);
    await once(server,"listening");port=server.address().port;return port;
  }
  if(q.op==="server")return serverStage(q.stage);
  if(q.op==="autonomy")return autonomy(q);
  if(!i){
    if(q.op==="collect"){
      for(const j of [1,2])await collect(j);
      const f=host().forum;
      assert.deepEqual(f.polls[0].counts,q.round===1?[1,1]:[0,1]);
      assert(f.lists[0].items.every(x=>x.done)&&f.topics[0].pin);
      assert.equal(host().posts.length,q.round===1?2:1);
      if(q.round===2){move({kind:"lock",id:f.topics[0].id,value:true});move({kind:"close",id:f.polls[0].id});}
      return publish();
    }
    if(q.op==="quit"){
      await collect(2);
      assert.equal(snapshotFor(host(),peer(peers[2])).role,"removed");
      const stale=await open(1,answers[1]);
      edit({op:"grant",peer:peer(peers[1]),role:"reader"});
      assert.equal(receiveBatch(s,owner,peer(peers[1]),stale),s);
      packets[1]=await seal(1,snapshotFor(host(),peer(peers[1])));
      packets[2]=await seal(2,snapshotFor(host(),peer(peers[2])));
      return true;
    }
  }else if(q.op==="round"){
    const packet=await open(0,await wire("B"+i));
    s=mergeLetter(s,{...root(),packet});
    assert.equal(mergeLetter(s,{...root(),packet}),s);
    const b=board();
    if(q.round===4){
      assert(!s.streams?.length);
      assert.equal(b.role,i===1?"reader":"removed");
      assert(!b.channels.some(c=>c.name==="Редакция"));
      if(i===2)assert(!b.forum&&!b.posts.length&&!b.channels.length);
      return true;
    }
    assert.equal(b.channels.some(c=>c.name==="Редакция"),i===1);
    const {topics:[topic],polls:[p],lists:[l]}=b.forum;
    const push=(move,text="")=>{s=enqueueText(s,tag,root(),1,text,move?0:topic.id,move);};
    if(q.round===1){
      s=enrollGroup(s,root(),tag,b.epoch,true);
      s=activate(s,root(),{kind:"chat",tag,epoch:b.epoch,seq:1,entries:[]});
      s=watchRoom(s,{id:root().id,tag,channel:1},b.seq,{...defaults,mode:"mentions",keywords:"Клуб"});
      push({kind:"vote",id:p.id,choices:[i-1]});
      push({kind:"tick",id:l.id,index:i-1,done:true,rev:l.items[i-1].rev});
      if(i===1)push({kind:"pin",id:topic.id,value:true});
      else assert.throws(()=>push({kind:"lock",id:topic.id,value:true}));
      push(null,"Клуб · "+i);
    }else{
      assert.equal(streamFor(s,tag,root(),false).pending.length,0);
      assert(topic.pin&&l.items.every(x=>x.done)&&b.posts.length===(q.round===2?2:1));
      if(q.round===2){
        assert.deepEqual(p.mine,[i-1]);assert.deepEqual(p.counts,[1,1]);
        const messages=eventRows(b,1).filter(x=>!x.card);
        assert.equal(messages.length,1);assert(notify(s.watches[0].settings,messages[0],"Орбита"+i,new Date()));
        const erase={kind:"erase",id:b.posts.find(x=>x.text==="Клуб · 2").id};
        if(i===1)push(erase);else assert.throws(()=>push(erase));
        push({kind:"vote",id:p.id,choices:i===1?[1]:[]});
      }else{
        assert(p.closed&&topic.closed);assert.deepEqual(p.counts,[0,1]);assert.deepEqual(p.mine,i===1?[1]:[]);
        assert.throws(()=>push(null,"Закрытая тема"));
        if(i===1)return true;
        const quit={kind:"chat",tag,epoch:b.epoch,seq:b.chat+1,entries:[],quit:true};
        assert.equal(await wire("R"+i+await seal(0,quit)),"ok");return true;
      }
    }
    await persist();
    const batch=readyPacket(s,streamFor(s,tag,root(),false));
    assert.equal(await wire("R"+i+await seal(0,batch)),"ok");
    s=activate(s,root(),batch);
    return true;
  }
  throw Error("command");
}
async function offline(){
  if(server?.listening){
    if(i===1)sidePort=server.address().port;
    await new Promise((resolve,reject)=>server.close(err=>err?reject(err):resolve()));
    assert(!server.listening);
  }
  frozen=await communityData(session,profile,"write",JSON.stringify(s),"channels");
  s=undefined;lockAccount(session);
  await assert.rejects(communityData(session,profile,"read",frozen,"channels"));
  session=undefined;
  return true;
}
async function resume(){
  session=await unlockAccount(vault,secret);
  s=checkedStore(JSON.parse(await communityData(session,profile,"read",frozen,"channels")));
  if(!i||i===1&&sidePort){
    server=createServer(accept);server.maxConnections=6;
    server.listen(i?sidePort:port,profile==="anon"?"127.0.0.1":ips[i]);await once(server,"listening");
  }
  return true;
}
async function autonomy(q){
  const me=j=>peer(peers[j]),other=3-i;
  const view=()=>({...peers[i].person,primary:true,deviceId:me(i).device,contacts:peers.filter((_,idx)=>idx!==i).map(x=>x.person)});
  const operate=cmd=>groupCommand(session,profile,view(),s,cmd,p=>peers.find(x=>x.person.id===p.id).person);
  const readBoard=async()=>{
    const packet=await open(0,await wire("B"+i));
    s=mergeLetter(s,{...root(),packet});
    return board();
  };
  const toOwner=async()=>{
    const b=readyPacket(s,streamFor(s,tag,root(),false));
    assert(b);
    assert.equal(await wire("R"+i+await seal(0,b)),"ok");
    s=activate(s,root(),b);
    return b;
  };
  const save=v=>communityData(session,profile,"write",v,"channel-history");
  const receive=async token=>{
    const incoming=await open(other,token);
    assert.equal(incoming.kind,"mirror");
    const noRestore=()=>assert.fail("Unexpected restore");
    const next=await receiveMirror(s,me(other),incoming,noRestore);
    assert.notEqual(s,next);
    s=next;
    assert.equal(s,await receiveMirror(s,me(other),incoming,noRestore));
  };
  if(q.stage.startsWith("council"))return councilStage(q.stage,me,view,operate);
  switch(q.stage){
    case "reopenWriter":{
      edit({op:"pause",peer:me(2),minutes:0});return publishMesh();
    }
    case "prepareShift":{
      await readBoard();
      assert.equal(streamFor(s,tag,root(),false).pending.length,0);
      if(i===2)lastOld=board();
      return true;
    }
    case "offlineBan":{
      const b=board(),post=b.posts.find(x=>x.text==="План 0");
      assert(post.restrictable&&post.subject);
      s=enqueueText(s,tag,root(),1,"",0,undefined,{kind:"restrict",id:post.id,revision:b.desk.revision,minutes:5});
      const k=keeperFor(s,tag,root(),me(2)),m=await makeMirror(s,k,save,batch=>seal(0,batch));
      assert(m.entries.some(e=>e.control?.kind==="restrict")&&m.parcel);
      packets[2]=await seal(2,m);s=sentMirror(s,me(2),m);return true;
    }
    case "observeBan":{
      await receive(await wire("B2",true));
      await persist();
      assert.throws(()=>enqueueText(s,tag,root(),1,"Не должно пройти"));
      assert(!channelTargets(s,view(),root(),tag,1).find(p=>p.id===root().id).canSend);
      return true;
    }
    case "recordBan":{
      await collect(1);
      assert(host().members.find(m=>m.id===me(2).id).pause.until>Date.now());
      edit({op:"pause",peer:me(2),minutes:0});return publishMesh();
    }
    case "handoff":{
      const target=me(i===0?1:0);
      const cmd={op:"handoff",tag,mode:q.mode,version:host().seq,target};
      const next=await operate(cmd);
      s=next.state;
      await assert.rejects(operate(cmd));
      assert.throws(()=>edit({op:"post",channel:1,text:"Устаревший управляющий"}));
      await persist();
      const p=snapshotFor(host(),target);
      assert(p.offer&&JSON.parse(p.offer).room);
      const token=await seal(i===0?1:0,p);
      if(i===0)packets[1]=token;
      else assert.equal(await wire("R1"+token),"ok");
      return true;
    }
    case "take":{
      const j=i===0?1:0,b=await open(j,i===0?answers[1]:await wire("B1"));
      s=await receiveBoard(s,profile,view(),me(j),b);
      const cmd={op:"takeGroup",tag,peer:me(j)};
      s=(await operate(cmd)).state;
      owner=view();
      assert(grant(host().authority).mode===q.mode);
      await assert.rejects(operate(cmd));
      assert(host().posts.some(p=>p.text==="План 0"));
      assert(host().forum.polls.every(p=>p.closed)&&host().book.every(r=>!r.votes.length));
      assert(!JSON.parse(b.offer).room.reports&&!JSON.parse(b.offer).room.log);
      if(q.mode==="return"){
        assert(host().reports.length===1&&host().reports[0].state==="erase"&&host().log.some(l=>l.action==="shift"));
      }else assert(!host().reports);
      assert(!host().passes&&!host().members.some(m=>m.office));
      if(q.mode==="shift")await assert.rejects(operate({op:"handoff",tag,target:me(2),mode:"transfer",version:host().seq}));
      edit({op:"post",channel:1,text:"Управление "+q.mode});
      const b2=snapshotFor(host(),me(2));packets[2]=await seal(2,b2);
      s=activate(s,me(2),b2);
      if(i===0)packets[1]=await seal(1,snapshotFor(host(),me(1)));
      await persist();return true;
    }
    case "follow":{
      const j=q.mode==="return"?0:1,b=await open(j,await wire("B"+i,!!j));
      assert(grant(b.authority).mode===q.mode);
      const previous=s;
      s=await receiveBoard(s,profile,view(),me(j),b);
      assert.notEqual(s,previous);
      assert(b.posts.some(p=>p.text==="Управление "+q.mode));
      assert.equal(boardFrom(s,tag,me(j)),b);
      s=enrollGroup(s,me(j),tag,b.epoch,true);
      if(i===2&&j===1){
        assert(!boardFrom(s,tag,me(0)));
        assert.equal(await receiveBoard(s,profile,view(),me(0),{...lastOld,seq:b.seq+9000,expires:b.expires+9000}),s);
        if(q.mode==="shift"){
          s=activate(s,me(1),{kind:"chat",tag,epoch:b.epoch,seq:1,entries:[]});
          s=enqueueText(s,tag,me(1),1,"Новому управляющему");
          const packet=readyPacket(s,streamFor(s,tag,me(1),false));
          assert.equal(await wire("R2"+await seal(1,packet),true),"ok");
        }
      }
      await persist();return true;
    }
    case "acting":{
      await collect(2);
      assert(host().posts.some(p=>p.text==="Новому управляющему"));
      edit({op:"pause",peer:me(2),minutes:60});
      packets[2]=await seal(2,snapshotFor(host(),me(2)));
      return true;
    }
    case "during":{
      const b=await open(1,await wire("B2",true));
      s=await receiveBoard(s,profile,view(),me(1),b);
      assert(b.access.until>Date.now()&&b.posts.some(p=>p.text==="Новому управляющему"));
      assert.throws(()=>enqueueText(s,tag,me(1),1,"Нельзя"));
      return true;
    }
    case "loss":{
      const {file,code}=await operate({op:"saveGroup",tag});
      assert(!file.includes(tag)&&!file.includes("План")&&!file.includes(code));
      const restore={op:"recoverGroup",file,code};
      await assert.rejects(operate(restore));
      const old=me(i),count=host().posts.length;
      lockAccount(session);session=undefined;s=emptyRooms();
      const recovered=await recoverAccount({backup,recoveryCode,password:randomUUID(),deviceName:"Смена"});
      session=recovered.session;
      assert(session.deviceIds[profile]!==old.device&&session.personas[profile].id===old.id);
      peers[i]={card:invitation(session,profile),person:session.personas[profile],device:session.deviceIds[profile]};
      await assert.rejects(operate({...restore,code:"ALT-G1-"+"A".repeat(43)}));
      s=(await operate(restore)).state;
      await assert.rejects(operate(restore));
      owner=view();assert(host().posts.length===count);
      edit({op:"post",channel:1,text:"Управление recover"});
      packets[2]=await seal(2,snapshotFor(host(),me(2)));
      await persist();return peers[i];
    }
    case "newCard":{
      const old=peers[1];
      assert(q.card.person.id===old.person.id&&q.card.person.devices.some(d=>d.id===old.device&&d.revoked));
      const token=await wire("B2",true);
      await assert.rejects(open(1,token));
      const fresh=await updateInvitation(old.card,q.card.card,profile);
      const oldBoard=boardFrom(s,tag,peer(old));
      peers[1]={person:fresh,device:q.card.device};
      const b=await open(1,token);
      s=await receiveBoard(s,profile,view(),me(1),b);
      assert(!boardFrom(s,tag,peer(old))&&boardFrom(s,tag,me(1)).posts.some(p=>p.text==="Управление recover"));
      assert(oldBoard&&oldBoard.authority);
      assert.equal(await receiveBoard(s,profile,view(),peer(old),{...oldBoard,seq:b.seq+9000,expires:b.expires+9000}),s);
      return true;
    }
    case "ticket":{
      edit({op:"issue",peer:me(2),role:"writer",nonce:randomUUID(),minutes:60});
      const t=ticket(host(),host().passes[0]);
      packets[2]=await seal(2,t);
      assert(!packets[2].includes("Орбита"));
      return true;
    }
    case "claim":{
      const claim=await wire("B2"),t=await open(0,claim);
      assert(t.kind==="ticket"&&t.role==="writer"&&!t.posts&&t.expires>Date.now());
      const b={kind:"chat",claim,tag,epoch:t.epoch,seq:Date.now(),entries:[]};
      assert.equal(await wire("R2"+await seal(0,b)),"ok");
      return true;
    }
    case "grant":{
      const p=await open(2,answers[2]);
      const t=await roomExchange(session,profile,peers[2].person,peers[2].device,true,p.claim);
      s=redeem(s,owner,me(2),p,t);
      assert.equal(s,redeem(s,owner,me(2),p,t));
      assert.equal(host().log.filter(l=>l.action==="claim").length,1);
      for(const j of [1,2])edit({op:"grant",peer:me(j),role:j===1?"moderator":"writer",mesh:true});
      edit({op:"policy",role:"writer",allow:["post","tick","vote","tasks"]});
      edit({op:"pause",peer:me(2),minutes:60});
      return publishMesh();
    }
    case "muted":{
      const b=await readBoard();
      s=enrollGroup(s,root(),tag,b.epoch,true);
      s=activate(s,root(),{kind:"chat",tag,epoch:b.epoch,seq:1,entries:[]});
      assert.throws(()=>enqueueText(s,tag,root(),1,"Пауза"));
      const n=Date.now();
      const p={kind:"chat",tag,epoch:b.epoch,seq:n,entries:[{id:n,channel:1,text:"Пауза",policy:b.access.revision}]};
      assert.equal(await wire("R2"+await seal(0,p)),"ok");
      return true;
    }
    case "release":{
      await collect(2);
      assert(host().members.find(x=>x.id===me(2).id).declined);
      assert(!host().posts.some(p=>p.text==="Пауза"));
      edit({op:"pause",peer:me(2),minutes:0});
      move({kind:"topic",name:"Поход",id:0,icon:3});
      const topic=host().seq;
      move({kind:"tasks",topic,title:"Связь",items:["Карта","Аптечка"]});
      move({kind:"poll",topic,title:"День",options:["Пн","Вт"],multi:false});
      return publishMesh();
    }
    case "join":{
      const b=await readBoard();
      if(i===1){
        s=enrollGroup(s,root(),tag,b.epoch,true);
        s=activate(s,root(),{kind:"chat",tag,epoch:b.epoch,seq:1,entries:[]});
      }else assert.throws(()=>enqueueText(s,tag,root(),1,"",0,{kind:"poll",topic:0,title:"Нет прав",options:["1","2"],multi:false}));
      const h=hello(s,tag,root(),me(other));s=sentMirror(s,me(other),h);
      if(i===1){
        packets[2]=await seal(2,h);
        server=createServer(accept);server.maxConnections=4;
        server.listen(profile==="anon"?0:17938,profile==="anon"?"127.0.0.1":ips[1]);
        await once(server,"listening");return server.address().port;
      }
      sidePort=q.port;sideOnion=q.onion;
      await receive(await wire("B2",true));
      assert.equal(await wire("R2"+await seal(1,h),true),"ok");
      return true;
    }
    case "match":await receive(answers[2]);return true;
    case "sleep":return offline();
    case "resume":return resume();
    case "send":{
      const b=board(),t=b.forum.topics.at(-1),l=b.forum.lists.at(-1),p=b.forum.polls.at(-1);
      s=enqueueText(s,tag,root(),1,"Поход "+i,t.id);
      s=enqueueText(s,tag,root(),1,"",0,{kind:"tick",id:l.id,index:i-1,rev:l.items[i-1].rev,done:true});
      if(i===1){
        s=enqueueText(s,tag,root(),1,"",0,{kind:"pin",id:t.id,value:true});
        s=enqueueText(s,tag,root(),b.channels.find(c=>c.name==="Редакция").id,"Для модератора");
      }else s=enqueueText(s,tag,root(),1,"",0,{kind:"vote",id:p.id,choices:[1]});
      const k=keeperFor(s,tag,root(),me(other)),m=await makeMirror(s,k,save,batch=>seal(0,batch));
      assert(m.parcel&&!m.entries.some(e=>e.move?.kind==="vote")&&!JSON.stringify(m).includes("Для модератора"));
      await assert.rejects(roomExchange(session,profile,peers[other].person,peers[other].device,true,m.parcel.token));
      s=sentMirror(s,me(other),m);
      if(i===1)packets[2]=await seal(2,m);
      else{
        await receive(await wire("B2",true));
        assert.equal(await wire("R2"+await seal(1,m),true),"ok");
      }
      return true;
    }
    case "preview":{
      if(i===1)await receive(answers[2]);
      const k=keeperFor(s,tag,root(),me(other));
      assert(k.parcels.length&&k.saved.some(e=>e.text==="Поход "+other));
      await assert.rejects(open(other,k.parcels[0].token));
      await persist();
      const view=previewGroup(s,board(),root(),[me(other)],Date.now());
      assert(view.feed.forum.lists.at(-1).items.every(x=>x.done)&&view.feed.forum.topics.at(-1).pin);
      assert.equal(board().forum.polls.at(-1).total,0);
      return true;
    }
    case "receipt":{
      const k=keeperFor(s,tag,root(),me(2));
      const m=await makeMirror(s,k,save,batch=>seal(0,batch));
      assert(m.receivedParcel);
      s=sentMirror(s,me(2),m);
      packets[2]=await seal(2,m);return true;
    }
    case "second":{
      await receive(await wire("B2",true));
      const k=keeperFor(s,tag,root(),me(1));
      assert(k.ackedParcel);
      for(let j=0;j<6;j++)s=enqueueText(s,tag,root(),1,"План "+j);
      const m=await makeMirror(s,k,save,batch=>seal(0,batch));
      assert.equal(m.parcel.after,k.ackedParcel);
      s=sentMirror(s,me(1),m);
      assert.equal(await wire("R2"+await seal(1,m),true),"ok");
      return true;
    }
    case "store":{
      await receive(answers[2]);
      const k=keeperFor(s,tag,root(),me(2));
      assert.equal(k.parcels.length,2);
      assert.equal(k.saved.filter(e=>e.text.startsWith("План ")).length,6);
      await persist();return true;
    }
    case "original":assert(!(await toOwner()).relay);return true;
    case "ack":await collect(1);return publishMesh();
    case "courier":await readBoard();assert((await toOwner()).relay);return true;
    case "reconcile":{
      const b=await open(1,answers[1]);
      const read=(author,token)=>open(author.id===me(2).id?2:1,token);
      const old=s;
      s=await collectRelay(s,owner,me(1),b,read);
      assert.notEqual(s,old);
      assert.equal(await collectRelay(s,owner,me(1),b,read),s);
      assert.equal(host().posts.filter(x=>x.text.startsWith("Поход ")).length,2);
      assert.equal(host().posts.filter(x=>x.text.startsWith("План ")).length,q.count);
      assert(host().forum.lists.at(-1).items.every(x=>x.done));
      assert.deepEqual(host().forum.polls.at(-1).counts,[0,1]);
      for(const action of ["claim","pause","resume","policy","denied","pin"])assert(host().log.some(l=>l.action===action));
      return publishMesh();
    }
    case "extra":{
      const name="Маяк";
      helper=(await createAccount({name,callsign:name,fastName:name,fastCallsign:name,password:randomUUID(),deviceName:"Стенд"})).session;
      return {person:helper.personas[profile],device:helper.deviceIds[profile]};
    }
    case "admissions":{
      peers.push(q.extra);
      owner={...owner,contacts:[...owner.contacts,q.extra.person]};
      edit({op:"delegate",peer:me(1),allow:["admit","review","restrict"]});
      edit({op:"issue",peer:me(3),role:"writer",review:true,minutes:60,nonce:randomUUID()});
      packets[2]=await seal(3,ticket(host(),host().passes[0]));
      return true;
    }
    case "applicant":{
      const claim=await wire("B2");
      await assert.rejects(open(0,claim));
      const exchange=(send,value)=>roomExchange(helper,profile,peers[0].person,root().device,send,value);
      const t=await exchange(false,claim);
      assert(t.review&&t.kind==="ticket");
      const b={kind:"chat",claim,tag,epoch:t.epoch,seq:Date.now(),entries:[]};
      assert.equal(await wire("R2"+await exchange(true,b)),"ok");
      return true;
    }
    case "pending":{
      const p=await open(3,answers[2]);
      const t=await roomExchange(session,profile,peers[3].person,peers[3].device,true,p.claim);
      s=redeem(s,owner,me(3),p,t);
      assert.equal(s,redeem(s,owner,me(3),p,t));
      assert(!host().members.some(m=>m.id===me(3).id));
      const desk=snapshotFor(host(),me(1)).desk;
      assert.equal(desk.requests.length,1);
      assert(!JSON.stringify(desk).includes(me(3).id));
      assert(!snapshotFor(host(),me(2)).desk);
      return publishMesh();
    }
    case "admit":{
      const b=await readBoard(),d=b.desk;
      assert.equal(d.requests[0].name,"Маяк");
      s=enqueueText(s,tag,root(),1,"",0,undefined,{kind:"admit",id:d.requests[0].id,accept:true,revision:d.revision});
      await toOwner();return true;
    }
    case "accepted":{
      await collect(1);
      assert.equal(snapshotFor(host(),me(3)).role,"writer");
      assert(!host().passes.length);
      // Вторая должность выдана только владельцем. Её набор прав отличается.
      edit({op:"grant",peer:me(3),role:"moderator"});
      edit({op:"delegate",peer:me(3),allow:["admit"]});
      assert.equal(host().members.filter(m=>m.office).length,2);
      edit({op:"guard",strict:true});
      return publishMesh();
    }
    case "flood":{
      const b=await readBoard();
      assert(!b.desk&&b.strict);
      for(const text of ["Реклама","РЕКЛАМА","Не должно пройти"])s=enqueueText(s,tag,root(),1,text);
      await toOwner();return true;
    }
    case "guarded":{
      await collect(2);
      assert(host().log.some(l=>l.action==="spam"));
      assert(host().members.find(m=>m.id===me(2).id).pause.until>Date.now());
      assert.equal(host().posts.filter(p=>p.text.toLowerCase()==="реклама").length,1);
      const log=host().log;
      const refusals=log.filter(l=>l.action==="denied"&&l.actor===me(2).id);
      assert(refusals.length>0&&refusals.every((l,j)=>!j||l.at-refusals[j-1].at>=60000));
      const muted=channelTargets(s,owner,root(),tag,1).find(x=>x.id===me(2).id);
      assert(muted.canSend&&!muted.canReceive);
      assert(!host().posts.some(p=>p.text==="Не должно пройти"));
      const b=snapshotFor(host(),me(3));
      s=activate(s,me(3),b);
      packets[2]=await seal(3,b);
      return true;
    }
    case "complain":{
      const exchange=(send,value)=>roomExchange(helper,profile,peers[0].person,root().device,send,value);
      const packet=await exchange(false,await wire("B2"));
      assert.deepEqual(packet.desk.allow,["admit"]);
      let state=mergeLetter(emptyRooms(),{...root(),packet});
      state=activate(state,root(),{kind:"chat",tag,epoch:packet.epoch,seq:1,entries:[]});
      const post=packet.posts.find(p=>p.text==="Реклама");
      state=enqueueText(state,tag,root(),1,"",0,undefined,{kind:"report",id:post.id,reason:"spam"});
      const batch=readyPacket(state,streamFor(state,tag,root(),false));
      assert.equal(await wire("R2"+await exchange(true,batch)),"ok");return true;
    }
    case "privateReport":{
      const p=await open(3,answers[2]);
      s=receiveBatch(s,owner,me(3),p);
      assert.equal(receiveBatch(s,owner,me(3),p),s);
      assert.equal(host().reports.length,1);
      const d=snapshotFor(host(),me(1)).desk;
      assert(d.reports.length===1&&!JSON.stringify(d).includes(me(3).id));
      assert(!d.reports[0].by&&!snapshotFor(host(),me(2)).receipts);
      assert.equal(snapshotFor(host(),me(3)).desk.reports.length,0);
      return publishMesh();
    }
    case "quiet":{
      const b=await readBoard();
      const meHere={...peers[2].person,deviceId:me(2).device,contacts:[peers[0].person]};
      const dest=channelTargets(s,meHere,root(),tag,1).find(x=>x.id===root().id);
      assert(b.access.until>Date.now()&&dest.canReceive&&!dest.canSend&&!b.desk&&!b.receipts);
      assert(!JSON.stringify(b).includes("Маяк"));
      return true;
    }
    case "moderate":{
      const d=(await readBoard()).desk;
      assert.equal(d.reports[0].reason,"spam");
      s=enqueueText(s,tag,root(),1,"",0,undefined,{kind:"review",id:d.reports[0].id,revision:d.revision,result:"erase"});
      await toOwner();return true;
    }
    case "revoked":{
      edit({op:"delegate",peer:me(1),allow:[]});
      await collect(1);
      assert(host().reports[0].state==="open"&&host().posts.some(p=>p.text==="Реклама"));
      edit({op:"delegate",peer:me(1),allow:["review","restrict"]});
      return publishMesh();
    }
    case "resolved":{
      await collect(1);
      assert(!host().posts.some(p=>p.text==="Реклама")&&host().reports[0].state==="erase");
      for(const action of ["delegate","request","approve","spam","report","revoke","uphold"])assert(host().log.some(l=>l.action===action));
      packets[2]=await seal(3,snapshotFor(host(),me(3)));
      await persist();return true;
    }
    case "receiptReport":{
      const b=await roomExchange(helper,profile,peers[0].person,root().device,false,await wire("B2"));
      assert.equal(b.receipts[0].state,"erase");
      assert(!b.reports&&!b.log&&!b.posts.some(p=>p.text==="Реклама"));
      lockAccount(helper);helper=undefined;
      return true;
    }
    case "finish":{
      const b=await readBoard();
      assert.equal(streamFor(s,tag,root(),false).pending.length,0);
      const k=keeperFor(s,tag,root(),me(other));
      assert.equal(k.saved.length,0);
      assert(!k.parcels?.length);
      assert.equal(b.posts.filter(x=>x.text.startsWith("План ")).length,6);
      assert(b.forum.lists.at(-1).items.every(t=>t.done));
      assert.deepEqual(b.forum.polls.at(-1).counts,[0,1]);
      assert(!b.log&&!b.policy&&!b.passes&&!b.book);
      if(i===2)assert(!JSON.stringify(b).includes("Для модератора"));
      return true;
    }
  }
  throw Error("stage");
}
// Вторая группа с отдельным советом. Меняем только часы тестового процесса,
// сетевые входы, таймеры, ОС и проверка подписей работают как обычно.
async function councilStage(stage,me,view,operate){
  const tag="c123456789012346",h=()=>hosted(s,tag),b=()=>boardFrom(s,tag,me(0));
  const change=e=>{s=applyEdit(s,view(),tag,e);};
  const action=async cmd=>{
    const result=await operate({tag,version:(i?b():h()).seq,...cmd});
    s=result.state;return result;
  };
  const publish=async()=>{
    for(const j of [1,2]){
      const board=snapshotFor(h(),me(j));
      packets[j]=await seal(j,board);
      s=activate(s,me(j),board);
    }
    await persist();return true;
  };
  const receive=async()=>{
    const packet=await open(0,await wire("B"+i));
    s=await receiveBoard(s,profile,view(),me(0),packet);
    assert(b().council.seat.index===i-1&&!b().book&&!b().log);
    s=enrollGroup(s,me(0),tag,b().epoch,true);
    await persist();
  };
  const ballot=async(decision,j)=>{
    const {recipient,ballot}=await action({op:"voteCouncil",root:me(0),decision,yes:true});
    assert.deepEqual(recipient,me(j));
    assert.equal(await wire("R"+i+await seal(j,ballot),j===1),"ok");
    await persist();
  };
  const collect=async j=>{
    const vote=await open(j,answers[j]);assert.equal(vote.kind,"ballot");
    const updated=await collectBallot(s,view(),profile,me(j),vote);
    assert.notEqual(updated,s);s=updated;
    assert.equal(await collectBallot(s,view(),profile,me(j),vote),s);
    await persist();
  };
  if(stage==="councilSetup"){
    change({op:"group",group:{name:"Линия",about:"",icon:1},create:true});
    for(const j of [1,2])change({op:"grant",peer:me(j),role:"moderator"});
    change({op:"post",channel:1,text:"Запись совета"});
    change({op:"forum",channel:1,move:{kind:"poll",topic:0,title:"Тест",options:["Да","Нет"],multi:false}});
    await action({op:"council",members:[me(1),me(2)]});
    change({op:"policy",role:"writer",allow:["post"]});
    assert(!h().policy&&h().council.pending);
    return publish();
  }
  if(stage==="councilVote"){
    await receive();await ballot(b().council.seat.motion.id,0);return true;
  }
  if(stage==="councilApply"){
    await collect(1);
    const apply=()=>action({op:"motion",action:"apply"});
    await assert.rejects(apply());assert(!h().policy);
    await collect(2);await apply();assert.deepEqual(h().policy.writer.allow,["post"]);
    assert.equal(h().log.filter(l=>l.action==="support").length,2);
    for(let n=1;n<=96;n++)change({op:"post",channel:1,text:n+" "+randomUUID()+" "+randomUUID()+" "+randomUUID()});
    await action({op:"archive"});
    assert(h().archive.size>12000);
    return publish();
  }
  const elect=()=>action({op:"elect",root:me(0)});
  if(stage==="councilCopy"){
    await receive();
    const board=b();
    assert(board.part&&board.stamp&&board.posts.length<=64);
    const copy=s.copies.find(x=>x.tag===tag);
    assert.equal(!!copy.unlock,i===2);
    assert.equal(copy.data.length,board.part.offset+board.part.data.length);
    assert(!copy.data.includes("Запись совета"));
    if(!streamFor(s,tag,me(0),false)){
      s=activate(s,me(0),{kind:"chat",tag,epoch:board.epoch,seq:Date.now(),entries:[]});
    }
    const p=readyPacket(s,streamFor(s,tag,me(0),false));
    assert.equal(p.stored.end,copy.data.length);
    assert.equal(await wire("R"+i+await seal(0,p)),"ok");
    s=activate(s,me(0),p);
    assert(!readyPacket(s,streamFor(s,tag,me(0),false)));
    await persist();return copy.data.length===copy.size;
  }
  if(stage==="councilAck1"||stage==="councilAck2"){
    const j=+stage.at(-1),p=await open(j,answers[j]);
    const next=receiveBatch(s,view(),me(j),p);
    assert.notEqual(s,next);s=next;
    assert.equal(receiveBatch(s,view(),me(j),p),s);
    assert.equal(h().archive.offsets[j-1],p.stored.end);
    await publish();return p.stored.end===h().archive.size;
  }
  if(stage==="councilActive"){
    await receive();assert(!b().council.seat.motion&&!b().part&&b().stamp);
    assert.equal(s.copies.find(x=>x.tag===tag).data.length,b().stamp.size);
    if(i===1)await assert.rejects(elect());
    else await assert.rejects(action({op:"voteCouncil",root:me(0),decision:"elect",yes:true}));
    return true;
  }
  const real=Date.now;
  Date.now=()=>real()+49*3600000;
  try{
    if(stage==="councilWitness"){await ballot("elect",1);return true;}
    if(stage==="councilRecover"){
      await assert.rejects(elect());await collect(2);await elect();
      assert.equal(grant(h().authority).mode,"council");
      assert(h().members.length===1&&h().members[0].id===me(2).id&&h().members[0].role==="moderator");
      assert.equal(h().posts.length,97);
      assert(!h().archive&&!h().council&&!s.copies.some(x=>x.tag===tag));
      assert(h().forum.polls[0].closed&&h().book[0].votes.length===0);
      assert(h().posts[0].text==="Запись совета");
      assert(h().posts.at(-1).text.startsWith("96 "));
      change({op:"post",channel:1,text:"Работа продолжается"});
      packets[2]=await seal(2,snapshotFor(h(),me(2)));
      await persist();return true;
    }
    assert.equal(stage,"councilFollow");
    const previous=b(),packet=await open(1,await wire("B2",true));
    s=await receiveBoard(s,profile,view(),me(1),packet);
    assert(!b()&&boardFrom(s,tag,me(1)).posts.at(-1).text==="Работа продолжается");
    assert(s.enroll.some(e=>e.tag===tag&&e.id===me(1).id&&e.epoch===previous.epoch&&e.joined));
    assert(!s.copies.some(x=>x.tag===tag));
    assert.equal(await receiveBoard(s,profile,view(),me(0),previous),s);
    await persist();return true;
  }finally{Date.now=real;}
}
async function publishMesh(){
  for(const j of [1,2]){
    const p=peer(peers[j]),b=snapshotFor(host(),p);
    assert(!b.log&&!b.book&&!b.passes&&b.links.length===1);
    packets[j]=await seal(j,b);s=activate(s,p,b);
  }
  await persist();return true;
}
async function main(){
  try{
    for await(const line of createInterface({input:process.stdin})){
      try{console.log(JSON.stringify(await step(JSON.parse(line))));}
      catch(e){console.log(JSON.stringify({error:e.name,location:e.stack.split("\n").filter(l=>l.trim().startsWith("at ")).slice(0,4)}));}
    }
  }finally{server?.close();if(helper)lockAccount(helper);if(session)lockAccount(session);}
}
main().catch(()=>process.exitCode=1);

// Отдельное сообщество из подписанной карточки. Содержимое и команды идут по
// тем же адресным каналам, что и у групп. SSH не переносит ленту или голоса.
async function serverStage(stage){
  const key="c123456789012347",me=j=>peer(peers[j]),room=()=>hosted(s,key),board=()=>boardFrom(s,key,root());
  const change=e=>{s=applyEdit(s,owner,key,e);};
  const configure=changeSet=>change({op:"server",version:room().seq,change:changeSet});
  const send=async()=>{
    for(const j of [1,2]){
      const b=snapshotFor(room(),me(j));
      assert(!JSON.stringify(b).includes("Причина для владельца")&&!JSON.stringify(b).includes(me(3-j).id));
      packets[j]=await seal(j,b);
      if(b.chat!==undefined)s=activate(s,me(j),b);
    }
    await persist();return true;
  };
  const proposal=(srv,text="",channel=1)=>{s=enqueueText(s,key,root(),channel,text,0,undefined,undefined,srv);};
  const flush=async()=>{
    const p=readyPacket(s,streamFor(s,key,root(),false));
    assert(p.entries.length>0&&await wire("R"+i+await seal(0,p))==="ok");
    s=activate(s,root(),p);await persist();return true;
  };
  if(stage==="start"){
    change({op:"channel",name:"Закрытая студия",min:"reader"});
    const channel=room().seq;
    for(const j of [1,2])change({op:"grant",peer:me(j),role:j===1?"moderator":"writer",chat:true});
    configure({type:"look",look:{mood:2,tone:3,about:"Премьеры",rules:"Берегите друг друга"}});
    configure({type:"badge",badge:{id:0,name:"Ведущий",tone:2,allow:["post","files","mute","erase","events"]}});
    const role=room().seq;
    configure({type:"assign",epoch:room().members[0].epoch,roles:[role]});
    configure({type:"category",category:{id:0,name:"Закрытая категория",gate:role}});
    configure({type:"route",route:{category:room().seq,channel,gate:0,locked:false,slow:0}});
    change({op:"post",channel,text:"Закрытая запись"});
    change({op:"post",channel:1,text:"Афиша"});
    for(const id of [1,channel])configure({type:"event",channel:id,request:{type:"schedule",event:{
      kind:1,start:Date.now()+3600000,duration:90,title:id===1?"Фестиваль":"Закрытая премьера",detail:"Показ"}}});
    return send();
  }
  if(stage.startsWith("show")){
    const films=[
      {title:"Маяк",cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq"},
      {title:"Север",cid:"bafyreidgayitfnn2mz3nyq3euzukpnwffojsol5imbpkjguiprx5ah3eqe"}
    ];
    const plan=()=>room().server.events.find(e=>e.title==="Орбита");
    if(stage==="showCreate"){
      const event={title:"Орбита",kind:1,start:Date.now()+(profile==="anon"?60000:30000),duration:80,detail:"По приглашению"};
      const invited=room().members.map(g=>g.epoch);
      configure({type:"plan",channel:1,event,films,invited});
      configure({type:"plan",channel:1,event:{...event,title:"Только для второго"},films,invited:[invited[0]]});
      assert(!JSON.stringify(snapshotFor(room(),me(2))).includes("Только для второго"));
      return send();
    }
    if(stage==="showCount"){
      await collect(1);await collect(2);
      const e=plan();
      assert.equal(e.guests.length,3);assert.deepEqual(e.programme.ballots,[0,2,2]);
      assert.throws(()=>change({op:"screen",channel:1,cid:films[1].cid,planned:{id:e.id,version:e.version}}));
      return send();
    }
    if(stage==="showStart"){
      const e=plan(),planned={id:e.id,version:e.version};
      const gap=e.start-Date.now();
      assert(gap<62000);
      if(gap>0)await new Promise(r=>setTimeout(r,gap+40));
      assert.throws(()=>configure({type:"event",channel:1,request:{...planned,type:"cinemaVote",choice:1}}));
      assert.throws(()=>change({op:"screen",channel:1,cid:films[0].cid,planned}));
      change({op:"screen",channel:1,cid:films[1].cid,planned});
      assert.equal(room().cinema.session,plan().programme.started);
      change({op:"clock",session:room().cinema.session,clock:{ms:16200,rate:1,running:true}});
      return send();
    }
    if(stage==="showEnd"){
      change({op:"finish",session:room().cinema.session});
      const e=plan();
      assert.throws(()=>change({op:"screen",channel:1,cid:films[1].cid,planned:{id:e.id,version:e.version}}));
      change({op:"grant",peer:me(2),role:"removed"});
      return send();
    }
    const b=await open(0,await wire("B"+i));
    s=await receiveBoard(s,profile,{...peers[i].person,deviceId:me(i).device,primary:true,contacts:[peers[0].person]},root(),b);
    if(stage==="showWarm"){
      s=activate(s,root(),{kind:"chat",tag:key,seq:Date.now(),epoch:b.epoch,entries:[]});
      return true;
    }
    if(stage==="showFinal"){
      assert(!board().cinema);
      if(i===2){assert.equal(board().role,"removed");assert(!board().portal);}
      return true;
    }
    const e=board().portal.events.find(e=>e.title==="Орбита");
    assert.equal(!!board().portal.events.find(e=>e.title==="Только для второго"),i===1);
    assert(e.programme&&!('invited' in e.programme)&&!('ballots' in e.programme));
    if(stage==="showVote"){
      assert(!e.going);
      const ref={id:e.id,version:e.version};
      proposal({...ref,type:"rsvp",going:true});
      proposal({...ref,type:"cinemaVote",choice:2});
      return flush();
    }
    assert(e.going&&e.count===3&&e.programme.mine===2);
    assert.deepEqual(e.programme.votes,[0,2]);
    if(stage==="showVerify"){
      for(const dt of [-15000,0]){
        const at=new Date(e.start+dt);
        assert(reminders(board(),1,defaults,"",at).some(v=>v.id===e.id));
        assert(!reminders(board(),1,{...defaults,reminder:0},"",at).length);
      }
    }else{
      assert.equal(stage,"showWatch");
      const x=board().cinema;
      assert(x.running&&x.audience.closed&&x.ms===16200&&x.session===e.programme.started);
      assert.equal(x.cid,films[1].cid);assert.equal(e.programme.winner,1);
    }
    await persist();return true;
  }
  if(stage==="jointCreate"){
    change({op:"post",channel:1,text:jointTitle("Наш кинозал")});
    return send();
  }
  if(stage==="jointCollect"){
    await collect(1);await collect(2);
    const [list]=jointFilms(room().posts,1);
    assert.deepEqual(list.items.map(x=>x.author),["Орбита1","Орбита2"]);
    return send();
  }
  if(stage==="jointRemove"){
    change({op:"erase",id:jointFilms(room().posts,1)[0].items[0].id});
    change({op:"grant",peer:me(2),role:"removed"});
    return send();
  }
  if(stage==="jointAdd"||stage==="jointRead"||stage==="jointFinal"){
    const b=await open(0,await wire("B"+i));
    s=await receiveBoard(s,profile,{...peers[i].person,deviceId:me(i).device,primary:true,contacts:[peers[0].person]},root(),b);
    const [list]=jointFilms(board().posts,1);
    if(stage==="jointFinal"&&i===2){
      assert.equal(board().role,"removed");assert(!list);
      assert.throws(()=>proposal(undefined,jointTitle("Отозвано")));
    }else{
      assert.equal(list.name,"Наш кинозал");
      if(stage==="jointAdd"){
        s=activate(s,root(),{kind:"chat",tag:key,seq:Date.now(),epoch:b.epoch,entries:[]});
        const cid=i===1?"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq":"bafyreidgayitfnn2mz3nyq3euzukpnwffojsol5imbpkjguiprx5ah3eqe";
        proposal(undefined,jointEntry(list.id,{source:String(i).repeat(64),cid,title:"Премьера "+i}));
        return flush();
      }
      assert.deepEqual(list.items.map(x=>x.film.title),stage==="jointFinal"?["Премьера 2"]:["Премьера 1","Премьера 2"]);
    }
    await persist();return true;
  }
  if(stage==="votes"){
    await collect(1);await collect(2);
    assert.deepEqual(room().server.events.map(x=>x.guests.length),[2,0]);
    assert.equal(room().server.cases.length,1);assert.equal(room().server.cases[0].reason,"Причина для владельца");
    assert.equal(room().posts.at(-1).text,"Сообщение зрителя");
    return send();
  }
  if(stage==="limited"){
    await collect(1);assert(room().server.seats.some(x=>x.epoch===room().members[1].epoch&&x.until>Date.now()));
    assert(room().server.audit.some(x=>x.action==="mute"));
    return send();
  }
  if(stage==="stale"){
    await collect(2);
    assert(room().members[1].declined&&!room().posts.some(p=>p.text==="Устаревший текст"));
    configure({type:"restrict",epoch:room().members[1].epoch,minutes:0,reason:"Ограничение снято"});
    configure({type:"assign",epoch:room().members[0].epoch,roles:[]});
    const e=room().server.events[0];
    configure({type:"event",channel:1,request:{type:"cancel",id:e.id,version:e.version}});
    return send();
  }
  if(stage==="resume"){
    await collect(1);
    assert.equal(room().posts.filter(x=>x.text==="После изменения прав").length,1);
    assert(!JSON.stringify(room()).includes("Локальный черновик"));
    return true;
  }
  if(stage==="after"&&i===1)proposal(undefined,"Локальный черновик",board().channels[1].id);
  if(stage==="issueServer"){
    change({op:"grant",peer:me(2),role:"removed"});
    change({op:"issue",peer:me(2),role:"writer",minutes:60,nonce:randomUUID()});
    const t=ticket(room(),room().passes[0],"Клуб");
    assert(t.server);
    packets[2]=await seal(2,t);await persist();return true;
  }
  if(stage==="claimServer"){
    const claim=await wire("B2"),t=await open(0,claim);
    assert(t.server&&t.role==="writer"&&t.tag===key);
    const p={kind:"chat",tag:key,seq:t.seq+1,epoch:t.epoch,entries:[],claim};
    return await wire("R2"+await seal(0,p))==="ok";
  }
  if(stage==="defense"){
    const p=await open(2,answers[2]),t=await roomExchange(session,profile,peers[2].person,me(2).device,true,p.claim);
    s=redeem(s,owner,me(2),p,t);
    assert.equal(room().passes.length,0);
    assert.equal(redeem(s,owner,me(2),p,t),s);
    assert.equal(room().members.find(m=>m.id===me(2).id).role,"writer");
    configure({type:"defense",strict:true,autonomous:true});
    return send();
  }
  const receive=async j=>{
    const incoming=await open(0,await wire("B"+i));
    s=mergeLetter(s,{...root(),packet:incoming});
    const b=board();assert.equal(b.seq,incoming.seq);
    s=activate(s,root(),{kind:"chat",tag:key,seq:1,epoch:b.epoch,entries:[]});
    if(j)assert.equal(b.links[0].id,me(j).id);
    return b;
  };
  if(stage==="spam"){
    await receive();
    proposal(undefined,"Встречаемся сегодня");
    proposal(undefined,"  ВСТРЕЧАЕМСЯ    сегодня");
    return flush();
  }
  if(stage==="lift"){
    await collect(2);
    assert.equal(room().posts.filter(x=>x.text==="Встречаемся сегодня").length,1);
    assert(room().server.seats.some(x=>x.until>Date.now())&&room().server.audit.at(-1).action==="spam");
    configure({type:"restrict",epoch:room().members.find(m=>m.id===me(2).id).epoch,minutes:0,reason:"Тест завершён"});
    for(const j of [1,2])change({op:"grant",peer:me(j),role:j===1?"moderator":"writer",chat:true,mesh:true});
    const lead=room().members.find(m=>m.id===me(1).id);
    configure({type:"assign",epoch:lead.epoch,roles:[room().server.roles[0].id]});
    for(const j of [1,2]){
      const b=snapshotFor(room(),me(j));assert(b.portal.duty);
      packets[j]=await seal(j,b);s=activate(s,me(j),b);
    }
    await persist();return true;
  }
  const incomingMirror=async(j,token)=>{
    const m=await open(j,token),next=await receiveMirror(s,me(j),m,()=>assert.fail("restore"));
    assert.notEqual(next,s);s=next;
  };
  if(stage==="dutyJoin"){
    const j=3-i;
    await receive(j);
    const p=hello(s,key,root(),me(j));s=sentMirror(s,me(j),p);
    if(i===1){packets[2]=await seal(2,p);return true;}
    await incomingMirror(1,await wire("B2",true));
    assert.equal(await wire("R2"+await seal(1,p),true),"ok");
    proposal(undefined,"Для дежурного");return flush();
  }
  if(stage==="dutyAccept"){
    await incomingMirror(2,answers[2]);return true;
  }
  if(stage==="dutySync"){
    await collect(2);
    for(const j of [1,2]){
      const b=snapshotFor(room(),me(j));
      assert.equal(b.posts.at(-1).text,"Для дежурного");
      packets[j]=await seal(j,b);s=activate(s,me(j),b);
    }
    return true;
  }
  if(stage==="dutyRead"){await receive(3-i);await persist();return true;}
  if(stage==="patrol"){
    const b=board(),post=b.posts.at(-1);
    assert(post.subject);
    for(const act of ["erase","mute"])proposal({type:"patrol",act,subject:post.subject,id:act==="mute"?0:post.id,end:Date.now()+1800000});
    const k=keeperFor(s,key,root(),me(2));
    const m=await makeMirror(s,k,v=>communityData(session,profile,"write",v,"channel-history"),batch=>seal(0,batch));
    assert.equal(m.entries.length,2);assert(m.parcel);
    packets[2]=await seal(2,m);s=sentMirror(s,me(2),m);
    await persist();return true;
  }
  if(stage==="enforce"){
    await incomingMirror(1,await wire("B2",true));
    const b=board(),preview=dutyPreview(s,b,root());
    assert(preview.hidden.has(b.posts.at(-1).id)&&preview.until.get(b.epoch)>Date.now());
    assert.throws(()=>proposal(undefined,"Запрещено"));
    await persist();return true;
  }
  if(stage==="relayPatrol"){
    const b=readyPacket(s,streamFor(s,key,root(),false));
    assert(b.relay&&b.relay.author.id===me(1).id);
    assert.equal(await wire("R2"+await seal(0,b)),"ok");
    s=activate(s,root(),b);return true;
  }
  if(stage==="verifyPatrol"){
    const p=await open(2,answers[2]),read=(author,token)=>open(1,token);
    s=await collectRelay(s,owner,me(2),p,read);
    assert(!room().posts.some(p=>p.text==="Для дежурного"));
    assert(room().server.seats.some(x=>x.epoch===room().members.find(m=>m.id===me(2).id).epoch&&x.until>Date.now()));
    assert.deepEqual(room().server.audit.slice(-2).map(x=>x.action),["erase","mute"]);
    assert.equal(await collectRelay(s,owner,me(2),p,read),s);
    await persist();return true;
  }
  if(stage==="delayed"){
    proposal(undefined,"Устаревший текст");
    return flush();
  }
  const b=await open(0,await wire("B"+i));
  s=await receiveBoard(s,profile,{...peers[i].person,deviceId:me(i).device,primary:true,contacts:[peers[0].person]},root(),b);
  assert.equal(board().portal.look.mood,2);
  if(i===2||stage==="after")assert(!JSON.stringify(b).includes("Закрытая"));
  if(stage==="join"){
    assert.equal(b.channels.length,i===1?2:1);
    assert.equal(b.portal.events.length,i===1?2:1);
    assert.equal(b.portal.categories.length,i===1?1:0);
    s=activate(s,root(),{kind:"chat",tag:key,seq:Date.now(),epoch:b.epoch,entries:[]});
    const event=b.portal.events[0];
    proposal({type:"rsvp",id:event.id,version:event.version,going:true});
    if(i===2){
      proposal({type:"report",id:b.posts.at(-1).id,reason:"Причина для владельца"});
      proposal(undefined,"Сообщение зрителя");
    }
    return flush();
  }
  if(stage==="moderate"){
    assert.equal(b.portal.events[0].count,2);
    const at=new Date(b.portal.events[0].start-10*60000);
    assert.equal(reminders(b,1,defaults,"",at).length,1);
    assert.equal(reminders(b,1,{...defaults,reminder:5},"",at).length,0);
    assert.equal(reminders(b,1,{...defaults,mode:"none"},"",at).length,0);
    const id=b.posts.at(-1).id;
    assert(b.portal.targets.includes(id));
    proposal({type:"mute",id,minutes:10,reason:"Временное ограничение"});return flush();
  }
  assert.equal(stage,"after");
  assert(b.portal.events[0].cancelled&&b.portal.events[0].count===2&&!b.portal.until);
  assert.equal(reminders(b,1,defaults,"",new Date(b.portal.events[0].start-5000)).length,0);
  assert.equal(b.channels.length,1);
  assert.equal(b.portal.badges.length,0);
  if(i===1){
    const stream=streamFor(s,key,root(),false);
    assert.equal(stream.unsent[0].text,"Локальный черновик");
    assert.equal(stream.pending.length,0);
    proposal(undefined,"После изменения прав");
    return flush();
  }
  await persist();return true;
}
