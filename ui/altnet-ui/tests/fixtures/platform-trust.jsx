import {createRoot} from "react-dom/client";
import {useState} from "react";
import Reputation from "../../src/screens/Reputation";
import ReputationMailbox from "../../src/components/identity/ReputationMailbox";
import ReputationNetwork from "../../src/components/identity/ReputationNetwork";
import {accountService as account} from "../../src/core/identity/accountService";
import "../../src/index.css";

const entry={kind:"content",id:"demo",mark:"trusted",label:"Лист"};
const persona={primary:true,contacts:[{id:"north",displayName:"Север",devices:[{id:"phone",label:"Телефон"},{id:"old",revoked:true}]}]};
let app;
export function Mail(){
  const [peer,set]=useState();
  const [received,remove]=useState([{id:"old",sender:"north",history:false},{id:"signed",sender:"north",history:true}]);
  account.removeReceivedReputation=async(profile,id)=>remove(received.filter(r=>r.id!==id));
  account.mailbox=async data=>{
    window.trace.push(data.op);
    const paired={issuer:"north",device:"phone",expires:Date.now()/1000+3600,jobs:[],state:"paired"};
    if(data.op==="disable")set(undefined);
    if(data.op==="auto"||data.op==="accept")set(paired);
    if(data.op==="cardsOn"||data.op==="cardsOff")set({...peer,cards:data.op==="cardsOn"});
    if(data.op==="queue")set({...peer,jobs:[entry]});
    if(data.op==="offer"||data.op==="renew"){set({...paired,state:"offer"});return "test-"+data.op;}
  };
  return <>
    <ReputationMailbox monitor={{status:{phase:"listening",peers:peer?[peer]:[]},supported:true,refresh:()=>{}}}
      persona={persona} entry={entry} entries={[entry]} withdraw={false}/>
    <ReputationNetwork profile="anon" account={{status:"unlocked",profiles:{anon:persona},receivedReputation:{anon:received},receivedReputationCount:{anon:received.length}}}/>
  </>;
}
export function other(){app.render(<Mail/>);}
export async function mount(){
  window.trace=[];
  window.altNetVoice={air:async op=>{
    if(op==="airReputationSend")return {id:"f".repeat(64)};
    if(op!=="airReputationStatus"||window.down)throw Error("Нет связи");
    return [{device:"e".repeat(64),state:"accepted"}];
  }};
  const id=account.getSnapshot().profiles.fast.contacts[0].id;
  await account.setReputation("fast","person",id,"trusted");
  app=createRoot(document.body.appendChild(document.createElement("main")));
  app.render(<Reputation profile="fast"/>);
}
