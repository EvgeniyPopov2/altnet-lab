// Синтетический аккаунт в памяти одной ВМ. Пароль стенда совпадает на всех ВМ.
import assert from "node:assert/strict";
import {spawnSync} from "node:child_process";
import {createHash} from "node:crypto";
import {readFileSync} from "node:fs";
import {movieIndex} from "../ui/altnet-ui/src/core/identity/privateFilm";
import {joinLanes} from "../ui/altnet-ui/src/core/identity/stripes";
import {fileExchange,createAccount,checkRead,unlockAccount,lockAccount} from "../ui/altnet-ui/src/core/identity/account";
import {captureCinema} from "../ui/altnet-ui/src/core/identity/deviceCinema";
import {space} from "../ui/altnet-ui/src/core/identity/deviceSpace";
import {createInterface} from "node:readline";
import {blankSlide} from "../ui/altnet-ui/src/core/identity/storySeries";
import {storyPicture} from "../ui/altnet-ui/src/core/security/cdr";
import {accountService,AccountService} from "../ui/altnet-ui/src/core/identity/accountService";
import {captureChat,captureLook,collectMail,mergeMail} from "../ui/altnet-ui/src/core/identity/deviceSpace";
import {captureChannels,captureFile,captureLink,chunk} from "../ui/altnet-ui/src/core/identity/deviceContent";
import {fileDigest,PART,linkedReader} from "../ui/altnet-ui/src/core/identity/attachmentCrypto";
import {defaults,uid} from "../ui/altnet-ui/src/core/mail/organizer";

let writer,sourceSession,film,selected;
const clips=new Map();
let large=2*1024**3+12345;
const dataAt=pos=>film?film.slice(pos*PART,(pos+8)*PART):new Uint8Array(Math.min(8*PART,large-pos*PART)).fill(65+(pos/8)%26);
async function prepare(video){
  if(video){
    film=Uint8Array.from(readFileSync("test.film"));
    large=film.length;
    assert(large>PART*3&&large<16*1024**2);
    movieIndex(film,large);
  }
  sourceSession=await unlockAccount(account.vault,password);
  const target=await createAccount({name:"South",callsign:"T",deviceName:"Guest",password});
  try{
    const peer=target.session.personas.fast,device=target.session.deviceIds.fast;
    const box=fileExchange(sourceSession,profile,peer,device,()=>{});
    const digest=createHash("sha256");
    for(let i=0;i*PART<large;i+=8)digest.update(dataAt(i));
    writer=await box.writer(large,"cidv1-sha256-"+digest.digest("hex"),video?"film":"txt");
    const {meta,contentKey}=await box.link(writer.id,writer.header,true);
    await s.deviceSpace(profile,(state,by)=>captureLink(state,by,{...meta,scope:"dm",contact:peer.id,device,
      sent:true,caption:"Длинная запись"},contentKey));
    return {id:meta.id,size:meta.size,target:peer.id,dev:device,header:writer.header};
  }finally{lockAccount(target.session);}
}

