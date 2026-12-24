// Изолированный зашифрованный архив. Внешней доставки нет.
import {createRoot} from "react-dom/client";
import {accountService} from "../../src/core/identity/accountService";
import {defaults,uid} from "../../src/core/mail/organizer";
import ProfileMail from "../../src/screens/ProfileMail";
import "../../src/index.css";

export async function mount(attachments=false,registry=false){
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
  if(attachments){
    const fixture=window as Window & {
      mailRecords:object;mailPeer:object;scans:number;
      delayScan?:boolean;rejectScan?:boolean;confirmed?:boolean;finishScan?:()=>void;
    };
    const {unpackLetter}=await import("../../src/core/mail/letter");
    const text=new TextEncoder().encode("AltNet QA");
    const files=[{kind:"txt",size:text.length}];
    const letter={subject:rows[0].subject,text:rows[0].text,files};
    Object.assign(rows[0],{files});
    Object.assign(rows[1],{sent:true,read:true,via:{from:"",to:"",auto:false,reply:rows[0].id}});
    const header=new TextEncoder().encode(JSON.stringify({v:1,...letter}));
    const data=new Uint8Array(4+header.length+text.length);
    new DataView(data.buffer).setUint32(0,header.length);
    data.set(header,4);data.set(text,4+header.length);
    fixture.scans=0;
    fixture.mailRecords={linuxSites:true,async batch(bucket:string,[{op,key,value}]:{op:string;key:string;value:ArrayBuffer}[]){
      if(bucket!=="document-cdr"||op!=="sanitize"||key!=="txt")throw Error("Unexpected request");
      fixture.scans++;
      if(fixture.delayScan)await new Promise<void>(resolve=>{fixture.finishScan=resolve;});
      return [fixture.rejectScan?null:value.slice(0)];
    }};
    fixture.mailPeer={
      list:async (op:string)=>op==="outbox"?[{id:rows[1].id,helpers:["lab"]}]:op==="inbox"?[{id:rows[0].id}]:[],
      proofs:async()=>fixture.confirmed?1:0,
      readLetter:(_:unknown,i:number)=>unpackLetter(data,()=>{},i),
    };
  }
  const settings={...defaults(),...(attachments?{interval:0}:{}),pages:10,quick:true,quote:true,markup:true,pane:"right",sendArchive:true,
    tags:[{name:"Тест",color:"#aec048",key:uid()}]};
  const searches=registry?[{state:"conflict",question:{profile,name:"oldqa",nonce:"0".repeat(48),
    via:{id:peer.id,device:peer.devices[0].id},until:now+3600000}}]:[];
  await archive.save(JSON.stringify({v:1,owner:me.id,device:me.deviceId,rows,deleted:{},settings,searches}));
  edits.abort();
  const host=document.createElement("main");
  host.style.height="100vh";document.body.appendChild(host);
  const view=createRoot(host);
  view.render(<ProfileMail profile={profile} me={registry?{...me,canRestoreMail:true}:me}/>);
}
