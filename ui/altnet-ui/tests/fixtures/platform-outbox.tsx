// Сеанс и зашифрованная очередь настоящие. У стенда нет доступа к отправке.
import {createRoot} from "react-dom/client";
import {accountService} from "../../src/core/identity/accountService";
import {address} from "../../src/core/mail/letter";
import {openMail} from "../../src/core/mail/mailbox";
import {uid} from "../../src/core/mail/organizer";
import MailComposer from "../../src/screens/MailComposer";
import ProfileMail from "../../src/screens/ProfileMail";
import "../../src/index.css";

export async function outbox(){
  const profile="anon";
  const me=accountService.getSnapshot().profiles![profile];
  const peer=me.contacts[0],controller=new AbortController();
  const session=await openMail(profile,me.id,me.deviceId,controller.signal,()=>{});
  const node=document.createElement("main");
  node.style.height="100vh";document.body.appendChild(node);
  const root=createRoot(node);
  const c={...session.snapshot().settings,undo:10,hotkeys:true,sendArchive:true};
  let attempts=0;
  const local={...session,send:async()=>{attempts++;throw Error("Внешняя отправка на стенде запрещена.");}};
  const draft=(subject:string)=>({address:address(profile,peer.id),device:peer.devices[0].id,
    key:uid(),subject,text:"Запись в очередь",updated:Date.now()});
  const second=draft("Отменяемое письмо");
  await session.schedule(second,Date.now()+7200000);
  root.render(<MailComposer profile={profile} initial={{...draft("Письмо из очереди"),reply:"a".repeat(64),from:"retired"}}
    live c={c} alias={()=>undefined} session={local} close={()=>{
      if(session.snapshot().plans.length!==2)throw Error("Не удалось записать письмо");
      controller.abort();
      root.render(<ProfileMail profile={profile} me={me}/>);
    }}/>);
  return ()=>attempts;
}
