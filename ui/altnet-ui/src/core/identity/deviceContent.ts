import {base64url} from "jose";
import {communityData,signRead,type AccountSession} from "./account";
import type {Profile} from "./accountRoster";
import {binaryString,boundedText,digest,fields,requireValue} from "./accountCrypto";
import {checkMedia,isMedia,extension,mediaLimit} from "./messageMedia";
import {fileDigest,kinds,MAX_FILE,STREAM_LIMIT,MAIL_LIMIT,type FileKind} from "./attachmentCrypto";
import type {Space,SpaceStore} from "./deviceSpace";
import {canRead,type Store,type Content,type Role} from "../communities/rooms";
import {validId,unpackLetter} from "../mail/letter";
import {workspaceRecords} from "../nativeWorkspaceRecords";

export const chunk=60*1024;
const quota=64*1024*1024;
const invalid="Недопустимая копия с другого устройства.";
const full="Недостаточно места для копий вложений. Исходные файлы сохранены.";
const seq=(n:number)=>Number.isSafeInteger(n)&&n>=0&&n<2**48;
const count=(n:number)=>Math.ceil(n/chunk);
const byteSize=(v:unknown)=>new TextEncoder().encode(JSON.stringify(v)).length;
const tag=/^c[a-f0-9]{15}$/;
const roomScope=/^c[a-f0-9]{15}:[a-f0-9]{64}:[a-f0-9]{64}:[1-9]\d{0,15}:[1-9]\d{0,15}:[1-9]\d{0,15}$/;
type History={root:string;host:string;tag:string;title:string;channel:number;name:string;group:number;posts:Content["posts"]};
type Slice={n:number;by:string;key:string;value:History|null};
export type FileInfo={id:string;contact:string;device:string;scope:string;kind:FileKind;size:number;cid:string;expires:number;sent:boolean;caption:string};
export type Copy=FileInfo&{n:number;by:string;parts:number};
export type LinkedFile=FileInfo&{n:number;by:string;contentKey:string;grant:string;holders:string[]};
export type FileView=Copy&{linked?:true;waiting?:true};
export type ContentState={media?:boolean;links?:Record<string,LinkedFile>;channels?:Record<string,Slice>;files?:Record<string,Copy>};
export type Progress={media?:boolean;got?:number;seen?:number};
export type Extra={ack:number;after:number;rooms:Slice[];links?:LinkedFile[];file?:{meta:Copy;part:number;body:string}};
const historyKey=(by:string,r:History)=>[by,r.tag,r.root,r.host,r.channel,r.group].join(":");
const fileKey=(by:string,id:string)=>by+":"+id;
const removed=(s:Space,f:Copy|LinkedFile)=>f.scope==="mail"&&s.records["mail:"+f.id]?.value===null;
const allowed=(s:Space,f:Copy|LinkedFile)=>f.scope==="dm"||f.scope==="mail"?!removed(s,f):
  Object.values(s.channels??{}).some(r=>r.by===f.by&&r.value&&
    f.scope.startsWith([r.value.tag,r.value.root,r.value.host,r.value.channel,""].join(":")));
function verifyRoom(r:Slice,by:string){
  fields(r,["by","key","n","value"]);
  requireValue(r.by===by&&seq(r.n)&&r.n>0&&typeof r.key==="string"&&r.key.startsWith(by+":")&&
    /^[a-f0-9]{64}:c[a-f0-9]{15}:[a-f0-9]{64}:[a-f0-9]{64}:[1-9]\d{0,15}:\d{1,16}$/.test(r.key),invalid);
  const x=r.value;
  if(x===null)return;
  fields(x,["root","host","tag","title","channel","name","group","posts"]);
  requireValue(validId(x.root)&&validId(x.host)&&tag.test(x.tag)&&seq(x.channel)&&x.channel>0&&seq(x.group)&&
    r.key===historyKey(by,x)&&Array.isArray(x.posts)&&x.posts.length<=12,invalid);
  boundedText(x.title,35,"Сервер");boundedText(x.name,40,"Канал");
  let prev=0;
  for(const p of x.posts){
    fields(p,["id","channel","author","text"]);
    requireValue(p.channel===x.channel&&seq(p.id)&&p.id>prev&&Math.floor(p.id/12)===x.group,invalid);
    boundedText(p.author,32,"Автор");boundedText(p.text,800,"Сообщение");prev=p.id;
  }
}

