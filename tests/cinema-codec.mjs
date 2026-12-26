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
import {enqueueText,receiveBatch,emptyRooms,applyEdit,activate,hosted,mergeLetter,snapshotFor,readyPacket,streamFor,checkedStore} from "../ui/altnet-ui/src/core/communities/rooms";
import {summarizeReputation,summarizeRatings} from "../ui/altnet-ui/src/core/identity/reputationSummary";
import {invitation,renameAccount,signReputationStatement} from "../ui/altnet-ui/src/core/identity/account";
import {inspectInvitation} from "../ui/altnet-ui/src/core/identity/accountRoster";
import {travelIndex,findServer,terms,showtimes} from "../ui/altnet-ui/src/core/communities/travel";
import {announcement,directory} from "../ui/altnet-ui/src/core/communities/directory";
import {emptyShelf,editShelf,videoSelection} from "../ui/altnet-ui/src/core/sites/movieShelf";
import {emptyIndex,connectIndex,prepareBatch,receiveIndex,announce,networkView} from "../ui/altnet-ui/src/core/communities/catalogue";
import {writeNote,setDiscussion} from "../ui/altnet-ui/src/core/communities/discussion";
import {news,station} from "../ui/altnet-ui/src/core/communities/subscriptions";
import {mixes,publications} from "../ui/altnet-ui/src/core/communities/exploration";

