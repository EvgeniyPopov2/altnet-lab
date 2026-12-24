import {createRoot} from "react-dom/client";
import {useState} from "react";
import WorkspaceHome from "../../src/screens/WorkspaceHome";
import SharedArt from "../../src/components/identity/SharedArt";
import ProfileSiteImport from "../../src/components/ProfileSiteImport";
import {accountService} from "../../src/core/identity/accountService";
import "../../src/index.css";

function Home(){
  const [profile,changeProfile]=useState("fast");
  const [panic,security]=useState(false);
  return <>
    <WorkspaceHome {...{profile,panic,changeProfile}} available contacts={[]} servers={[]}
      explore={()=>window.trace.push("explore")} security={()=>security(!panic)}
      openProfile={()=>window.trace.push("settings")}/>
    <SharedArt profile={profile} busy={false} pick={(f,k)=>window.trace.push([f.name,k])}/>
    <ProfileSiteImport key={profile} profile={profile} mesh root="test" path="index.html"
      onReady={()=>window.trace.push("ready")}/>
  </>;
}
export function mount(){
  window.altNetSecurity={contactCar:true,mailbox:true,mailStatus:async()=>({phase:window.phase??"retry"})};
  accountService.uploadSignal=()=>new AbortController().signal;
  accountService.deviceSpace=async()=>({enabled:true,media:true,library:true,shared:[
    {by:"one",id:"a",ready:true,favorite:true,name:"Свет",kind:"sticker",pack:"Маяк"},
    {by:"two",id:"b",ready:false,favorite:false,name:"Огонь",kind:"sticker",pack:"Порт"}]});
  accountService.sharedArtwork=async()=>{
    const blob=await new Promise(r=>document.createElement("canvas").toBlob(r));
    return new File([blob],"light.png",{type:"image/png"});
  };
  createRoot(document.body.appendChild(document.createElement("main"))).render(<Home/>);
}
