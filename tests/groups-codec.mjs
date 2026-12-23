// Три одноразовых профиля. SSH управляет сценарием, содержимое передаётся по выбранному маршруту.
import assert from "node:assert/strict";
import {createInterface} from "node:readline";
import {createServer,connect,isIPv6} from "node:net";
import {once} from "node:events";
import {randomUUID} from "node:crypto";
import {createAccount,communityData,lockAccount,roomExchange} from "../ui/altnet-ui/src/core/identity/account";
import {applyEdit,activate,checkedStore,emptyRooms,enqueueText,hosted,mergeLetter,readyPacket,
  receiveBatch,snapshotFor,streamFor,boardFrom} from "../ui/altnet-ui/src/core/communities/rooms";
import {enrollGroup,watchRoom} from "../ui/altnet-ui/src/core/communities/groups";
import {defaults,eventRows,notify} from "../ui/altnet-ui/src/core/communities/alerts";
const tag="c123456789012345",peer=({person,device})=>({id:person.id,device});
let i,ips,profile,onion,port,session,owner,peers,server,s=emptyRooms();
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
async function request(command){
  const tor=profile==="anon";
  const socket=connect(tor?{host:"127.0.0.1",port:9050}:{host:ips[0],localAddress:ips[i],family:6,port});
  socket.setTimeout(35000,()=>socket.destroy(Error("timeout")));
  try{
    await once(socket,"connect");
    if(tor){
      assert(/^[a-z2-7]{56}\.onion$/.test(onion));
      async function take(n){
        while(socket.readableLength<n){
          if(socket.destroyed||socket.readableEnded)throw Error("EOF");
          await once(socket,"readable");
        }
        return socket.read(n);
      }
      socket.write(Buffer.from([5,1,0]));assert((await take(2)).equals(Buffer.from([5,0])));
      socket.write(Buffer.from([5,1,0,3,onion.length,...Buffer.from(onion),1,187]));
      const resp=await take(4);
      assert(resp[0]===5&&resp[1]===0&&[1,4].includes(resp[3]));await take(resp[3]===1?6:18);
    }
    socket.write(command+"\n");
    let value="";
    for await(const buf of socket){value+=buf.toString("ascii");assert(value.length<=60000);}
    assert(value.length);return value;
  }finally{socket.destroy();}
}
async function wire(cmd){
  for(let n=0;;n++)try{return await request(cmd);}catch(e){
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
    session=(await createAccount({name:"Участник",callsign,fastName:"Участник",fastCallsign:callsign,password:randomUUID(),deviceName:"Стенд"})).session;
    return {person:session.personas[profile],device:session.deviceIds[profile]};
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
    await once(server,"listening");return server.address().port;
  }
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
async function main(){
  try{
    for await(const line of createInterface({input:process.stdin})){
      try{console.log(JSON.stringify(await step(JSON.parse(line))));}
      catch(e){console.log(JSON.stringify({error:e.name,location:e.stack.split("\n").filter(l=>l.trim().startsWith("at ")).slice(0,4)}));}
    }
  }finally{server?.close();if(session)lockAccount(session);}
}
main().catch(()=>process.exitCode=1);
