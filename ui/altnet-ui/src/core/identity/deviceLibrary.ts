import {base64url} from "jose";
import {communityData,type AccountSession} from "./account";
import {binaryString,digest,fields,requireValue} from "./accountCrypto";
import type {Profile} from "./accountRoster";
import {fileDigest} from "./attachmentCrypto";
import type {Space,SpaceStore} from "./deviceSpace";
import {editMotion} from "./motionShelf";
import {workspaceRecords} from "../nativeWorkspaceRecords";
import {checkMedia} from "./messageMedia";

// Each device owns its catalogue. A receiver never republishes a mirror as its own.
// The signed device page carries either the catalogue or a single requested block.
const block=40*1024;
const invalid="Не удалось проверить библиотеку устройства.";
const count=(n:number)=>Math.ceil(n/block);
const seq=(n:number)=>Number.isSafeInteger(n)&&n>=0&&n<2**48;
export type Artwork={id:string;kind:"png"|"gif"|"animated";name:string;pack:string;favorite:boolean;size:number};
type Catalogue={n:number;items:Artwork[];have:Record<string,number>};
export type LibraryState={library?:boolean;libraryRev?:number;mirrors?:Record<string,Catalogue>};
type Request={id:string;part:number};
export type LibraryPeer={seen:number;need?:Request};
export type LibraryPage={ack:number;need?:Request;n?:number;items?:Artwork[];piece?:Request&{body:string}};
const hash=(id:string)=>typeof id==="string"&&/^cidv1-sha256-[a-f0-9]{64}$/.test(id);
function title(t:string,len:number){
  return typeof t==="string"&&t===t.trim()&&!!t&&t.length<=len&&!/[\p{Cf}\p{Cc}\p{Zl}\p{Zp}]/u.test(t);
}
function validate(items:Artwork[]){
  requireValue(Array.isArray(items)&&items.length<=72,invalid);
  let png=0,bytes=0,motion=0,total=0;
  const ids=new Set<string>();
  for(const a of items){
    fields(a,["id","kind","name","pack","favorite","size"]);
    requireValue(hash(a.id)&&!ids.has(a.id)&&typeof a.favorite==="boolean"&&title(a.name,42)&&
      title(a.pack,32)&&seq(a.size)&&a.size>0,invalid);
    ids.add(a.id);
    if(a.kind==="png"){png++;bytes+=a.size;}
    else{
      requireValue(a.kind==="gif"&&a.size<=2097152||a.kind==="animated"&&a.size<=1048576,invalid);
      motion++;total+=a.size;
    }
  }
  requireValue(png<=48&&bytes<=270000&&motion<=24&&total<=12*1048576,invalid);
}
function request(r:Request){
  requireValue(hash(r.id)&&seq(r.part)&&r.part<52,invalid);
}
const pending=new WeakMap<Space,{by:string;id:string;part:number;body:string}>();
function available(s:Space){return s.enabled&&s.media&&s.library&&!s.paused;}
function needed(c?:Catalogue){
  const next=c?.items.find(a=>c.have[a.id]<count(a.size));
  return next&&{id:next.id,part:c!.have[next.id]};
}
export function acceptLibrary(s:Space,by:string,page:LibraryPage):LibraryPeer{
  fields(page,["ack",...("need" in page?["need"]:[]),...("n" in page?["n"]:[]),
    ...("items" in page?["items"]:[]),...("piece" in page?["piece"]:[])]);
  requireValue(seq(page.ack)&&page.ack<=(s.libraryRev??0),invalid);
  if("need" in page){
    fields(page.need,["id","part"]);request(page.need!);
    requireValue(page.ack>0,invalid);
  }
  const peer={seen:page.ack,...(page.need?{need:page.need}:{})};
  const old=s.mirrors?.[by];
  if(!("n" in page)){
    requireValue(!("items" in page)&&!("piece" in page),invalid);
    return peer;
  }
  const n=page.n!;
  requireValue(seq(n)&&n>0&&("items" in page)!==("piece" in page),invalid);
  if("items" in page){
    const items=page.items!;
    validate(items);
    if(old&&old.n>=n)return peer;
    const have:Record<string,number>={};
    for(const a of items){
      const same=old?.items.find(x=>x.id===a.id&&x.size===a.size&&x.kind===a.kind);
      have[a.id]=same?old!.have[a.id]:0;
    }
    const others=Object.entries(s.mirrors??{}).filter(([id])=>id!==by).flatMap(([,c])=>c.items);
    requireValue([...others,...items].reduce((sum,a)=>sum+a.size,0)<=32*1048576,"Для медиатеки других устройств выделено 32 МиБ.");
    (s.mirrors??={})[by]={n,items,have};
  }else{
    const piece=page.piece!;
    fields(piece,["id","part","body"]);request(piece);
    const ask=needed(old);
    if(!old||n!==old.n||ask?.id!==piece.id||ask.part!==piece.part)return peer;
    const size=old.items.find(a=>a.id===piece.id)!.size;
    binaryString(piece.body,Math.min(block,size-piece.part*block));
    requireValue(!pending.has(s),invalid);
    pending.set(s,{by,...piece});
    old.have[piece.id]++;
  }
  return peer;
}
export function libraryView(s:Space,active?:(by:string)=>boolean){
  const shared=available(s)?Object.entries(s.mirrors??{}).flatMap(([by,c])=>
    (!active||active(by))&&s.peers[by]?.shelf?c.items.map(a=>({...a,by,ready:c.have[a.id]===count(a.size)})):[]):[];
  return {library:!!s.library,shared};
}

