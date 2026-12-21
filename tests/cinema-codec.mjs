// Изолированный стенд. Временный транспорт только между адресами трёх ВМ.
// Сеть получает зашифрованные ленты канала и общедоступный тестовый фильм.
import assert from "node:assert/strict";
import {createInterface} from "node:readline";
import {createServer,connect,isIPv6} from "node:net";
import {once} from "node:events";
import {randomUUID,createHash} from "node:crypto";
import {execFileSync} from "node:child_process";
import {createAccount,lockAccount,roomExchange} from "../ui/altnet-ui/src/core/identity/account";
import {filmIndex} from "../ui/altnet-ui/src/core/sites/ipfsSitePackage";
import {verifyFilmLink,volumeBlocks} from "../ui/altnet-ui/src/core/sites/film";
import {live,position} from "../ui/altnet-ui/src/core/communities/cinema";
import {emptyRooms,applyEdit,activate,hosted,mergeLetter,snapshotFor,readyPacket,streamFor,checkedStore} from "../ui/altnet-ui/src/core/communities/rooms";
const tag="c123456789012345",peer=({person,device})=>({id:person.id,device});
let profile,onion;
let session,server,group,ips,idx,owner,pack,port,joined,decoded,previous;
let state=emptyRooms();
const current=()=>idx?state.inbox[0]?.packet.cinema:hosted(state,tag).cinema;
const edit=action=>state=applyEdit(state,owner,tag,action);
async function decode({cid,files}){
  assert(cid===current()?.cid);
  const bytes=k=>new Uint8Array(Buffer.from(files[k],"base64"));
  const {tracks:[track],proof}=await filmIndex(bytes(cid),cid);
  assert(track.height===2160&&track.parts.length===1&&track.size<512*1024);
  const part=String(track.parts[0]);
  const keys=await verifyFilmLink(new Uint8Array(proof),cid,part);
  const {blocks}=await volumeBlocks(bytes(part),part,keys,true);
  const movie=Buffer.concat(track.chunks.map(k=>blocks.get(String(k)).bytes));
  assert(movie.length===track.size);
  const read=args=>execFileSync("ffprobe",["-v","error","-protocol_whitelist","pipe","-f","matroska",...args,"-of","json","pipe:0"],{input:movie,timeout:45000});
  const result=JSON.parse(read(["-count_frames","-show_entries","stream=codec_type,height,nb_read_frames"]));
  const video=result.streams.find(t=>t.codec_type==="video"),audio=result.streams.find(t=>t.codec_type==="audio");
  assert(video.height===2160&&+video.nb_read_frames>1&&+audio.nb_read_frames>1);
  return {duration:track.duration,frames:+video.nb_read_frames,audioFrames:+audio.nb_read_frames,height:video.height,hash:createHash("sha256").update(movie).digest("hex")};
}
async function request(op){
  const anon=profile==="anon";
  const sock=connect(anon?{host:"127.0.0.1",port:9050}:{host:ips[0],localAddress:ips[idx],port,family:6});
  sock.setTimeout(30000,()=>sock.destroy(Error("timeout")));
  try{
    await once(sock,"connect");
    if(anon){
      assert(/^[a-z2-7]{56}\.onion$/.test(onion));
      const read=async n=>{
        while(sock.readableLength<n){
          if(sock.readableEnded||sock.destroyed)throw Error("EOF");
          await once(sock,"readable");
        }
        return sock.read(n);
      };
      sock.write(Buffer.from([5,1,0]));
      assert((await read(2)).equals(Buffer.from([5,0])));
      sock.write(Buffer.from([5,1,0,3,onion.length,...Buffer.from(onion),1,187]));
      const resp=await read(4);
      assert(resp[0]===5&&resp[1]===0&&[1,4].includes(resp[3]));
      await read(resp[3]===1?6:18);
    }
    sock.write(anon?op+idx:op);
    let s="";
    for await(const buf of sock){s+=buf.toString("ascii");assert(s.length<1024*1024);}
    return JSON.parse(s);
  }finally{sock.destroy();}
}
let packets=[];
async function send(){
  for(const [i,p] of group.entries()){
    if(!i)continue;
    const dest=peer(p);
    const packet=readyPacket(state,streamFor(state,tag,dest,true));
    assert(packet?.kind==="board");
    const token=await roomExchange(session,profile,p.person,p.device,true,packet);
    assert(typeof token==="string"&&!token.includes(pack.cid)&&!token.includes(tag));
    packets[i]=token;
    state=activate(state,dest,packet);
  }
  return true;
}
async function receive(token){
  const [p]=group;
  const packet=await roomExchange(session,profile,p.person,p.device,false,token);
  state=checkedStore(mergeLetter(state,{...peer(p),packet}));
}
async function step(q){
  if(q.op==="new"){
    const name="Клиент "+q.i;
    idx=q.i;
    assert(["fast","anon"].includes(q.profile));
    profile=q.profile;
    ips=q.ips;
    assert(ips.length===3&&ips.every(ip=>isIPv6(ip)&&/^2[0-9a-f]{2}:/.test(ip)));
    session=(await createAccount({name,callsign:"Север",password:randomUUID(),deviceName:"Стенд"})).session;
    return {person:session.personas[profile],device:session.deviceIds[profile]};
  }
  if(q.op==="setup"){
    group=q.group;
    if(idx){
      port=q.port;
      if(profile==="anon"){
        onion=q.onion;
        for(let i=0;i<4;i++){
          try{if(await request("P")===true)return true;}catch{/* Ждём публикации адреса Tor. */}
          await new Promise(resolve=>setTimeout(resolve,3000));
        }
        throw Error("Tor");
      }
      return true;
    }
    pack=q.pack;
    owner={...group[0].person,deviceId:group[0].device,primary:true,contacts:group.slice(1).map(g=>g.person),
      showcase:{items:[{title:"#"+tag+" ◈1e Показ",cid:pack.cid}]}};
    for(const g of group.slice(1)){
      const dest=peer(g);
      edit({op:"grant",peer:dest,role:"reader",chat:true});
      state=activate(state,dest,snapshotFor(hosted(state,tag),dest));
    }
    const anon=profile==="anon";
    server=createServer(socket=>{
      socket.on("error",()=>socket.destroy());
      if(anon?socket.remoteAddress!=="127.0.0.1":ips.indexOf(socket.remoteAddress)<1)return socket.destroy();
      socket.setTimeout(8000,()=>socket.destroy());
      socket.once("readable",function handle(){
        const buf=socket.read(anon?2:1);
        if(!buf){if(!socket.readableEnded)socket.once("readable",handle);return;}
        const i=anon?Number(buf.toString()[1]):ips.indexOf(socket.remoteAddress);
        if(i!==1&&i!==2)return socket.destroy();
        const op=buf.toString()[0];
        if(op==="P")return socket.end("true");
        if(!["M","B"].includes(op)||!packets[i])return socket.destroy();
        socket.end(JSON.stringify(op==="B"?packets[i]:pack));
      });
    });
    server.maxConnections=4;
    server.listen(anon?0:17938,anon?"127.0.0.1":ips[0]);await once(server,"listening");
    return server.address().port;
  }
  if(!idx){
    if(q.op==="start"){
      edit({op:"screen",cid:pack.cid,channel:1});
      decoded=await decode(pack);
      await send();
      return decoded;
    }
    if(q.op==="clock"){
      edit({op:"clock",session:current().session,clock:q.clock});
      return send();
    }
    if(q.op==="stop"){
      edit({op:"finish",session:current().session});
      return send();
    }
  }else{
    if(q.op==="read"){
      const token=await request("B");
      await receive(token);
      const film=current();
      if(!film){joined=false;return {ended:true};}
      assert(live(film));
      if(!previous){
        const i=Math.floor(token.length/2);
        await assert.rejects(receive(token.slice(0,i)+(token[i]==="a"?"b":"a")+token.slice(i+1)));
        await assert.rejects(roomExchange(session,profile==="fast"?"anon":"fast",group[0].person,group[0].device,false,token));
        previous=token;
      }
      return {ms:film.ms,running:film.running,rate:film.rate,at:position(film,decoded?.duration??0),delay:Date.now()-film.stamp,playing:!!joined};
    }
    if(q.op==="join"){
      assert(current()&&live(current())&&!joined);
      joined=true;
      decoded=await decode(await request("M"));
      return decoded;
    }
    if(q.op==="replay"){
      const old=state;
      await receive(previous);
      assert(state===old);
      return true;
    }
  }
  throw Error("command");
}
async function main(){
  try{
    for await(const line of createInterface({input:process.stdin})){
      try{console.log(JSON.stringify(await step(JSON.parse(line))));}
      catch(e){console.log(JSON.stringify({error:e.name,location:e.stack.split("\n").filter(l=>l.trim().startsWith("at ")).slice(0,5)}));}
    }
  }finally{server?.close();if(session)lockAccount(session);}
}
main().catch(()=>process.exitCode=1);