// No grants, routes, membership proofs, pending messages or third-party keeper boxes.
export function captureChannels(s:Space,by:string,state:Store,owner:string,title:(root:string,tag:string)=>string|undefined){
  if(!s.enabled||!s.media)return;
  const rows=s.channels??={},current=new Set<string>();
  function capture(root:string,host:string,board:Content&{tag:string},role:Role){
    const label=title(root,board.tag);
    if(!label||role==="removed")return;
    for(const c of board.channels){
      if(!canRead(role,c))continue;
      const groups=new Map<number,Content["posts"]>();
      for(const post of board.posts)if(post.channel===c.id){
        const group=Math.floor(post.id/12);
        if(!groups.has(group))groups.set(group,[]);
        groups.get(group)!.push({id:post.id,channel:c.id,author:post.author,text:post.text});
      }
      if(!groups.size)groups.set(0,[]);
      for(const [group,posts] of groups){
        const value={root,host,tag:board.tag,title:label,name:c.name,channel:c.id,group,posts:posts.sort((a,b)=>a.id-b.id)};
        const key=historyKey(by,value);
        current.add(key);
        if(JSON.stringify(rows[key]?.value)===JSON.stringify(value))continue;
        const row={n:++s.clock,by,key,value};
        verifyRoom(row,by);rows[key]=row;
      }
    }
  }
  for(const board of state.hosted)capture(owner,by,board,"moderator");
  for(const l of state.inbox)if(l.packet.kind==="board")capture(l.id,l.device,l.packet,l.packet.role);
  for(const r of Object.values(rows))if(r.by===by&&r.value&&!current.has(r.key))rows[r.key]={...r,n:++s.clock,value:null};
}

function verifyFile(m:Copy,by:string){
  fields(m,["n","by","id","contact","device","scope","kind","size","cid","expires","sent","caption","parts"]);
  requireValue(m.by===by&&validId(by)&&validId(m.id)&&validId(m.contact)&&validId(m.device)&&
    typeof m.scope==="string"&&(m.scope==="dm"||m.scope==="mail"||roomScope.test(m.scope))&&
    typeof m.kind==="string"&&Object.hasOwn(kinds,m.kind)&&m.kind!=="film"&&m.kind!=="webm"&&(!isMedia(m.kind)||m.scope==="dm"&&m.size<=mediaLimit(m.kind))&&(m.kind==="mail")===(m.scope==="mail")&&
    seq(m.size)&&m.size>0&&m.size<=(m.kind==="mail"?MAIL_LIMIT:MAX_FILE)&&seq(m.n)&&m.n>0&&seq(m.n+count(m.size))&&
    m.parts===count(m.size)&&Number.isSafeInteger(m.expires)&&m.expires<=Date.now()+8*86400000&&
    typeof m.cid==="string"&&/^cidv1-sha256-[a-f0-9]{64}$/.test(m.cid)&&typeof m.sent==="boolean"&&
    typeof m.caption==="string"&&byteSize(m.caption)<=602&&!/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u.test(m.caption),invalid);
}
const pending=new WeakMap<Space,{meta:Copy;part:number;data:Uint8Array<ArrayBuffer>}>();
function reserve(s:Space,m:Copy){
  const files=Object.values(s.files??{});
  requireValue(files.length<256&&files.reduce((n,f)=>n+f.size,0)+m.size<=quota,full);
}
export function captureFile(s:Space,by:string,file:FileInfo,data:Uint8Array<ArrayBuffer>){
  if(!s.enabled||!s.media||file.expires<=Date.now())return;
  const k=fileKey(by,file.id);
  if(s.files?.[k])return;
  const meta={...file,n:s.clock+1,by,parts:count(file.size)};
  verifyFile(meta,by);
  requireValue(!pending.has(s)&&file.size===data.byteLength,invalid);
  if(!allowed(s,meta))return;
  reserve(s,meta);
  s.clock+=meta.parts;
  (s.files??={})[k]=meta;
  pending.set(s,{meta,part:0,data});
}
function verifyLink(f:LinkedFile,by:string,local=false){
  fields(f,["id","contact","device","scope","kind","size","cid","expires","sent","caption","n","by","contentKey","grant","holders"]);
  requireValue(validId(by)&&f.by===by&&seq(f.n)&&f.n>0&&validId(f.id)&&validId(f.contact)&&validId(f.device)&&
    (f.kind==="webm"||f.kind==="film"||f.kind==="txt"&&f.size>MAX_FILE)&&seq(f.size)&&f.size>0&&f.size<=STREAM_LIMIT&&
    typeof f.cid==="string"&&/^cidv1-sha256-[a-f0-9]{64}$/.test(f.cid)&&
    typeof f.scope==="string"&&(f.scope==="dm"||roomScope.test(f.scope))&&
    typeof f.caption==="string"&&byteSize(f.caption)<=602&&!/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u.test(f.caption)&&
    typeof f.sent==="boolean"&&Number.isSafeInteger(f.expires)&&f.expires>0&&f.expires<=Date.now()+8*86400000&&
    typeof f.grant==="string"&&(local?f.grant==="":/^[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]{86}$/.test(f.grant)&&f.grant.length<=1024),invalid);
  binaryString(f.contentKey,32);
  requireValue(Array.isArray(f.holders)&&f.holders.length<=12&&f.holders.every(validId)&&new Set(f.holders).size===f.holders.length,invalid);
}