const storage=new Map();
globalThis.BroadcastChannel=undefined;
globalThis.window=Object.assign(new EventTarget(),{location:{protocol:"https:"},localStorage:{
  getItem:k=>storage.get(k)??null,setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)
}});
let account=null,profile="fast",pending,delayed;
const password="fixture-no-personal-data-027";
const s=new AccountService({read:async()=>structuredClone(account),write:async(revision,next,signal)=>{
  signal?.throwIfAborted();assert.equal(revision,account?.revision??0);account=structuredClone(next);
}},undefined,()=>profile);
accountService.uploadSignal=()=>s.uploadSignal();
const me=()=>s.getSnapshot().profiles[profile];
const identity=()=>({id:me().id,device:me().deviceId,other:s.getSnapshot().profiles.anon.deviceId});
const book=()=>({rows:[],drafts:[],plans:[],deleted:{},settings:defaults()});
async function run(q){
  const deviceName="Lab-"+q.index;
  switch(q.op){
    case "register":
      await s.register({name:"North",callsign:"N",fastName:"East",fastCallsign:"E",password,deviceName});
      return identity();
    case "request":{
      const result=await s.createEnrollment({password,deviceName});
      pending=result.pending;
      return {code:result.pairingCode,request:result.request};
    }
    case "approve":return s.approveEnrollment(q.request,q.code);
    case "link":
      await s.finishEnrollment(pending,password,q.token,q.owner);
      pending=null;
      return identity();
    case "journal":{
      const film={source:"a".repeat(64),cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq",title:"Lab film"};
      if(q.reopen){s.lock();await s.unlock(password);}
      const owner=me().id;
      if(q.seed)await s.movieShelf(profile,owner,{op:"collection",name:"Test list",first:film});
      if(q.enabled!==undefined)await s.setJournalSync(owner,q.enabled);
      if(q.stars!==undefined)await s.movieShelf(profile,owner,{op:"opinion",film,value:q.stars?
        {stars:q.stars,text:q.seed?"Never share this text":"",spoiler:!!q.seed}:null});
      if(q.rename)await s.movieShelf(profile,owner,{op:"collection",name:"Test list",rename:"Weekend"});
      if(q.remove)await s.movieShelf(profile,owner,{op:"collection",name:"Weekend",remove:true});
      const {collections,reviews}=await s.movieShelf(profile,owner);
      assert(!JSON.stringify([...storage]).includes("Never share this text"));
      return [collections?.[0]?.name??"",collections?.[0]?.items.length??0,reviews?.[0]?.stars??0,!!reviews?.[0]?.text];
    }
    case "cinemaOn":
      await s.deviceSpace(profile,state=>{state.enabled=true;state.videoSync=q.enabled;});
      return true;
    case "cinemaWatch":{
      const cid="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq";
      await s.deviceSpace(profile,(state,by)=>captureCinema(state,by,q.at===null?
        {op:"forget",cid}:{op:"watch",clip:{cid,kind:"film",title:"Lab video",at:q.at,duration:900}}));
      return true;
    }
    case "cinemaRead":
      if(q.reopen){s.lock();await s.unlock(password);}
      return (await s.deviceSpace(profile)).remote.map(v=>v.at);
    case "write":{
      const id=String(q.index).repeat(64),expires=Date.now()+86400000;
      const png=spawnSync("ffmpeg",["-v","error","-f","lavfi","-i","color=c="+["red","blue","green"][q.index-1]+":s=48x48","-frames:v","1","-threads","1","-c:v","png","-f","image2pipe","pipe:1"]);
      assert.equal(png.status,0);
      const artwork={id:await fileDigest(Uint8Array.from(png.stdout)),name:"Спутник "+q.index,png:png.stdout.toString("base64url"),favorite:true};
      const dataBytes=new Uint8Array(chunk+57).fill(64+q.index),cid=await fileDigest(dataBytes);
      await s.deviceSpace(profile,(state,by)=>{
        state.enabled=true;state.media=true;state.library=true;state.stamps=[artwork];state.login=s.lastUnlock();
        captureChannels(state,by,{hosted:[{tag:"c"+id.slice(0,15),channels:[{id:1,name:"Общий",min:"reader"}],
          posts:[{channel:1,id:1,text:"История "+q.index,author:"Тест"}]}],inbox:[]},me().id,()=>"Север");
        captureFile(state,by,{id,device:id,contact:id,kind:"txt",scope:"dm",sent:true,expires,
          size:dataBytes.length,cid,caption:"Тест"},dataBytes);
        captureChat(state,by,[{id,device:id,contact:id,sent:false,note:true,text:"Встреча "+q.index,expires}]);
        const data=book();
        data.rows.push({id,issuer:id,device:id,sent:true,read:true,subject:"Задание "+q.index,text:"Завтра",files:[],expires});
        data.drafts.push({key:uid(),updated:Date.now(),subject:"Ответ "+q.index,address:"",device:"",text:"Да"});
        collectMail(state,by,data);
        if(q.index===1)captureLook(state,by,{appearance:"pulse",accent:"mint"});
      });
      return true;
    }
    case "prepare":return prepare(q.video);
    case "generate":{
      const b=Buffer.from(await writer.encrypt(dataAt(q.pos)));
      if((q.pos+8)*PART>=large){lockAccount(sourceSession);writer=null;}
      return b.toString("base64");
    }
    case "readGrant":
    case "videoBlock":
    case "consume":{
      const session=await unlockAccount(account.vault,password);
      try{
        const st=await space(session,profile,window.localStorage,()=>{});
        const f=Object.values(st.s.links).find(x=>x.id===q.id);
        await checkRead(session,profile,f);
        if(q.op==="readGrant")return f.grant;
        const read=await linkedReader({id:f.id,cid:f.cid,kind:f.kind,size:f.size,expires:f.expires},f.contentKey,()=>{});
        if(q.op==="videoBlock"){
          const plain=await read(q.pos,Uint8Array.from(Buffer.from(q.block,"base64")).buffer);
          clips.set(q.pos,plain);
          if(q.pos===0){
            const index=movieIndex(plain,f.size),level=index.levels.at(-1);
            if(level.height===2160){
              assert.equal(index.audio,2);assert.equal(index.subs.length,1);
              selected=[level.clips[0],index.subs[0]];
            }else{
              assert(level.clips.length>=3);
              selected=[level.clips[0],level.clips.at(-1)];
            }
          }
          const need=new Set();
          for(const clip of selected)for(let p=Math.floor(clip.offset/PART);p*PART<clip.offset+clip.size;p++)if(!clips.has(p))need.add(p);
          if(need.size)return {next:[...need][0]};
          const checked=selected.map(({offset,size})=>{
            const result=Buffer.alloc(size);
            for(let p=Math.floor(offset/PART);p*PART<offset+size;p++){
              const start=Math.max(p*PART,offset);
              result.set(clips.get(p).subarray(start-p*PART,Math.min(PART,offset+size-p*PART)),start-offset);
            }
            return result.toString("base64");
          });
          for(const b of clips.values())b.fill(0);
          clips.clear();
          return {checked};
        }
        const length=Math.min(PART,large-PART*q.pos);
        const block=joinLanes(0,Buffer.from(q.a,"base64"),1,Buffer.from(q.b,"base64"),length+16);
        const clear=await read(q.pos,block);
        assert.equal(clear.length,length);
        assert(clear.every(byte=>byte===65+Math.floor(q.pos/8)%26));
        new Uint8Array(block)[0]^=1;
        await assert.rejects(read(q.pos,block));
        return clear.length;
      }finally{lockAccount(session);}
    }
    case "packet":return s.prepareOwnDevicePacket(profile,q.to);
    case "receive":
      await s.receiveOwnDevicePacket(profile,q.by,q.packet);
      return true;
    case "delayed":
      delayed=q.packet;return true;
    case "restart":{
      const pin=String(100000+crypto.getRandomValues(new Uint32Array(1))[0]%900000);
      await s.configureQuick(password,pin);
      s.lockScreen();
      await assert.rejects(s.unlock(pin+"1","pin"));
      await s.unlock(pin,"pin");
      s.lock();await assert.rejects(s.unlock(pin,"pin"));await s.unlock(password);
      let mail;
      const view=await s.deviceSpace(profile,state=>{state.login=s.lastUnlock();mail=mergeMail(state,book());});
      for(const i of [1,2,3]){
        assert(view.lines.some(x=>x.text==="Встреча "+i));
        assert(mail.rows.some(x=>x.subject==="Задание "+i));
        assert(mail.drafts.some(x=>x.subject==="Ответ "+i));
      }
      assert.equal(view.look.accent,"mint");
      assert.equal(view.shared.length,2);
      assert(view.shared.every(item=>item.ready&&item.favorite&&item.kind==="png"&&item.name!=="Спутник "+q.index));
      assert(!JSON.stringify([...storage]).includes("Спутник"));
      assert.equal(view.stamps.length,1);
      const copies=view.files.filter(f=>!f.linked);
      assert.equal(copies.length,2);
      if(q.big){
        const links=view.files.filter(f=>f.linked);
        assert.equal(links.length,q.index===1?0:1);
        for(const f of links)assert(f.parts===0&&(q.video?f.kind==="film":f.size===large)&&!("grant" in f)&&!("contentKey" in f));
        assert.equal([...storage.keys()].filter(k=>k.includes("device-part")).length,8);
      }
      for(const f of copies){
        assert.equal(f.parts,2);
        assert(view.channels.some(r=>r.by===f.by&&r.posts[0]?.text==="История "+Number(f.id[0])));
        await assert.rejects(s.deviceAttachment(profile,f.by,f.id),/клиенте Ubuntu/);
      }
      assert.equal(Object.values(view.peers).filter(p=>p.login>0).length,2);
      profile="anon";
      assert.equal((await s.deviceSpace(profile)).count,0);
      assert.deepEqual((await s.deviceSpace(profile)).shared,[]);
      profile="fast";
      return identity();
    }
    case "albumEnable":
      await s.deviceSpace(profile,state=>{state.albumSync=true;});return true;
    case "albumRemove":{
      const [a]=(await s.storyArchive(profile)).items;
      await s.storyArchive(profile,{op:"remove",id:a.id});return true;
    }
    case "albumGone":
      assert(!(await s.deviceSpace(profile)).remoteStories.some(a=>a.by===q.by));return true;
    case "albumScan":
    case "scan":{
      const session=await unlockAccount(account.vault,password);
      try{
        const st=await space(session,profile,window.localStorage,()=>{});
        const f=Object.values(st.s.files).find(x=>x.by!==st.device);
        const [item]=(await s.deviceSpace(profile)).shared;
        // This guest has no Gecko UI. Use the same installed scanner with the same stdin as the native bridge.
        window.altNetRecords={linuxSites:true,batch:async (bucket,[change])=>{
          assert.equal(bucket,"document-cdr");assert.equal(change.op,"sanitize");assert(["txt","png"].includes(change.key));
          const result=spawnSync("/usr/bin/python3",["-IB","/opt/altnet-browser/Browser/altnet-linux/document_cdr.py",change.key],
            {input:Buffer.from(change.value),timeout:170000,maxBuffer:160000});
          assert.equal(result.status,0);
          return [Uint8Array.from(result.stdout).buffer];
        }};
        if(q.op==="albumScan"){
          s.lock();await s.unlock(password);
          const {remoteStories}=await s.deviceSpace(profile);
          assert.equal(remoteStories.length,2);
          for(const row of remoteStories){
            assert.deepEqual(row.cover,{title:"Горы",theme:3,icon:3});
            assert(row.ready&&row.pinned&&row.received===2&&row.status!=="Архив "+q.index);
            const opened=await s.sharedStory(profile,row.by,row.id);
            assert.equal(opened.slides[0].text,row.status);
            assert.equal(opened.slides[0].asset.type,"image/png");
            assert.equal(opened.melody,2);
          }
          assert(!JSON.stringify([...storage]).includes("Архив "));
          profile="anon";assert.deepEqual((await s.deviceSpace(profile)).remoteStories,[]);profile="fast";
          return true;
        }
        const decoded=await st.library.open(item.by,item.id);
        const pic=Buffer.from(await decoded.arrayBuffer());
        assert.equal(decoded.type,"image/png");
        assert.equal(pic.readUInt32BE(0),0x89504e47);
        assert.equal(pic.readUInt32BE(16),48);
        const status="Архив "+q.index;
        const draft={slides:[{...blankSlide(),text:status,asset:await storyPicture(decoded)}],volume:35,melody:2};
        const [saved]=(await s.storyArchive(profile,{op:"add",draft,status})).items;
        await s.storyArchive(profile,{op:"pin",id:saved.id,pinned:true,cover:{title:"Горы",theme:3,icon:3}});
        const clean=await st.files.download(f.by,f.id);
        assert.equal(await fileDigest(new Uint8Array(await clean.arrayBuffer())),f.cid);
        return true;
      }finally{delete window.altNetRecords;lockAccount(session);}
    }
    case "revoke":
      await s.revokePair(profile,q.id);return true;
    case "deny":
      assert(me().devices.find(d=>d.id===q.id).revoked);
      assert(!(await s.deviceSpace(profile)).files.some(f=>f.by===q.id));
      assert(!(await s.deviceSpace(profile)).shared.some(f=>f.by===q.id));
      assert(!(await s.deviceSpace(profile)).remoteStories.some(f=>f.by===q.id));
      await assert.rejects(s.prepareOwnDevicePacket(profile,q.id));
      if(delayed)await assert.rejects(s.receiveOwnDevicePacket(profile,q.id,delayed));
      if(q.both){
        profile="anon";
        assert(me().devices.find(d=>d.id===q.other).revoked);
        await assert.rejects(s.prepareOwnDevicePacket(profile,q.other));
        profile="fast";
      }
      return true;
    default:throw Error();
  }
}
async function main(){
  for await(const line of createInterface({input:process.stdin})){
    try{console.log(JSON.stringify({ok:true,data:await run(JSON.parse(line))}));}
    catch(e){console.log(JSON.stringify({ok:false,where:String(e.stack).split("\n").slice(1,5)
      .map(s=>s.match(/codec\.cjs:(\d+)/)?.[1]??"-")}));}
  }
}
main().catch(()=>{process.exitCode=1;});
