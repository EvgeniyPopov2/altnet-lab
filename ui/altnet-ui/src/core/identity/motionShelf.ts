import {base64url} from "jose";
import {communityData,type AccountSession} from "./account";
import {digest,requireValue} from "./accountCrypto";
import type {Profile} from "./accountRoster";
import {checkMedia,type MotionKind} from "./messageMedia";
import {fileDigest} from "./attachmentCrypto";
import {requireCleanAttachment} from "../security/cdr";

export type MotionItem={id:string;kind:MotionKind;name:string;pack:string;favorite:boolean;file:File};
export type MotionChange={op:"add";kind:MotionKind;name:string;pack?:string;file:File}|{op:"move";id:string;pack:string}|{op:"favorite"|"remove";id:string};
const MAX_ITEMS=24;
const MAX_ITEM=2*1024*1024;
const MAX_TOTAL=12*1024*1024;
function title(s:string){
  requireValue(typeof s==="string"&&!!s.trim()&&s.length<=42&&!/[\p{Cf}\p{Cc}]/u.test(s));
  return s.trim();
}
function collection(value?:string){
  const name=title(value??"Мои анимации");
  requireValue(name.length<=32);
  return name;
}
export async function editMotion(session:AccountSession,profile:Profile,store:Pick<Storage,"getItem"|"setItem">&Partial<Pick<Storage,"removeItem">>,check:()=>void,change?:MotionChange):Promise<MotionItem[]>{
  const prefix="altnet.motion.v1."+await digest(profile+"|"+session.personas[profile].id+"|"+session.deviceIds[profile])+".";
  const items:MotionItem[]=[];
  let free="",used=0;
  let target:{key:string;value:string;json:string}|undefined;
  for(let n=0;n<MAX_ITEMS;n++){
    check();
    const key=prefix+n,value=store.getItem(key);
    if(value===null){free||=key;continue;}
    const json=await communityData(session,profile,"read",value,"motion");
    const {slot,name,kind,data,favorite,pack}=JSON.parse(json);
    requireValue(slot===key&&(kind==="gif"||kind==="animated")&&typeof data==="string"&&typeof favorite==="boolean");
    const bytes=Uint8Array.from(base64url.decode(data));
    requireValue(bytes.length<=MAX_ITEM);
    checkMedia(kind,bytes.buffer);
    const id=await fileDigest(bytes);
    check();
    used+=bytes.length;
    requireValue(used<=MAX_TOTAL);
    items.push({id,kind,name:title(name),pack:collection(pack),favorite,file:new File([bytes],"motion.gif",{type:"image/gif",lastModified:0})});
    if(change&&change.op!=="add"&&id===change.id)target={key,value,json};
  }
  check();
  if(change){
    if(change.op==="add"){
      requireCleanAttachment(change.file);
      const bytes=new Uint8Array(await change.file.arrayBuffer());
      checkMedia(change.kind,bytes.buffer);
      const id=await fileDigest(bytes);
      requireValue(!items.some(x=>x.id===id),"Эта анимация уже есть в библиотеке.");
      requireValue(free&&bytes.length<=MAX_ITEM&&used+bytes.length<=MAX_TOTAL,"Недостаточно места в библиотеке.");
      const sealed=await communityData(session,profile,"write",JSON.stringify({
        slot:free,name:title(change.name),pack:collection(change.pack),kind:change.kind,data:base64url.encode(bytes),favorite:false
      }),"motion");
      check();
      requireValue(store.getItem(free)===null);
      store.setItem(free,sealed);
    }else{
      requireValue(target);
      const {key,value,json}=target;
      const data=JSON.parse(json);
      const next=change.op==="remove"?null:await communityData(session,profile,"write",
        JSON.stringify(change.op==="move"?{...data,pack:collection(change.pack)}:{...data,favorite:!data.favorite}),"motion");
      check();
      requireValue(store.getItem(key)===value);
      if(next===null){requireValue(store.removeItem);store.removeItem(key);}else store.setItem(key,next);
    }
    return editMotion(session,profile,store,check);
  }
  return items.sort((a,b)=>Number(b.favorite)-Number(a.favorite));
}
