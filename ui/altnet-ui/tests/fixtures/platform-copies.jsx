import {createRoot} from "react-dom/client";
import {useState} from "react";
import {accountService as account} from "../../src/core/identity/accountService";
import {changeEvent} from "../../src/core/identity/deviceSpace";
import {CopyDownload} from "../../src/components/identity/DeviceCopies";
import {ReplicaSettings,SessionNotice} from "../../src/components/identity/ReplicaSettings";
import DeviceSyncPanel from "../../src/components/identity/DeviceSyncPanel";
import {DeviceExchange} from "../../src/components/identity/TorDeviceSync";
import "../../src/index.css";

const persona={id:"lab",deviceId:"a",devices:[{id:"a",label:"Первое"},{id:"b",label:"Второе"},{id:"c",label:"Третье",revoked:true}]};
const state={peers:{},channels:[],records:{},media:false,enabled:false};
const file={id:"test",by:"b",parts:1,size:6,kind:"txt",expires:Date.now()+60000};
function Test(){
  const [status,show]=useState();
  const refresh=()=>show({phase:"listening",peers:window.exchange?[{own:true,issuer:"lab",device:"b",state:"synced",lastSeen:Math.floor(Date.now()/1000),expires:Date.now()/1000+86400}]:[]});
  return <section className="id-panel">
    <SessionNotice persona={persona} profile="anon" open={()=>window.trace.push("review")}/>
    <ReplicaSettings persona={persona} profile="anon"/>
    <DeviceSyncPanel persona={persona} profile="anon"/>
    <DeviceExchange persona={persona} monitor={{supported:true,refresh,status}} onProtected={()=>{}}/>
    <CopyDownload profile="anon" file={file}/>
    <CopyDownload profile="anon" file={{...file,id:"film",linked:true,kind:"film"}}/>
  </section>;
}
export function mount(){
  account.mailbox=async({op})=>{window.exchange=op==="deviceOn";};
  account.deviceAttachment=async()=>{
    if(!window.scanned)throw Error();
    return new File(["sample"],"sample.txt");
  };
  account.deviceSpace=async(profile,edit)=>{
    if(edit){
      if(window.offline)throw Error("Нет записи");
      edit(state,"a");window.dispatchEvent(new Event(changeEvent));
    }
    return structuredClone(state);
  };
  window.offline=true;
  window.signIn=()=>{window.offline=false;state.peers.b={login:Date.now(),read:0};window.dispatchEvent(new Event(changeEvent));};
  createRoot(document.body.appendChild(document.createElement("main"))).render(<Test/>);
}
