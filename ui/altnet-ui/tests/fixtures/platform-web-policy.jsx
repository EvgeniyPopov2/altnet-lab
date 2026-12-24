import {createRoot} from "react-dom/client";
import {useState,useRef} from "react";
import BrowserAlt from "../../src/screens/BrowserAlt";
import {createBrowserTab} from "../../src/core/sites/browserNavigation";
import {upsertPublishedSite} from "../../src/core/sites/published";
import "../../src/index.css";

function Test({profile,url}){
  const [tabs,setTabs]=useState(()=>[createBrowserTab(url)]);
  const [activeId,setActiveId]=useState(tabs[0].id);
  const closedTabs=useRef({fast:[],anon:[]});
  const [panic,toggle]=useState(false);
  return <BrowserAlt tabs={tabs} setTabs={setTabs} activeId={activeId} setActiveId={setActiveId}
    closedTabs={closedTabs} privacyProfile={profile} sections={{}} onNavConsumed={()=>{}}
    onOpenBuilder={()=>window.trace.push("builder")} onDiscover={q=>window.trace.push(q)}
    securityActions={{panic,togglePanic:()=>toggle(!panic),openProfile:()=>window.trace.push("settings")}}/>;
}
let app,serial=0;
export function show(profile="anon",url="alt://home"){
  app.render(<Test key={++serial} profile={profile} url={url}/>);
}
export async function mount(){
  await upsertPublishedSite({slug:"qa-local",title:"Полюс",html:"<p>Полюс</p>"});
  const log=["example.org","example.net"].map(host=>({host,at:Date.now()}));
  const state={remember:true,language:"off",rules:[],log,count:1};
  window.altNetSecurity={
    async torWeb(op,key,value){
      if(op==="connect"||op==="start"||op==="stop"){window.trace.push([op,key]);return true;}
      if(op==="configure"&&key==="rule"){
        if(window.delayRule)await new Promise(resolve=>window.releaseRule=resolve);
        if(window.failRule)throw Error();
        state.rules=state.rules.filter(([h])=>h!==value.host);
        if(value.action!=="default")state.rules.push([value.host,value.action]);
      }
      if(op==="configure"&&key==="language")state.language=value;
      if(op==="configure"&&key==="history"){state.remember=value;if(!value)state.log=[];}
      if(op==="delete")state.log=state.log.filter(r=>value&&r.host!==value);
      return structuredClone(state);
    },
    async windowsMesh(op){
      window.trace.push(op);
      if(op==="meshState"&&window.delayMesh)return new Promise(resolve=>window.releaseMesh=()=>resolve(false));
      return op==="meshStart";
    }
  };
  app=createRoot(document.body.appendChild(document.createElement("main")));
  show();
}
