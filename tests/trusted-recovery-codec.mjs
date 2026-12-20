// Синтетические клиенты живут только в памяти отдельного процесса на каждой ВМ.
import assert from "node:assert/strict";
import {createInterface} from "node:readline";
import {AccountService} from "../ui/altnet-ui/src/core/identity/accountService";
import {digest,random} from "../ui/altnet-ui/src/core/identity/accountCrypto";
import {updateInvitation} from "../ui/altnet-ui/src/core/identity/account";

const clients=new Map(),storage=new Map();
globalThis.BroadcastChannel=undefined;
globalThis.window=Object.assign(new EventTarget(),{location:{protocol:"https:"},localStorage:{
  getItem:k=>storage.get(k)??null,setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)
}});
function fresh(profile){
  let row=null;
  const store={read:async()=>structuredClone(row),write:async(revision,next,signal)=>{
    signal?.throwIfAborted();assert.equal(revision,row?.revision??0);row=structuredClone(next);
  }};
  return {s:new AccountService(store,undefined,()=>profile),password:random()};
}
async function run(q){
  const {op,actor,profile:p,name,net}=q;
  if(["new","ask"].includes(op)){
    assert(!clients.has(actor));
    clients.set(actor,fresh(p));
  }
  const state=clients.get(actor);
  const {s,password}=state;
  const me=()=>s.getSnapshot().profiles[p];
  const entry=async()=>({id:me().id,device:me().deviceId,card:await s.exportCard(p)});
  const deviceName="Lab-"+actor;
  const reopen=async()=>{s.lock();await s.unlock(password);};
  switch(op){
    case "new":{
      state.code=(await s.register({name:"North",callsign:"N",fastName:"East",fastCallsign:"E",password,deviceName})).recoveryCode;
      if(!q.author)return entry();
      const ticket=await s.claimNetworkName(p,net,name,true);
      await s.setMailName(p,name);
      return {...await entry(),ticket};
    }
    case "linked":{
      const active=me().devices.filter(d=>!d.revoked&&d.id!==me().deviceId);
      assert.equal(active.length,1);
      return {id:me().id,device:active[0].id};
    }
    case "public":return entry();
    case "trust":
      await s.trustContact(p,q.peer.card,q.peer.id);
      await s.setReputation(p,"person",q.peer.id,"trusted");
      return true;
    case "enroll":
      return s.approveEnrollment(q.request,q.pairingCode);
    case "give":{
      const parts=await s.prepareRecovery(p,q.mode,q.helpers,state.code,q.phrase,password);
      assert(!JSON.stringify(parts).includes(state.code));
      return {parts,previous:await entry()};
    }
    case "keep":{
      state.plan=(await s.storeRecoveryPart(p,q.packet)).plan;
      assert(!JSON.stringify([...storage]).includes(q.packet));
      await reopen();
      assert.equal((await s.recoveryList(p))[0].plan,state.plan);
      return true;
    }
    case "loss":
      s.lock();clients.delete(actor);
      return true;
    case "ask":{
      const {pending,request,check}=await s.requestRecovery(p,q.mode,password);
      state.pending=pending;
      return {request,check};
    }
    case "help":{
      const consent=(check,pw)=>s.approveRecovery(p,state.plan,q.request,check,pw);
      await assert.rejects(consent("wrong",password));
      await assert.rejects(consent(q.check,"wrong-password"));
      return consent(q.check,password);
    }
    case "recover":{
      const {responses,phrase,previous}=q;
      const expectedOwner=previous.id;
      const restore=(changes={})=>s.finishRecovery({responses,expectedOwner,password,deviceName,phrase,pending:state.pending,...changes});
      await assert.rejects(restore({phrase:phrase+" xyz"}));
      await assert.rejects(restore({expectedOwner:"0".repeat(64)}));
      if(responses.length===2){
        await assert.rejects(restore({responses:[responses[0]]}));
        await assert.rejects(restore({responses:[responses[0],responses[0]]}));
      }
      state.code=(await restore()).recoveryCode;
      delete state.pending;
      await reopen();
      const current=await entry();
      assert.equal(current.id,expectedOwner);
      assert.equal(me().mailName,name);
      assert(me().primary);
      assert.equal(me().contacts.length,3);
      assert.equal(me().devices.filter(d=>!d.revoked).length,1);
      const next=await updateInvitation(previous.card,current.card,p);
      assert(next.devices.some(d=>d.id===previous.device&&d.revoked));
      const {request:proof,writer}=await s.mailControl(p,net,name,expectedOwner,await digest(random()),state.code);
      assert(!JSON.stringify(proof).includes(s.getSnapshot().profiles[p==="fast"?"anon":"fast"].id));
      return {writer,proof};
    }
    default:throw Error();
  }
}
async function main(){
  for await(const line of createInterface({input:process.stdin})){
    try{console.log(JSON.stringify({ok:true,data:await run(JSON.parse(line))}));}
    catch(e){
      // Не возвращаем значения аргументов, даже при неудачной проверке.
      console.log(JSON.stringify({ok:false,where:String(e.stack).split("\n").filter(s=>/^ +at /.test(s)).slice(0,4)
        .map(s=>s.match(/codec\.cjs:(\d+)/)?.[1]??"-")}));
    }
  }
}
main().catch(()=>{process.exitCode=1;});
