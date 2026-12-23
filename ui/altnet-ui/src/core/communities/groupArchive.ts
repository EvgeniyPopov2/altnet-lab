import {base64url} from "jose";
import {binaryString,bytes,digest,fields,fromBytes,MAX_BODY,open,requireValue as check,seal,sign,verify,type SecretKey} from "../identity/accountCrypto";
import type {Profile,ProfileView} from "../identity/accountService";
import {active,checkedStore,emptyRooms,samePeer,type Batch,type Board,type Hosted,type Peer,type Store,type Stream} from "./rooms";
import {project,type FileBox} from "./succession";

// Копии содержат один и тот же шифротекст. Только свидетели получают
// запечатанный для преемника ключ. В публичное доказательство он не входит.
const BOX="altnet-group-archive-v1+jwe",SIGN="altnet-group-archive-v1+jws";
const MAX=4*MAX_BODY/3+512,PART=12000;
export type Stamp={at:number;hash:string;size:number};
export type Archive=Stamp&{live:number;data:string;unlock:string;offsets:number[]};
export type Slice={offset:number;data:string;unlock?:string};
export type Stored={hash:string;end:number};
export type Copy=Stamp&{root:Peer;tag:string;data:string;unlock?:string};
const hex=(s:string)=>typeof s==="string"&&/^[a-f0-9]{64}$/.test(s);
const int=(n:number)=>Number.isSafeInteger(n)&&n>=0;
const text=(s:string,max:number)=>typeof s==="string"&&s.length>0&&s.length<=max&&/^[A-Za-z0-9._-]+$/.test(s);
const pair=(p:Peer)=>({id:p.id,device:p.device});
const ref=(p:Stamp)=>({at:p.at,hash:p.hash,size:p.size});
const stamp=(x:Stamp)=>check(int(x.at)&&x.at>0&&hex(x.hash)&&int(x.size)&&x.size>0&&x.size<=MAX);
export function checkUnlock(u:string){check(text(u,3400));}
export function checkStored(a:Stored){
  fields(a,["hash","end"]);check(hex(a.hash)&&int(a.end)&&a.end>0&&a.end<=MAX);
}
export function checkArchive(h:Hosted){
  if(!("archive" in h))return;
  const a=h.archive!;
  fields(a,["at","hash","size","live","data","unlock","offsets"]);stamp(a);checkUnlock(a.unlock);
  check(h.group&&h.council&&!h.outgoing&&int(a.live)&&a.live>=a.at&&a.live<=h.seq&&
    text(a.data,MAX)&&a.data.length===a.size&&Array.isArray(a.offsets)&&a.offsets.length===h.council.members.length&&
    a.offsets.every(n=>int(n)&&n<=a.size));
}
export function checkCopies(rows?:Copy[]){
  if(rows===undefined)return;
  check(Array.isArray(rows)&&rows.length<=256);
  const known=new Set<string>();
  for(const x of rows){
    fields(x,["root","tag","at","hash","size","data",...("unlock" in x?["unlock"]:[])]);
    fields(x.root,["id","device"]);stamp(x);
    check(hex(x.root.id)&&hex(x.root.device)&&typeof x.tag==="string"&&/^c[a-f0-9]{15}$/.test(x.tag)&&text(x.data,x.size));
    if("unlock" in x)checkUnlock(x.unlock!);
    const id=x.tag+x.root.id+x.root.device;check(!known.has(id));known.add(id);
  }
}
export function checkSlice(b:Board){
  if("stamp" in b){
    const t=b.stamp!;
    fields(t,["at","hash","size"]);stamp(t);
    check(b.council&&b.role!=="removed"&&t.at>=b.council.charter.start&&t.at<=b.seq);
  }
  if("part" in b){
    const p=b.part!,seat=b.council?.seat;
    fields(p,["offset","data",...("unlock" in p?["unlock"]:[])]);
    check(b.stamp&&seat&&int(p.offset)&&text(p.data,PART)&&p.offset+p.data.length<=b.stamp.size);
    check(("unlock" in p)===(seat.index!==0&&p.offset===0));
    if("unlock" in p)checkUnlock(p.unlock!);
  }
}
export function archiveFields(h:Hosted,peer:Peer,budget:number):Pick<Board,"stamp"|"part">{
  const a=h.archive,d=h.council;
  if(!a||!d||a.live!==h.seq||!h.members.some(m=>samePeer(m,peer)&&m.role!=="removed"))return {};
  const fields:Pick<Board,"stamp"|"part">={stamp:ref(a)};
  const index=d.members.findIndex(p=>samePeer(p,peer));
  if(index<0||a.offsets[index]===a.size)return fields;
  const offset=a.offsets[index],unlock=index&&offset===0?a.unlock:undefined;
  const space=Math.min(PART,budget-300-(unlock?.length??0));
  if(space>0)fields.part={offset,data:a.data.slice(offset,offset+space),...(unlock?{unlock}:{})};
  return fields;
}
export function replica(s:Store,root:Peer,b:Board){
  return s.copies?.find(x=>x.tag===b.tag&&samePeer(x.root,root)&&x.hash===b.stamp?.hash);
}
export function dropCopy(s:Store,tag:string,root:Peer){
  return s.copies?.filter(x=>x.tag!==tag||!samePeer(root,x.root))??[];
}
// До записи подтверждаем последнюю часть контрольной суммой всего архива.
// Дубли допустимы только при побайтовом совпадении.
export async function collectCopy(s:Store,root:Peer,b:Board){
  const old=replica(s,root,b),p=b.part,t=b.stamp;
  if(!p&&!s.copies?.some(x=>x.tag===b.tag&&samePeer(root,x.root)))return s;
  if(!t||!b.council?.seat||s.enroll?.some(e=>e.tag===b.tag&&samePeer(root,e)&&!e.joined&&e.epoch===b.epoch))return {...s,copies:dropCopy(s,b.tag,root)};
  if(!p)return s;
  const prior=old?.data??"";
  check(p.offset<=prior.length&&(!old||old.size===t.size&&old.at===t.at),"Пропущена часть резерва. Обновите копию у владельца.");
  const end=p.offset+p.data.length;
  if(p.offset<prior.length){
    check(prior.slice(p.offset,end)===p.data&&(!p.unlock||p.unlock===old?.unlock));return s;
  }
  const data=prior+p.data,unlock=p.unlock??old?.unlock;
  if(end===t.size)check(await digest(data)===t.hash,"Не совпадает контрольная сумма копии.");
  return {...s,copies:[...dropCopy(s,b.tag,root),{...ref(t),tag:b.tag,root:pair(root),data,...(unlock?{unlock}:{})}]};
}
export function ackFor(s:Store,b:Board,stream:Stream){
  const p=b.part,x=replica(s,stream,b);
  if(!p||!x||x.data.length!==p.offset+p.data.length)return;
  if(stream.receipted?.hash===x.hash&&stream.receipted.end===x.data.length)return;
  return {hash:x.hash,end:x.data.length};
}
export function confirmCopy(h:Hosted,src:Peer,p:Batch,seq:number){
  const a=h.archive,r=p.stored,i=h.council?.members.findIndex(m=>samePeer(m,src))??-1;
  if(!a||a.live!==h.seq||!r||r.hash!==a.hash||i<0||r.end<=a.offsets[i]||r.end>a.size||r.end-a.offsets[i]>PART)return;
  return {...h,seq,archive:{...a,live:seq,offsets:a.offsets.map((n,j)=>j===i?r.end:n)}};
}
async function packed(raw:string){
  const input=bytes(raw);
  check(input.length<=MAX_BODY,"Объём истории превышает размер хранилища группы.");
  if(typeof CompressionStream==="undefined")return "j"+raw;
  const gzip=await new Response(new Blob([input]).stream().pipeThrough(new CompressionStream("gzip"))).arrayBuffer();
  const encoded=base64url.encode(new Uint8Array(gzip));
  return encoded.length<input.length?"z"+encoded:"j"+raw;
}
async function unpack(data:string){
  if(data.startsWith("j"))return data.slice(1);
  check(data.startsWith("z")&&typeof DecompressionStream!=="undefined");
  const reader=new Blob([Uint8Array.from(base64url.decode(data.slice(1)))]).stream().pipeThrough(new DecompressionStream("gzip")).getReader();
  const chunks:Uint8Array[]=[];
  let size=0;
  try{
    for(;;){
      const {done,value}=await reader.read();
      if(done)break;
      size+=value.length;check(size<=MAX_BODY);chunks.push(value);
    }
    const raw=new Uint8Array(size);
    let at=0;for(const c of chunks){raw.set(c,at);at+=c.length;}
    return fromBytes(raw);
  }finally{await reader.cancel();}
}

