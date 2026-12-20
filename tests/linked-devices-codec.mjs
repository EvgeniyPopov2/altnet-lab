// Синтетический аккаунт в памяти одной ВМ. Пароль стенда совпадает на всех ВМ.
import assert from "node:assert/strict";
import {createInterface} from "node:readline";
import {AccountService} from "../ui/altnet-ui/src/core/identity/accountService";
import {captureChat,captureLook,collectMail,mergeMail} from "../ui/altnet-ui/src/core/identity/deviceSpace";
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
      await s.deviceSpace(profile,(state,by)=>{
        state.enabled=true;state.login=s.lastUnlock();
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
      s.lock();await s.unlock(password);
      let mail;
      const view=await s.deviceSpace(profile,state=>{state.login=s.lastUnlock();mail=mergeMail(state,book());});
      for(const i of [1,2,3]){
        assert(view.lines.some(x=>x.text==="Встреча "+i));
        assert(mail.rows.some(x=>x.subject==="Задание "+i));
        assert(mail.drafts.some(x=>x.subject==="Ответ "+i));
      }
      assert.equal(view.look.accent,"mint");
      assert.equal(Object.values(view.peers).filter(p=>p.login>0).length,2);
      profile="anon";
      assert.equal((await s.deviceSpace(profile)).count,0);
      profile="fast";
      return identity();
    }
    case "revoke":
      await s.revokePair(profile,q.id);return true;
    case "deny":
      assert(me().devices.find(d=>d.id===q.id).revoked);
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
