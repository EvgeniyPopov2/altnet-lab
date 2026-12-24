import {createRoot} from "react-dom/client";
import {accountService} from "../../src/core/identity/accountService";
import {TransferList} from "../../src/components/identity/ContactFiles";
import MessagePlayer from "../../src/components/identity/MessagePlayer";
import MessageSiteText from "../../src/components/MessageSiteText";
import orbit from "../../src/components/identity/motion/orbit.gif?inline";
import "../../src/components/identity/messagesMedia.css";
import "../../src/components/identity/contactFiles.css";

export async function mount(){
  const profile="fast";
  const [peer,helper]=accountService.getSnapshot().profiles.fast.contacts;
  const host=document.createElement("main");document.body.appendChild(host);
  const sent=[],incoming={id:"a".repeat(64),saved:true,sent:false,count:0,paused:true,kind:"txt",size:500000,expires:Date.now()+60000};
  const trace=window.trace=[];
  let pack;
  window.files=(_profile,_id,_device,signal,scope)=>scope==="dm-pack"?{
    postPack:async raw=>{pack=raw.slice();},
    list:async()=>pack?[{...incoming,size:pack.length}]:[],
    routeBytes:async()=>window.corrupt?new Uint8Array(2):pack.slice(),
  }:{
    list:async where=>{
      if(where==="list"&&window.down)throw Error();
      return where==="inbox"?[incoming]:where==="outbox"?sent:[];
    },
    send:async(file,report,caption)=>{
      trace.push([file.name,caption]);
      sent.push({...incoming,id:"b".repeat(64),sent:true,paused:false,count:128,helper:"store"});
      return sent[0].id;
    },
    confirmed:async()=>{if(window.down)throw Error();return true;},
    renew:async()=>trace.push("renew"),
    forget:async()=>sent.pop(),
    receive:async(row,report)=>{
      if(window.mode==="pause"){
        report("receive",1,3);
        await new Promise(resolve=>signal.addEventListener("abort",resolve,{once:true}));
        signal.throwIfAborted();
      }
      if(window.mode==="block")throw Error("Проверка отклонила файл");
      return {save:async()=>{trace.push("save");return "copy.txt";},close:async()=>trace.push("close")};
    },
    pause:async()=>{trace.push("pause");incoming.paused=true;},
  };
  window.addEventListener("altnet:contact-invite",e=>trace.push(e.detail.uri));
  const voice=new File([new Uint8Array(44)],"test.ogg");
  createRoot(host).render(<section className="cf cf-thread">
    <MessageSiteText text={"alt://join/v1/"+"a".repeat(160)+"."} onOpenSite={()=>trace.push("wrong")}/>
    <MessagePlayer kind="animated" url={orbit}/>
    <MessagePlayer kind="voice" url={window.clip} file={voice}/>
    <TransferList profile={profile} issuer={peer.id} device={peer.devices[0].id}
      helper={{id:helper.id,device:helper.devices[0].id}} thread record/>
  </section>);
}