const index=emptyIndex(),slot=i=>group[i].person.id+":"+group[i].device;
async function mesh(q){
  for(const i of idx?[0]:[1,2])connectIndex(index,slot(i),false);
  if(!index.talk)setDiscussion(index,true);
  async function ship(i){
    const p=group[i],{packet,accept}=prepareBatch(index,slot(i),tag,[]);
    assert.equal(packet.ads.length,q.post?0:1);
    assert.equal(packet.posts.length,q.post&&q.post!=="hello"?1:0);
    const token=await roomExchange(session,profile,p.person,p.device,true,packet,true);
    assert(typeof token==="string"&&!token.includes("Сияние")&&!token.includes(tag));
    accept();
    return token;
  }
  async function take(i,token){
    const p=group[i];
    await assert.rejects(roomExchange(session,profile,p.person,p.device,false,token));
    const data=await roomExchange(session,profile,p.person,p.device,false,token,true);
    assert.equal(data.kind,"discovery");
    assert(await receiveIndex(index,profile,slot(i),data));
    assert(!await receiveIndex(index,profile,slot(i),data));
  }
  if(q.post){
    if(idx===2){
      if(q.post!=="hello"){
        const {sources,comments}=await networkView(index,[]);
        await writeNote(index,profile,{op:"comment",cid:sources[0].items[0].cid,alias:"Путник",
          text:q.post==="withdraw"?"":q.post==="edit"?"Новый текст":"Привет",edit:comments[0]?.key},[]);
      }
      assert(await request("R",await ship(0)));
    }else if(!idx){
      await take(2,responses[2]);
      packets[1]=await ship(1);
    }else{
      await take(0,await request("B"));
      const {comments}=await networkView(index,[]);
      assert.equal(comments.length,["hello","withdraw"].includes(q.post)?0:1);
      if(comments.length){
        assert.equal(comments[0].text,q.post==="edit"?"Новый текст":"Привет");
        assert(!comments[0].mine);
      }
    }
    return true;
  }
  if(idx===1){
    assert(!group[2]);
    await announce(index,profile,"Сияние",q.remove?[]:[
      announcement({tag,topic:"m",name:"Тайга",movie:false,cid:q.ids[2]}),
      videoSelection({cid:q.ids[0],title:"Звук тайги",kind:"music"}),
      videoSelection({cid:q.ids[1],title:"Закат",kind:"short"})]);
    assert(await request("R",await ship(0)));
  }else if(!idx){
    await take(1,responses[1]);
    packets[2]=await ship(2);
  }else{
    assert(!group[1]);
    await take(0,await request("B"));
    const me={...group[idx].person,primary:true,contacts:[group[0].person]};
    const {sources}=await networkView(index,[]),shelf=emptyShelf();
    assert.equal(sources.length,q.remove?0:1);
    const hits=publications(me,sources,[],shelf,terms("сияние тайга"));
    assert.equal(hits.length,q.remove?0:1);
    if(!q.remove){
      assert(hits[0].network&&hits[0].row.name==="Тайга");
      const followed=editShelf(shelf,{op:"follow",id:hits[0].source,value:true});
      const fresh=news(me,sources,[],followed);
      assert.equal(fresh.length,3);
      const items=fresh.map(h=>({author:h.source,cid:h.cid}));
      const read=editShelf(editShelf(followed,{op:"arrival",items}),{op:"readNews",items});
      assert(news(me,sources,[],read).every(h=>h.read));
      assert.equal(station(me,sources,[],read)[0].title,"Звук тайги");
      const media=travelIndex(me,[],shelf,[],sources).media.filter(v=>v.network);
      assert.equal(media.length,2);
      assert.equal(mixes(media,shelf)[0].tracks[0].clip.title,"Звук тайги");
      assert(media.some(v=>v.kind==="short"&&v.clip.title==="Закат"));
    }
  }
  return true;
}
let albums,discovery,testVote;
async function catalogue(){
  const {source,vote}=await request("D");
  const host=await inspectInvitation(source,profile);
  assert(host.id===group[0].person.id&&host.devices.some(d=>d.id===group[0].device&&!d.revoked));
  await assert.rejects(inspectInvitation(source,profile==="fast"?"anon":"fast"));
  const me={...group[idx].person,primary:true,contacts:[host]};
  const rows=directory(me,[host.id+":"+tag],[]);
  assert.equal(rows.length,1);
  assert(findServer(rows[0],terms("север показ")));
  const shelf=editShelf(emptyShelf(),{op:"follow",id:host.id,value:true});
  const picks=travelIndex(me,rows,shelf,[]).media;
  assert.equal(picks.length,3);
  const subject={kind:"content",id:picks.find(p=>p.kind==="music").clip.cid};
  const verified=await summarizeReputation(profile,me.id,[{id:host.id,card:source}],[vote,vote],subject);
  assert.equal(verified.votes.length,1);
  assert.equal(verified.counts.trusted,1);
  const scores=await summarizeRatings(profile,me.id,[{id:host.id,card:source}],[vote,vote],"content");
  assert.equal(scores.size,1);
  assert.deepEqual(scores.get(subject.id),verified);
  assert.equal((await summarizeReputation(profile,me.id,[],[vote],subject)).votes.length,0);
  await assert.rejects(summarizeReputation(profile==="anon"?"fast":"anon",me.id,[{id:host.id,card:source}],[vote],subject));
  assert(picks.every(m=>m.reason==="Вы подписаны"&&m.source===host.id));
  const marks=[{kind:"person",id:host.id,mark:"blocked",label:"Тест"}];
  assert(!travelIndex(me,rows,shelf,marks).media.length);
  assert(!directory(me,[],marks).length);
  discovery={rows,me,picks};
  const results=[];
  for(const [index,kind] of ["music","short","film"].entries()){
    const pick=picks.find(m=>m.kind===kind);
    const item=await request(String(index));
    assert.equal(item.cid,pick.clip.cid);
    results.push(await decode(item,kind));
  }
  return results;
}
function verifyShows(film){
  if(!discovery)return;
  const {me,rows}=discovery;
  const list=showtimes(me,profile,rows,state,[]);
  assert.equal(list.length,film?1:0);
  if(!film)return;
  assert.equal(list[0].kind,film.broadcast?"broadcast":"cinema");
  assert.equal(list[0].session,film.session);
  assert(!showtimes(me,profile,rows,state,[],film.stamp+75001).length);
  assert(!showtimes(me,profile,rows.map(r=>({...r,joined:false})),state,[]).length);
  if(film.broadcast)assert(!showtimes(me,"anon",rows,state,[]).length);
}

