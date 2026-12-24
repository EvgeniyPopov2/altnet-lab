// Изолированный зашифрованный архив. Внешней доставки нет.
import {createRoot} from "react-dom/client";
import {accountService} from "../../src/core/identity/accountService";
import {defaults,uid} from "../../src/core/mail/organizer";
import ProfileMail from "../../src/screens/ProfileMail";
import "../../src/index.css";

export async function mount(){
  const profile="anon";
  const me=accountService.getSnapshot().profiles![profile];
  const peer=me.contacts[0];
  const edits=new AbortController();
  const archive=await accountService.mailArchive(profile,me.id,me.deviceId,edits.signal);
  if(archive.data!==null)throw Error("Нужен новый ящик");
  const now=Date.now();
  const rows=Array.from({length:14},(_,i)=>({
    id:(100+i).toString(16).padStart(64,"0"),issuer:peer.id,device:peer.devices[0].id,
    subject:"Сигнал "+(100+i),text:"Проверка канала "+(100+i),
    files:[],sent:false,read:false,expires:now+7*86400000-i*60000
  }));
  const settings={...defaults(),pages:10,quick:true,quote:true,markup:true,pane:"right",sendArchive:true,
    tags:[{name:"Тест",color:"#aec048",key:uid()}]};
  await archive.save(JSON.stringify({v:1,owner:me.id,device:me.deviceId,rows,deleted:{},settings}));
  edits.abort();
  const host=document.createElement("main");
  host.style.height="100vh";document.body.appendChild(host);
  const view=createRoot(host);
  view.render(<ProfileMail profile={profile} me={me}/>);
}