export function captureLink(s:Space,by:string,file:FileInfo,contentKey:string,holders:string[]=[]){
  if(!s.enabled||!s.media||file.expires<=Date.now())return;
  const k=fileKey(by,file.id);
  const prior=s.links?.[k];
  const hints=Array.from(new Set([...holders,...(prior?.holders??[])])).slice(0,12);
  if(prior&&hints.every(h=>prior.holders.includes(h)))return;
  const f={...file,n:s.clock+1,by,contentKey,grant:"",holders:hints};
  verifyLink(f,by,true);
  if(!allowed(s,f))return;
  requireValue(prior||Object.keys(s.links??{}).length<256,full);
  (s.links??={})[k]=f;
  s.clock++;
}

export function linkedFile(s:Space,by:string,id:string){
  const f=s.links?.[fileKey(by,id)];
  requireValue(s.enabled&&s.media&&!s.paused&&s.peers[by]?.media&&f&&allowed(s,f)&&f.expires>Date.now(),invalid);
  verifyLink(f,by);
  return f;
}

export function receiveContent(s:Space,p:Progress,by:string,q:Extra){
  fields(q,["ack","after","rooms",...("file" in q?["file"]:[]),...("links" in q?["links"]:[])]);
  requireValue(seq(q.ack)&&q.ack<=s.clock&&seq(q.after)&&Array.isArray(q.rooms),invalid);
  p.seen=Math.max(p.seen??0,q.ack);
  if(q.after!==(p.got??0))return;
  let last=q.after;
  for(const row of q.rooms){
    verifyRoom(row,by);requireValue(row.n>last,invalid);
    (s.channels??={})[row.key]=row;
    last=row.n;
  }
  if("links" in q){
    requireValue(!("file" in q)&&Array.isArray(q.links)&&q.links.length<=16,invalid);
    for(const f of q.links){
      verifyLink(f,by);
      requireValue(f.n>last,invalid);
      last=f.n;
      if(f.expires<=Date.now()||!allowed(s,f))continue;
      const k=fileKey(by,f.id),links=s.links??={};
      requireValue(!!links[k]||Object.keys(links).length<256,full);
      links[k]=f;
    }
  }
  if("file" in q){
    fields(q.file,["meta","part","body"]);
    const {meta,part,body}=q.file!;
    verifyFile(meta,by);
    requireValue(seq(part)&&part<meta.parts&&meta.n+part>last,invalid);
    binaryString(body,Math.min(chunk,meta.size-part*chunk));
    last=meta.n+part;
    if(meta.expires>Date.now()&&allowed(s,meta)){
      const k=fileKey(by,meta.id),old=s.files?.[k];
      requireValue(!old?part===0:old.parts===part&&JSON.stringify({...old,parts:meta.parts})===JSON.stringify(meta),invalid);
      if(!old)reserve(s,meta);
      (s.files??={})[k]={...meta,parts:part+1};
      pending.set(s,{meta,part,data:Uint8Array.from(base64url.decode(body))});
    }
  }
  p.got=last;
}
export function contentView(s:Space,device?:string,active?:(by:string)=>boolean){
  const visible=(by:string)=>s.enabled&&s.media&&by!==device&&(!active||active(by));
  const channels=Object.values(s.channels??{}).flatMap(r=>visible(r.by)&&r.value?[{...r.value,by:r.by}]:[]);
  const files:FileView[]=Object.values(s.files??{}).filter(f=>visible(f.by)&&f.expires>Date.now()&&allowed(s,f));
  for(const f of Object.values(s.links??{})){
    if(!visible(f.by)||s.paused||!s.peers[f.by]?.media||!allowed(s,f)||f.expires<=Date.now())continue;
    const {id,by,contact,device,scope,kind,size,cid,sent,caption,expires,n}=f;
    files.push({id,by,contact,device,scope,kind,size,cid,sent,caption,expires,n,parts:0,linked:true,...(sent&&!f.holders.length?{waiting:true as const}:{})});
  }
  return {media:!!s.media,channels,files};
}
export function fileStorage(session:AccountSession,profile:Profile,store:SpaceStore|undefined,guard:()=>void,key:string,s:Space){
  const obsolete:Copy[]=[];
  function prune(){
    for(const [k,f] of Object.entries(s.links??{}))if(f.expires<=Date.now()||!allowed(s,f)||
      !session.personas[profile].devices.some(d=>d.id===f.by&&!d.revoked))delete s.links![k];
    for(const [k,f] of Object.entries(s.files??{}))if(f.expires<=Date.now()||!allowed(s,f)){
      delete s.files![k];obsolete.push(f);
    }
  }
  const name=async(f:Copy,i:number)=>"altnet.device-part.v1."+await digest([key,f.by,f.id,f.n,f.cid,i].join("|"));
  async function load(f:Copy,i:number){
    const slot=await name(f,i);
    guard();
    const raw=store?.getItem(slot);
    requireValue(raw,"Не найдена зашифрованная часть вложения.");
    const clear=await communityData(session,profile,"read",raw,"device-part");
    guard();
    requireValue(clear.startsWith(slot+"|"),invalid);
    const part=clear.slice(slot.length+1);
    binaryString(part,Math.min(chunk,f.size-i*chunk));
    return part;
  }
  prune();
  return {prune,async flush(){
    const job=pending.get(s);
    if(!job||!s.files?.[fileKey(job.meta.by,job.meta.id)])return;
    const {meta,part,data}=job;
    requireValue(store,invalid);
    for(let i=0;i<data.length;i+=chunk){
      const slot=await name(meta,part+i/chunk);
      const value=await communityData(session,profile,"write",slot+"|"+base64url.encode(data.subarray(i,i+chunk)),"device-part");
      guard();store.setItem(slot,value);
    }
    pending.delete(s);
  },async clean(){
    if(!store?.removeItem)return;
    for(const f of obsolete)for(let i=0;i<f.parts;i++){
      const slot=await name(f,i);guard();store.removeItem(slot);
    }
  },async extra(by:string,p:Progress,budget:number,target:string):Promise<Extra>{
    const q:Extra={ack:p.got??0,after:p.seen??0,rooms:[]};
    if(!p.media)return q;
    const next=Object.values(s.files??{}).filter(f=>f.by===by&&f.n+f.parts>q.after+1).sort((a,b)=>a.n-b.n)[0];
    const links=Object.values(s.links??{}).filter(f=>f.by===by&&by===session.deviceIds[profile]&&f.n>q.after&&(!next||f.n<next.n)).sort((a,b)=>a.n-b.n);
    const rows=Object.values(s.channels??{}).filter(r=>r.by===by&&r.n>q.after&&(!next||r.n<next.n)).sort((a,b)=>a.n-b.n);
    let left=budget-250;
    for(const r of rows){
      if(links.length&&r.n>links[0].n)break;
      left-=byteSize(r)+1;
      if(left<0)return q;
      q.rooms.push(r);
    }
    if(links.length){
      for(const f of links.slice(0,16)){
        if(rows[q.rooms.length]?.n<f.n||left<byteSize(f)+1030)break;
        const entry={...f,grant:await signRead(session,profile,target,f)};
        guard();
        left-=byteSize(entry)+1;
        (q.links??=[]).push(entry);
      }
      return q;
    }
    if(next){
      const part=Math.max(0,q.after+1-next.n);
      if(left>=byteSize(next)+100+Math.ceil(Math.min(chunk,next.size-part*chunk)*4/3))
        q.file={meta:next,part,body:await load(next,part)};
    }
    return q;
  },async download(by:string,id:string,index?:number){
    const f=s.files?.[fileKey(by,id)];
    requireValue(s.enabled&&s.media&&f&&allowed(s,f)&&f.parts===count(f.size)&&f.expires>Date.now(),invalid);
    const data=new Uint8Array(f.size);
    try{
      for(let i=0;i<f.parts;i++)data.set(base64url.decode(await load(f,i)),i*chunk);
      requireValue(await fileDigest(data)===f.cid,invalid);
      guard();
      if(f.kind==="mail"){
        const {letter,file}=await unpackLetter(data,guard,index);
        const row=s.records["mail:"+id]?.value;
        requireValue(file&&row&&"issuer" in row&&row.issuer===f.contact&&row.device===f.device&&row.sent===f.sent&&
          row.subject===letter.subject&&row.text===letter.text&&JSON.stringify(row.files)===JSON.stringify(letter.files),invalid);
        return file;
      }
      const api=workspaceRecords();
      requireValue(api?.linuxSites,"Проверка вложений доступна в клиенте Ubuntu.");
      const [safe]=await api.batch("document-cdr",[{op:f.size>10*1024*1024?"sanitize-transfer":"sanitize",key:f.kind,value:data.buffer}]);
      guard();
      requireValue(safe instanceof ArrayBuffer&&safe.byteLength&&safe.byteLength<=MAX_FILE,"Проверка не пройдена. Вложение не выдано.");
      if(isMedia(f.kind))checkMedia(f.kind,safe);
      return new File([safe],"altnet-"+id.slice(0,8)+"."+extension(f.kind),{type:kinds[f.kind],lastModified:0});
    }finally{if(data.byteLength)data.fill(0);}
  }};
}