const tag="c123456789012345",peer=({person,device})=>({id:person.id,device});
let profile,onion;
let session,server,group,ips,idx,owner,pack,port,joined,decoded,previous;
let state=emptyRooms();
const current=()=>idx?state.inbox[0]?.packet.cinema:hosted(state,tag).cinema;
const edit=action=>state=applyEdit(state,owner,tag,action);
async function decode({cid,files},kind){
  if(!kind)assert(cid===current()?.cid);
  const bytes=k=>new Uint8Array(Buffer.from(files[k],"base64"));
  const {tracks:[track],proof}=await filmIndex(bytes(cid),cid);
  if(kind==="film")assert(track.duration>90);
  assert(track.height===(kind==="music"?0:kind==="film"?720:2160)&&track.parts.length===1&&track.size<512*1024);
  const part=String(track.parts[0]);
  const keys=await verifyFilmLink(new Uint8Array(proof),cid,part);
  const {blocks}=await volumeBlocks(bytes(part),part,keys,true);
  const movie=Buffer.concat(track.chunks.map(k=>blocks.get(String(k)).bytes));
  assert(movie.length===track.size);
  const read=args=>execFileSync("ffprobe",["-v","error","-protocol_whitelist","pipe","-f","matroska",...args,"-of","json","pipe:0"],{input:movie,timeout:45000});
  const result=JSON.parse(read(["-count_frames","-show_entries","stream=codec_type,height,nb_read_frames"]));
  const video=result.streams.find(t=>t.codec_type==="video"),audio=result.streams.find(t=>t.codec_type==="audio");
  assert(+audio.nb_read_frames>1);
  if(kind==="music"){
    assert(!video);
    return {kind,duration:track.duration,audioFrames:+audio.nb_read_frames,hash:createHash("sha256").update(movie).digest("hex")};
  }
  assert(video.height===track.height&&+video.nb_read_frames>1);
  return {duration:track.duration,frames:+video.nb_read_frames,audioFrames:+audio.nb_read_frames,height:video.height,hash:createHash("sha256").update(movie).digest("hex")};
}
const responses=[];
// Тестовый транспорт. Повторяем только чтение после обрыва. Отказ в
// авторизации, ошибки проверки карточки и CID должны завершать проверку.
let retries=0;
async function request(op,token){
  for(let n=0;;n++){
    try{return await readResponse(op,token);}
    catch(error){
      if(n>=2||token||op==="P"||profile!=="anon"||
        !["ECONNRESET","EPIPE","ERR_STREAM_PREMATURE_CLOSE","ETIMEDOUT"].includes(error.code)&&
        !["EOF","timeout"].includes(error.message))throw error;
      retries++;
      await new Promise(resolve=>setTimeout(resolve,500*(n+1)));
    }
  }
}
async function readResponse(op,token){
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
    sock.write((anon?op+idx:op)+(token?token+"\n":""));
    let s="";
    for await(const buf of sock){s+=buf.toString("ascii");assert(s.length<1024*1024);}
    if(!s.endsWith("\n"))throw Error("EOF");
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
  if(q.op==="retries")return retries;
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
    if(q.albums){
      albums=q.albums;
      const items=[videoSelection({cid:albums[0].cid,title:"Полярный свет",kind:"music"}),
        videoSelection({cid:albums[1].cid,title:"Горизонт",kind:"short"}),
        {title:"▶ #"+tag+" ◈1e Показ",cid:albums[2].cid}];
      const next=await renameAccount(session,{name:"Клуб",callsign:"Север",profile,
        showcase:{glyph:"wave",palette:"frost",bio:"Тест",items}});
      lockAccount(session);session=next.session;
      group[0].person=session.personas[profile];
      testVote=await signReputationStatement(session,profile,{kind:"content",id:albums[0].cid,mark:"trusted",label:"Тест"});
    }
    owner={...group[0].person,deviceId:group[0].device,primary:true,contacts:group.slice(1).map(g=>g.person),
      showcase:albums?session.personas[profile].showcase:{items:[{title:"#"+tag+" ◈1e Показ",cid:pack.cid}]}};
    for(const g of group.slice(1)){
      const dest=peer(g);
      edit({op:"grant",peer:dest,role:"reader",chat:true});
      state=activate(state,dest,snapshotFor(hosted(state,tag),dest));
    }
    const anon=profile==="anon";
    server=createServer(socket=>{
      socket.on("error",()=>socket.destroy());
      if(anon?socket.remoteAddress!=="127.0.0.1":ips.indexOf(socket.remoteAddress)<1)return socket.destroy();
      socket.setTimeout(30000,()=>socket.destroy());
      socket.once("readable",function handle(){
        const buf=socket.read(anon?2:1);
        if(!buf){if(!socket.readableEnded)socket.once("readable",handle);return;}
        const i=anon?Number(buf.toString()[1]):ips.indexOf(socket.remoteAddress);
        if(i!==1&&i!==2)return socket.destroy();
        const op=buf.toString()[0];
        if(op==="R"){
          let s="";
          socket.on("data",chunk=>{
            s+=chunk.toString("ascii");
            if(s.length>60001)return socket.destroy();
            if(s.endsWith("\n")){responses[i]=s.trim();socket.end("true\n");}
          });
          return;
        }
        if(op==="P")return socket.end("true\n");
        if(albums&&op==="D")return socket.end(JSON.stringify({source:invitation(session,profile),vote:testVote})+"\n");
        if(albums&&/^[012]$/.test(op))return socket.end(JSON.stringify(albums[Number(op)])+"\n");
        if(!["M","B"].includes(op)||!packets[i])return socket.destroy();
        socket.end(JSON.stringify(op==="B"?packets[i]:pack)+"\n");
      });
    });
    server.maxConnections=4;
    server.listen(anon?0:17938,anon?"127.0.0.1":ips[0]);await once(server,"listening");
    return server.address().port;
  }
  if(q.op==="mesh")return mesh(q);
  if(!idx){
    if(q.op==="catalogue")return Promise.all(albums.map((a,i)=>decode(a,["music","short","film"][i])));
    if(q.op==="broadcast"){
      assert(profile==="fast"&&albums);
      edit({op:"screen",cid:"",channel:1,broadcast:{source:"camera",format:"720p30",title:"Северный эфир"},
        party:{closed:false,invited:[],choices:[]}});
      return send();
    }
    if(q.op==="start"){
      edit({op:"screen",cid:pack.cid,channel:1,party:{closed:false,invited:[],choices:[
        {title:"Солнце",cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq"},
        {title:"Звёзды",cid:"bafyreidgayitfnn2mz3nyq3euzukpnwffojsol5imbpkjguiprx5ah3eqe"}
      ]}});
      decoded=await decode(pack);
      await send();
      return decoded;
    }
    if(q.op==="tally"){
      for(const i of [1,2]){
        const p=group[i],dest=peer(p);
        const packet=await roomExchange(session,profile,p.person,p.device,false,responses[i]);
        assert(packet.kind==="chat"&&packet.pulse&&packet.pulse.emote===i);
        state=receiveBatch(state,owner,dest,packet);
        assert.equal(receiveBatch(state,owner,dest,packet),state);
        const seat=current().audience.seats.find(s=>s.epoch===packet.epoch);
        assert(seat&&!seat.mic&&!seat.camera&&seat.name===p.person.callsign);
        edit({op:"allow",session:current().session,epoch:packet.epoch,mic:i===1,camera:i===2});
      }
      assert.deepEqual(current().audience.counts,[2,0]);
      return send();
    }
    if(q.op==="schedule"){
      const room=hosted(state,tag);
      const event={kind:1,title:"Кино на орбите",detail:"",start:Date.now()+(profile==="anon"?60000:25000),duration:15};
      edit({op:"server",version:room.seq,change:{type:"plan",channel:1,event,invited:room.members.map(g=>g.epoch),
        films:[{title:"Другой фильм",cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq"},{title:"Выбранный фильм",cid:pack.cid}]}});
      return send();
    }
    if(q.op==="launch"){
      for(const i of [1,2]){
        const p=group[i],packet=await roomExchange(session,profile,p.person,p.device,false,responses[i]);
        assert.equal(packet.entries.length,2);
        state=receiveBatch(state,owner,peer(p),packet);
      }
      const e=hosted(state,tag).server.events[0];
      assert.deepEqual(e.programme.ballots,[0,2,2]);assert.equal(e.guests.length,3);
      await new Promise(resolve=>setTimeout(resolve,Math.max(1,e.start-Date.now()+40)));
      edit({op:"screen",channel:1,planned:{id:e.id,version:e.version},cid:pack.cid});
      assert(current().audience.closed);
      const replay=await decode(pack);
      await send();
      return replay;
    }
    if(q.op==="closed"){
      const epoch=hosted(state,tag).members.find(m=>m.id===group[1].person.id).epoch;
      edit({op:"screen",cid:pack.cid,channel:1,party:{closed:true,invited:[epoch],choices:[]}});
      return send();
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
    if(q.op==="catalogue")return catalogue();
    if(q.op==="pick"){
      const [p]=group,host=peer(p);
      await receive(await request("B"));
      const b=state.inbox[0].packet,e=b.portal.events[0],ref={id:e.id,version:e.version};
      assert(e.programme&&e.programme.films.length===2&&!b.cinema);
      state=activate(state,host,{kind:"chat",tag,seq:Date.now(),epoch:b.epoch,entries:[]});
      for(const action of [{type:"rsvp",going:true},{type:"cinemaVote",choice:2}])
        state=enqueueText(state,tag,host,1,"",0,undefined,undefined,{...ref,...action});
      const packet=readyPacket(state,streamFor(state,tag,host,false));
      const token=await roomExchange(session,profile,p.person,p.device,true,packet);
      state=activate(state,host,packet);
      return request("R",token);
    }
    if(q.op==="respond"){
      const [p]=group,seq=Date.now();
      const packet={kind:"chat",tag,epoch:state.inbox[0].packet.epoch,seq,entries:[],
        pulse:{session:current().session,here:true,air:profile==="fast",vote:0,emote:idx,seq,when:seq}};
      const token=await roomExchange(session,profile,p.person,p.device,true,packet);
      assert(!token.includes(tag)&&!token.includes(group[idx].person.id));
      return request("R",token);
    }
    if(q.op==="read"){
      const token=await request("B");
      await receive(token);
      const film=current();
      verifyShows(film);
      if(film?.broadcast)return {broadcast:film.broadcast.title};
      if(!film){joined=false;return {ended:true};}
      assert(live(film));
      if(!previous){
        const i=Math.floor(token.length/2);
        await assert.rejects(receive(token.slice(0,i)+(token[i]==="a"?"b":"a")+token.slice(i+1)));
        await assert.rejects(roomExchange(session,profile==="fast"?"anon":"fast",group[0].person,group[0].device,false,token));
        previous=token;
      }
      const show=state.inbox[0].packet.portal?.events.find(v=>v.programme?.started===film.session);
      if(show){
        assert(show.going&&show.programme.mine===2&&show.programme.films[1].cid===film.cid);
        assert.deepEqual(show.programme.votes,[0,2]);
      }
      const h=film.audience;
      assert(!("invited" in h));
      const me=h.seats.find(s=>s.epoch===state.inbox[0].packet.epoch);
      if(me){
        assert(h.seats.length===3&&h.seats.every(s=>s===me||s.vote===-1));
        assert.equal(me.vote,0);
        assert.equal(me.mic,idx===1);
        assert.equal(me.camera,idx===2);
        assert.equal(h.seats.filter(s=>s.air).length,profile==="fast"?2:0);
      }
      return {closed:h.closed,count:h.seats.length,votes:h.counts[0],ms:film.ms,running:film.running,rate:film.rate,at:position(film,decoded?.duration??0),delay:Date.now()-film.stamp,playing:!!joined};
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
