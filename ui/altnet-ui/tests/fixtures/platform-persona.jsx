import {createRoot} from "react-dom/client";
import {useEffect,useRef} from "react";
import IdentityPanel,{IdentityWelcome} from "../../src/components/identity/IdentityPanel";
import {VerifiedContact} from "../../src/components/identity/IdentityContacts";
import AppearanceDialog from "../../src/components/AppearanceDialog";
import ProfileHighlights from "../../src/components/identity/ProfileHighlights";
import {accountService as account} from "../../src/core/identity/accountService";
import {blankSlide} from "../../src/core/identity/storySeries";
import "../../src/index.css";

let app,live;
const profile="fast";
function Theme(){
  const dialog=useRef(null);
  useEffect(()=>dialog.current.showModal(),[]);
  return <AppearanceDialog dialog={dialog} value="pulse" accent="lime"/>;
}
export function display(which){
  const persona=live.profiles.fast;
  app.render(which==="contact"?<VerifiedContact profile={profile} contact={persona.contacts[0]}/>:
    which==="highlight"?<ProfileHighlights profile={profile} self id={persona.id}/>:
    which==="theme"?<Theme/>:
    <IdentityPanel profile={profile} account={which==="error"?{status:"error",error:"Тест"}:live}
      invitation={{sequence:1,value:""}} setBackup={()=>window.trace.push("cleared")}/>);
}
export async function mount(){
  window.trace=[];
  app=createRoot(document.body.appendChild(document.createElement("main")));
  const data=account.getSnapshot(),owner=data.profiles.fast;
  live={...data,profiles:{...data.profiles,fast:{...owner,devices:[...owner.devices,{id:"demo",label:"Лаборатория"}]}}};
  window.native=true;
  account.initialize=async()=>display("live");
  account.changeNativePassword=async()=>{if(!window.confirmed)throw Error("Отменено в системе");return true;};
  Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>window.trace.push(text===owner.fingerprint)}});
  window.altNetVoice={air:async op=>{window.trace.push(op);if(op!=="airNetworkInvite")throw Error();return true;}};
  window.addEventListener("altnet-open-contact-air",e=>window.trace.push(e.detail===owner.contacts[0].id));
  const summary=account.getReputationSummary.bind(account);
  account.getReputationSummary=async(...args)=>{if(!window.network)throw Error("Нет связи");return summary(...args);};
  account.storyArchive=async()=>({items:[{id:"north",status:"Обложка",pinned:true,time:Date.now()}],
    opened:{slides:[{...blankSlide(),text:"Полюс"}],melody:0,volume:0}});
  app.render(<IdentityWelcome status="locked" open={()=>display("error")}/>);
}
