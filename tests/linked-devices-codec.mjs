// Синтетический аккаунт в памяти одной ВМ. Пароль стенда совпадает на всех ВМ.
import assert from "node:assert/strict";
import {spawnSync} from "node:child_process";
import {unlockAccount,lockAccount} from "../ui/altnet-ui/src/core/identity/account";
import {space} from "../ui/altnet-ui/src/core/identity/deviceSpace";
import {createInterface} from "node:readline";
import {AccountService} from "../ui/altnet-ui/src/core/identity/accountService";
import {captureChat,captureLook,collectMail,mergeMail} from "../ui/altnet-ui/src/core/identity/deviceSpace";
import {captureChannels,captureFile,chunk} from "../ui/altnet-ui/src/core/identity/deviceContent";
import {fileDigest} from "../ui/altnet-ui/src/core/identity/attachmentCrypto";
import {defaults,uid} from "../ui/altnet-ui/src/core/mail/organizer";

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
    case "write":{
      const id=String(q.index).repeat(64),expires=Date.now()+86400000;
      const dataBytes=new Uint8Array(chunk+57).fill(64+q.index),cid=await fileDigest(dataBytes);
      await s.deviceSpace(profile,(state,by)=>{
        state.enabled=true;state.media=true;state.login=s.lastUnlock();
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
      assert.equal(view.files.length,2);
      for(const f of view.files){
        assert.equal(f.parts,2);
        assert(view.channels.some(r=>r.by===f.by&&r.posts[0]?.text==="История "+Number(f.id[0])));
        await assert.rejects(s.deviceAttachment(profile,f.by,f.id),/клиенте Ubuntu/);
      }
      assert.equal(Object.values(view.peers).filter(p=>p.login>0).length,2);
      profile="anon";
      assert.equal((await s.deviceSpace(profile)).count,0);
      profile="fast";
      return identity();
    }
    case "scan":{
      const session=await unlockAccount(account.vault,password);
      const old=window.location;
      try{
        const st=await space(session,profile,window.localStorage,()=>{});
        const f=Object.values(st.s.files).find(x=>x.by!==st.device);
        // This guest has no Gecko UI. Use the same installed scanner with the same stdin as the native bridge.
        window.location={protocol:"resource:",hostname:"altnet-workspace"};
        window.altNetRecords={linuxSites:true,batch:async (bucket,[change])=>{
          assert.equal(bucket,"document-cdr");assert.equal(change.op,"sanitize");assert.equal(change.key,"txt");
          const result=spawnSync("/usr/bin/python3",["-IB","/opt/altnet-browser/Browser/altnet-linux/document_cdr.py","txt"],
            {input:Buffer.from(change.value),timeout:170000,maxBuffer:160000});
          assert.equal(result.status,0);
          return [Uint8Array.from(result.stdout).buffer];
        }};
        const clean=await st.files.download(f.by,f.id);
        assert.equal(await fileDigest(new Uint8Array(await clean.arrayBuffer())),f.cid);
        return true;
      }finally{delete window.altNetRecords;window.location=old;lockAccount(session);}
    }
    case "revoke":
      await s.revokePair(profile,q.id);return true;
    case "deny":
      assert(me().devices.find(d=>d.id===q.id).revoked);
      assert(!(await s.deviceSpace(profile)).files.some(f=>f.by===q.id));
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
