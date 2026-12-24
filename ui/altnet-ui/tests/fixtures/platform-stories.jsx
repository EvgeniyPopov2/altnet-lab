import {createRoot} from "react-dom/client";
import {accountService as account} from "../../src/core/identity/accountService";
import {momentKey} from "../../src/core/identity/dialog";
import StoryFeed from "../../src/components/identity/StoryFeed";
import "../../src/components/identity/messagesMedia.css";
import "../../src/index.css";

export async function mount(){
  const profile="fast";
  const host=document.createElement("main");document.body.appendChild(host);
  const el=document.createElement("canvas");
  el.width=el.height=180;
  const ctx=el.getContext("2d");
  ctx.fillStyle="white";ctx.fillRect(0,0,180,180);
  ctx.fillStyle="blue";ctx.fillRect(48,48,84,84);
  const file=new File([await new Promise(r=>el.toBlob(r))],"photo.png",{type:"image/png"});
  window.image=el.toDataURL();
  const contacts=account.getSnapshot().profiles.fast.contacts;
  const asset={id:"a".repeat(64),kind:"png"};
  const row={...asset,size:file.size,expires:Date.now()+60000};
  let saved=false;
  window.files=()=>({
    list:async where=>where==="inbox"?(saved?[row]:[]):window.down?[]:[row],
    receive:async()=>file,
    cacheStory:async()=>{saved=true;},
  });
  await account.deviceSpace(profile,s=>{
    s.moments??={};
    contacts.forEach((c,i)=>{
      const key=momentKey({contact:c.id,device:c.devices[0].id},false);
      s.moments[key]={issued:Date.now()-i*5000,status:"Лента "+i,story:"Кадр",...(i?{}:{asset})};
    });
  });
  createRoot(host).render(<StoryFeed profile={profile}/>);
}