type Manifest={profile:Profile;tag:string;at:number;root:Peer;to:Peer;salt:string;hash:string;key:string};
export async function makeArchive(h:Hosted,seq:number,profile:Profile,o:ProfileView,key:SecretKey,box:FileBox):Promise<Archive>{
  const root={id:o.id,device:o.deviceId},d=h.council!,to=pair(d.members[0]);
  const room=project({...h,members:h.members.filter(m=>o.contacts.some(p=>active(p,m)))},{mode:"council",from:root,to,seq});
  checkedStore({...emptyRooms(),hosted:[room]});
  const raw=crypto.getRandomValues(new Uint8Array(32));
  try{
    const data=await seal(BOX,await packed(JSON.stringify(room)),raw),hash=await digest(data);
    const manifest:Manifest={profile,tag:h.tag,at:seq,root,to,salt:d.charter.salt,hash,key:base64url.encode(raw)};
    const unlock=await box(to,true,await sign(SIGN,manifest,key));
    return {data,hash,size:data.length,at:seq,live:seq,unlock,offsets:d.members.map(()=>0)};
  }finally{raw.fill(0);}
}
export function archiveFile(s:Store,root:Peer,b:Board){
  const copy=replica(s,root,b);
  check(copy&&copy.data.length===b.stamp?.size,"Дождитесь всех частей копии.");
  return "ALT-GROUP-HISTORY1."+copy.data;
}
export async function restoreArchive(s:Store,profile:Profile,o:ProfileView,root:Peer,b:Board,now:number,
  box:FileBox,unlock?:string,file?:string):Promise<Hosted>{
  const t=b.stamp!,d=b.council!,prefix="ALT-GROUP-HISTORY1.";
  const data=file===undefined?replica(s,root,b)?.data:file.startsWith(prefix)?file.slice(prefix.length):undefined;
  check(unlock&&data&&data.length===t.size&&await digest(data)===t.hash,
    "Нужна полная копия этой версии. Попросите файл резерва у второго администратора.");
  const signer=o.contacts.find(p=>active(p,root))?.devices.find(k=>!k.revoked);
  check(signer?.id===root.device);
  const a=await verify(SIGN,await box(root,false,unlock),signer.key) as Manifest;
  fields(a,["profile","tag","at","root","to","salt","hash","key"]);
  fields(a.root,["id","device"]);fields(a.to,["id","device"]);binaryString(a.key,32);
  check(a.profile===profile&&a.tag===b.tag&&a.at===t.at&&a.hash===t.hash&&a.salt===d.charter.salt&&
    samePeer(root,a.root)&&a.to.id===o.id&&a.to.device===o.deviceId);
  const raw=base64url.decode(a.key);
  let h:Hosted;
  try{h=JSON.parse(await unpack(await open(BOX,data,raw)));}finally{raw.fill(0);}
  checkedStore({...emptyRooms(),hosted:[h]});
  check(h.tag===b.tag&&h.group&&h.seq===t.at&&!h.authority&&!h.outgoing&&!h.council&&!h.archive&&!h.release&&
    !h.reports&&!h.log&&!h.passes&&!h.cinema&&!h.members.some(m=>m.id===o.id||m.id===root.id||m.role==="removed"||
      m.mesh||m.office||m.chat!==0||m.seen||m.activity||m.declined||m.lastPulse)&&
    !h.book?.some(r=>r.votes.length)&&!h.forum?.polls.some(p=>!p.closed||p.mine.length));
  // Чужие карточки не импортируем. Для продолжения нужен тот же доверенный адресат.
  const members=h.members.filter(m=>o.contacts.some(c=>active(c,m)));
  return {...h,seq:now,members};
}