export function libraryStorage(session:AccountSession,profile:Profile,store:SpaceStore|undefined,guard:()=>void,key:string,s:Space){
  const active=(by:string)=>session.personas[profile].devices.some(d=>d.id===by&&!d.revoked&&by!==session.deviceIds[profile]);
  const before=structuredClone(s.mirrors??{});
  const stamps=JSON.stringify(s.stamps),enabled=!!available(s);
  function prune(){
    if(available(s)&&(!enabled||!s.libraryRev||stamps!==JSON.stringify(s.stamps)))s.libraryRev=++s.clock;
    for(const by of Object.keys(s.mirrors??{})){
      if(!(s.enabled&&s.media&&s.library&&active(by)&&s.peers[by]?.shelf))delete s.mirrors![by];
    }
  }
  const slot=async(by:string,id:string,part:number)=>"altnet.device-part.v1."+await digest(["library",key,by,id,part].join("|"));
  async function local(){
    const items:Artwork[]=[],files=new Map<string,File>();
    for(const a of s.stamps??[]){
      const bytes=Uint8Array.from(base64url.decode(a.png));
      requireValue(await fileDigest(bytes)===a.id,invalid);
      items.push({id:a.id,name:a.name,pack:a.name,kind:"png",favorite:!!a.favorite,size:bytes.length});
      files.set(a.id,new File([bytes],"stamp.png"));
    }
    requireValue(store,invalid);
    for(const a of await editMotion(session,profile,store,guard)){
      const {id,kind,name,pack,favorite,file}=a;
      items.push({id,kind,name,pack,favorite,size:file.size});files.set(id,file);
    }
    validate(items);
    return {items,files};
  }
  return {prune,async outgoing(by:string,budget:number):Promise<LibraryPage|undefined>{
    if(!available(s)||!active(by))return;
    const incoming=s.mirrors?.[by],need=needed(incoming);
    const reply:LibraryPage={ack:incoming?.n??0,...(need?{need}:{})};
    const p=s.peers[by]?.shelf,n=s.libraryRev;
    if(!p||!n||budget<350||p.seen===n&&!p.need)return reply;
    const {items,files}=await local();
    const fits=(x:LibraryPage)=>new TextEncoder().encode(JSON.stringify(x)).length<=budget;
    if(p.seen!==n){
      const full={...reply,n,items};
      return fits(full)?full:reply;
    }
    const {id,part}=p.need!,file=files.get(id);
    if(!file||part>=count(file.size))return reply;
    const bytes=await file.slice(part*block,(part+1)*block).arrayBuffer();
    guard();
    const piece={...reply,n,piece:{id,part,body:base64url.encode(new Uint8Array(bytes))}};
    return fits(piece)?piece:reply;
  },async flush(){
    const job=pending.get(s);
    if(!job||!s.mirrors?.[job.by])return;
    const k=await slot(job.by,job.id,job.part);
    const sealed=await communityData(session,profile,"write",k+"|"+job.body,"device-part");
    guard();requireValue(store,invalid);store.setItem(k,sealed);
    pending.delete(s);
  },async clean(){
    for(const [by,c] of Object.entries(before))for(const [id,parts] of Object.entries(c.have)){
      for(let i=s.mirrors?.[by]?.have[id]??0;i<parts;i++){
        const k=await slot(by,id,i);
        guard();store?.removeItem?.(k);
      }
    }
  },async open(by:string,id:string){
    const item=libraryView(s,active).shared.find(a=>a.by===by&&a.id===id&&a.ready);
    const api=workspaceRecords();
    requireValue(item&&api?.linuxSites,invalid);
    const bytes=new Uint8Array(item.size);
    try{
      for(let i=0;i<count(item.size);i++){
        const k=await slot(by,id,i);
        guard();
        const raw=store?.getItem(k);
        requireValue(raw,invalid);
        const clear=await communityData(session,profile,"read",raw,"device-part");
        requireValue(clear.startsWith(k+"|"),invalid);
        const data=clear.slice(k.length+1);
        binaryString(data,Math.min(block,item.size-i*block));
        bytes.set(base64url.decode(data),i*block);
      }
      requireValue(await fileDigest(bytes)===id,invalid);
      guard();
      const [safe]=await api.batch("document-cdr",[{op:"sanitize",key:item.kind,value:bytes.buffer}]);
      guard();
      requireValue(safe instanceof ArrayBuffer&&safe.byteLength>0&&safe.byteLength<=2097152,invalid);
      if(item.kind!=="png")checkMedia(item.kind,safe);
      else requireValue(new DataView(safe).getUint32(0)===0x89504e47,invalid);
      return new File([safe],item.kind==="png"?"stamp.png":"motion.gif",{type:item.kind==="png"?"image/png":"image/gif",lastModified:0});
    }finally{if(bytes.byteLength)bytes.fill(0);}
  }};
}
