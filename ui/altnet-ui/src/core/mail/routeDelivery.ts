import {bytes,digest,fromBytes,requireValue} from "../identity/accountCrypto";
import {MAIL_PACKET_LIMIT,PART} from "../identity/attachmentCrypto";
import {samePeer,type MailPeer as Peer} from "../identity/mailIntroduction";
import {accountService,type Profile} from "../identity/accountService";
import {trusted} from "../identity/custodians";
import {fileTransfer,helperDevices,type Offer} from "../identity/fileTransfer";
import {validId} from "./letter";
import type {ReadSlots} from "../identity/rangeReader";
import type {MailBook,Row} from "./mailbox";

type Address={id:string;src:string;dst:string;until:number;hop:number};
type Copy={peer:Peer;outer:string;at:number};
export type MailRoute=Address&{
  // Только конечный отправитель знает to. Посредники хранят соседей, без списка пути.
  to?:Peer;back?:Peer;size:number;attempts:Copy[];confirmed?:boolean;returned?:Copy;
};
type Parcel={id:string;header:string;bytes:ArrayBuffer};
type Context={profile:Profile;self:Peer;signal:AbortSignal;check:()=>void;slots?:ReadSlots;
  snapshot:()=>MailBook;update:(edit:(b:MailBook)=>MailBook)=>Promise<void>;append:(row:Row)=>Promise<void>};
const MAX_JOBS=48,MAX_ATTEMPTS=3,MAX_LINKS=5;
const DAY=86400000;
const slim=({id,device}:Peer):Peer=>({id,device});
const valid=(p:Peer)=>validId(p?.id)&&validId(p?.device);
export function checkMailRoutes(rows:MailRoute[]){
  requireValue(Array.isArray(rows)&&rows.length<=MAX_JOBS);
  for(const r of rows){
    requireValue(r&&validId(r.id)&&validId(r.src)&&validId(r.dst)&&Number.isSafeInteger(r.until)&&
      Number.isInteger(r.hop)&&r.hop>=1&&r.hop<=MAX_LINKS&&Number.isSafeInteger(r.size)&&r.size>0&&r.size<=MAIL_PACKET_LIMIT&&
      (r.back?valid(r.back)&&!r.to:r.to&&valid(r.to))&&Array.isArray(r.attempts)&&r.attempts.length<=MAX_ATTEMPTS);
    for(const c of r.returned?[...r.attempts,r.returned]:r.attempts)
      requireValue(valid(c.peer)&&validId(c.outer)&&Number.isSafeInteger(c.at));
  }
}
export const routeUsage=(rows:MailRoute[])=>rows.filter(r=>r.back&&r.until>Date.now())
  .reduce((n,r)=>n+(r.size+16*Math.ceil(r.size/PART)+4096)*r.attempts.length+12288,0);
export const routeTag=(profile:Profile,id:string,p:Peer)=>digest(["altnet-mail-route-v1",profile,id,p.id,p.device].join("|"));
function label(kind:"d"|"a",r:Address){
  return ["r1",kind,r.id,r.src,r.dst,r.until,r.hop].join(":");
}
function describe(o:Offer){
  const [v,kind,id,src,dst,time,h]=o.delivery?.caption.split(":")??[];
  const until=Number(time),hop=Number(h);
  requireValue(o.delivery?.scope==="mail-route"&&v==="r1"&&(kind==="d"||kind==="a")&&validId(id)&&validId(src)&&
    validId(dst)&&Number.isSafeInteger(until)&&until<=Date.now()+DAY+60000&&Number.isInteger(hop)&&hop>=1&&hop<=MAX_LINKS&&
    o.size<=(kind==="a"?8192:MAIL_PACKET_LIMIT));
  return {kind,id,src,dst,until,hop};
}
// Не сериализуем двоичные вложения в JSON и не меняем внутреннюю подпись при смене пути.
export function wrapParcel(item:Parcel){
  const head=bytes(item.id+item.header);
  const out=new Uint8Array(4+head.length+item.bytes.byteLength);
  requireValue(validId(item.id)&&item.header.length<=4096&&out.length<=MAIL_PACKET_LIMIT);
  new DataView(out.buffer).setUint32(0,head.length);
  out.set(head,4);out.set(new Uint8Array(item.bytes),head.length+4);
  return out;
}
export function unwrapParcel(data:Uint8Array<ArrayBuffer>):Parcel{
  requireValue(data.length>=133&&data.length<=MAIL_PACKET_LIMIT);
  const end=4+new DataView(data.buffer,data.byteOffset).getUint32(0);
  requireValue(end>=132&&end<=4164&&end+16<data.length);
  const id=fromBytes(data.subarray(4,68)),header=fromBytes(data.subarray(68,end));
  requireValue(validId(id)&&/^[A-Za-z0-9._-]{64,4096}$/.test(header));
  return {id,header,bytes:data.slice(end).buffer};
}

export function mailDelivery({profile,self,signal,check,slots,snapshot,update,append}:Context){
  const current=()=>snapshot().routes.filter(r=>r.until>Date.now());
  const blocked=(id:string)=>snapshot().settings.blocked.includes(id)||
    accountService.getSnapshot().reputation?.[profile].some(m=>m.kind==="person"&&m.id===id&&m.mark==="blocked");
  const eligible=(p:Peer)=>p.id!==self.id&&!blocked(p.id)&&trusted(profile,p);
  const validLink=(p:Peer)=>{
    check();signal.throwIfAborted();
    requireValue(slots?.()!==0&&eligible(p),"Передача через этого участника приостановлена.");
  };
  const enabled=(p:Peer)=>{
    const s=snapshot().settings;
    return (s.chainMail||s.forwardMail)&&eligible(p);
  };
  const channel=(p:Peer)=>fileTransfer(profile,p.id,p.device,signal,"mail-route",undefined,false,slots);
  const mail=(p:Peer)=>fileTransfer(profile,p.id,p.device,signal,"mail",undefined,false,slots);
  const contacts=()=>helperDevices(profile,[]).filter(p=>!blocked(p.id)).map(slim);
  const usable=(p:Peer)=>!blocked(p.id)&&contacts().some(c=>samePeer(c,p));
  const links=()=>contacts().filter(eligible);
  const done=new Set<string>();
  let queue=Promise.resolve();
  function serial<T>(work:()=>Promise<T>){
    const job=queue.then(()=>{check();return work();});
    queue=job.then(()=>{},()=>{});
    return job;
  }
  async function remember(r:MailRoute,prev?:MailRoute){
    await update(book=>{
      const list=current();
      requireValue(r.until>Date.now()&&(!prev||list.includes(prev)));
      requireValue(r.to?book.settings.chainMail:book.settings.forwardMail);
      return {...book,routes:[r,...list.filter(v=>v!==prev)]};
    });
  }
  function guard(r:MailRoute){
    check();signal.throwIfAborted();
    requireValue(slots?.()!==0&&r.until>Date.now());
    if(r.to){
      requireValue(snapshot().settings.chainMail&&usable(r.to)&&!snapshot().deleted[r.id]);
    }else{
      requireValue(r.back&&snapshot().settings.forwardMail);validLink(r.back);
    }
  }
  async function match(tag:string,id:string,pool:Peer[]){
    for(const p of pool)if(await routeTag(profile,id,p)===tag)return p;
  }
  async function endpointsAllowed(r:Address){
    // Не обходим локальную блокировку, даже если запрещённый адресат известен через другого соседа.
    const all=accountService.getSnapshot().profiles?.[profile].contacts??[];
    for(const c of all){
      const deny=blocked(c.id);
      for(const d of c.devices)if(deny||d.revoked){
        const tag=await routeTag(profile,r.id,{id:c.id,device:d.id});
        if(tag===r.dst||tag===r.src)return false;
      }
    }
    return true;
  }
  async function choose(r:MailRoute){
    const candidates=links().filter(p=>p.id!==r.back?.id&&p.id!==r.to?.id&&!r.attempts.some(a=>a.peer.id===p.id));
    if(r.back){
      if(!await endpointsAllowed(r))return;
      const origin=await match(r.src,r.id,candidates);
      if(origin)candidates.splice(candidates.indexOf(origin),1);
      const target=await match(r.dst,r.id,candidates);
      if(target)return target;
    }
    if(r.hop>=MAX_LINKS)return;
    // Успешное знакомство даёт предпочтение соседу только в этом профиле и только до истечения запроса.
    for(const row of snapshot().searches){
      if(!row.linked||row.question.until<=Date.now())continue;
      let hint:Peer|undefined;
      if(r.to&&!row.back&&samePeer(row.linked,r.to))hint=row.question.via;
      if(row.back&&r.back){
        if(samePeer(row.back,r.back)&&await routeTag(profile,r.id,row.question.requester)===r.src)hint=row.linked;
        if(samePeer(row.linked,r.back)&&await routeTag(profile,r.id,row.question.requester)===r.dst)hint=row.back;
      }
      if(hint&&candidates.some(p=>samePeer(p,hint!)))return slim(hint);
    }
    const distinct=[...new Map(candidates.map(p=>[p.id,p])).values()];
    return distinct.length?distinct[crypto.getRandomValues(new Uint32Array(1))[0]%distinct.length]:undefined;
  }
  function budget(size:number){
    const config=snapshot().settings;
    requireValue(config.forwardMail&&routeUsage(current())+size+16*Math.ceil(size/PART)+4096+12288<=config.mailQuota*1048576,
      "Исчерпан лимит пересылки почты.");
  }
  async function original(r:MailRoute){
    requireValue(r.to);
    const api=mail(r.to);
    const offer=(await api.list("outbox")).find(o=>o.id===r.id);
    requireValue(offer);
    return {api,offer};
  }
  async function reread(r:MailRoute){
    if(r.to){
      const {api,offer}=await original(r);
      return wrapParcel(await api.sealedLetter(offer));
    }
    for(const copy of r.attempts){
      if(!eligible(copy.peer))continue;
      const api=channel(copy.peer);
      const offer=(await api.list("outbox")).find(o=>o.id===copy.outer);
      if(offer)return api.routeBytes(offer,()=>guard(r));
    }
    throw Error("Нет сохранённого конверта.");
  }
  async function post(p:Peer,kind:"d"|"a",addr:Address,data:Uint8Array<ArrayBuffer>,verify:()=>void){
    const api=channel(p),caption=label(kind,addr);
    const confirm=()=>{validLink(p);verify();requireValue(addr.until>Date.now());};
    confirm();
    const rows=await api.list("outbox");
    let count=0;
    confirm();
    for(const old of rows){
      const meta=describe(old);
      if(meta.until<=Date.now()){await api.forget(old.id);continue;}
      if(old.delivery?.caption===caption)return {peer:p,outer:old.id,at:Date.now()};
      if(meta.kind===kind)count++;
    }
    requireValue(count<4,"Очередь пересылки почты заполнена.");
    const outer=await api.postRoute(data,caption,confirm);
    return {peer:p,outer,at:Date.now()};
  }
  async function attempt(r:MailRoute,input?:Uint8Array<ArrayBuffer>){
    guard(r);
    if(r.confirmed||r.returned||r.attempts.length>=MAX_ATTEMPTS)return false;
    const dest=await choose(r);
    if(!dest)return false;
    const verify=()=>{
      guard(r);
      if(r.back)budget(r.size);
      if(!input)requireValue(current().includes(r));
    };
    verify();
    const data=input??await reread(r);
    try{
      requireValue(r.size===data.length);
      const copy=await post(dest,"d",r,data,verify);
      await remember({...r,attempts:[...r.attempts,copy]},input?undefined:r);
      return true;
    }finally{if(!input)data.fill(0);}
  }
  async function start(row:Row){
    const to={id:row.issuer,device:row.device};
    const id=row.id,until=Math.min(row.expires,Date.now()+DAY);
    const api=mail(to);
    const offer=(await api.list("outbox")).find(o=>o.id===id);
    requireValue(offer);
    const size=68+offer.header.length+offer.size+16*Math.ceil(offer.size/PART);
    const r:MailRoute={id,src:await routeTag(profile,id,self),dst:await routeTag(profile,id,to),until,
      hop:1,to,size,attempts:[]};
    guard(r);
    await remember(r);
    return attempt(r);
  }
  async function accept(from:Peer,o:Offer,r:Address,sender:Peer){
    const verify=()=>{
      validLink(from);
      requireValue(snapshot().settings.chainMail&&usable(sender)&&r.until>Date.now()&&!snapshot().deleted[r.id]);
    };
    verify();
    const data=await channel(from).routeBytes(o,verify);
    try{
      const inner=unwrapParcel(data);
      requireValue(inner.id===r.id);
      const api=mail(sender);
      const {meta,letter}=await api.receiveSealed(inner.id,inner.header,inner.bytes,verify);
      verify();
      const old=snapshot().rows.find(row=>row.id===r.id);
      if(old)requireValue(!old.sent&&old.issuer===sender.id&&old.device===sender.device);
      else await append({...letter,id:r.id,issuer:sender.id,device:sender.device,expires:meta.expires,sent:false,read:false});
      verify();
      const ack=await api.makeReceipt(r.id,inner.header);
      await post(from,"a",r,wrapParcel(ack),verify);
      return old?0:1;
    }finally{data.fill(0);}
  }
  async function receipt(from:Peer,o:Offer,r:Address){
    const matches=current().filter(j=>j.id===r.id&&j.src===r.src&&j.dst===r.dst&&j.hop===r.hop&&
      j.until===r.until&&!j.confirmed&&!j.returned&&j.attempts.some(a=>samePeer(a.peer,from)));
    if(!matches.length)return;
    const data=await channel(from).routeBytes(o,()=>validLink(from));
    try{
      const proof=unwrapParcel(data);
      for(const row of matches){
        const verify=()=>{guard(row);validLink(from);requireValue(current().includes(row));};
        verify();
        if(row.to){
          const {api,offer}=await original(row);
          await api.verifyReceipt(offer,proof.id,proof.header,proof.bytes);
          verify();
          await update(b=>{
            verify();
            return {...b,routes:b.routes.map(j=>j===row?{...j,confirmed:true}:j),
              rows:b.rows.map(j=>j.sent&&j.id===row.id?{...j,delivered:true}:j)};
          });
        }else if(row.back){
          const returned=await post(row.back,"a",{...row,hop:row.hop-1},data,verify);
          await remember({...row,returned},row);
        }
      }
    }finally{data.fill(0);}
  }
  async function process(from:Peer,o:Offer){
    validLink(from);
    const r=describe(o);
    if(r.until<=Date.now())return 0;
    if(r.kind==="a"){await receipt(from,o,r);return 0;}
    if(await routeTag(profile,r.id,self)===r.dst){
      if(!snapshot().settings.chainMail)return 0;
      const sender=await match(r.src,r.id,contacts());
      if(!sender||samePeer(sender,from))return 0;
      return accept(from,o,r,sender);
    }
    if(!snapshot().settings.forwardMail||r.hop>=MAX_LINKS||current().length>=MAX_JOBS||
      await routeTag(profile,r.id,self)===r.src)return 0;
    const existing=current().filter(j=>j.id===r.id);
    if(existing.some(j=>!j.back||samePeer(j.back,from)||j.attempts.some(a=>samePeer(a.peer,from)))||
      existing.length>=MAX_ATTEMPTS)return 0;
    const row:MailRoute={id:r.id,src:r.src,dst:r.dst,until:r.until,back:slim(from),hop:r.hop+1,size:o.size,attempts:[]};
    guard(row);
    budget(o.size);
    if(!await choose(row))return 0;
    const data=await channel(from).routeBytes(o,()=>{guard(row);budget(o.size);});
    try{
      requireValue(unwrapParcel(data).id===r.id);
      await attempt(row,data);
    }finally{data.fill(0);}
    return 0;
  }
  async function poll(p:Peer,available:boolean,offers:Offer[]){
    let added=0,failed=0;
    if(!enabled(p))return {added,failed};
    // Удаляем просроченные обёртки даже при отсутствии новых писем этому соседу.
    if(snapshot().routes.some(r=>r.until<=Date.now())){
      const expired=snapshot().routes.filter(r=>r.until<=Date.now());
      await discard(expired);
      await update(b=>({...b,routes:b.routes.filter(r=>r.until>Date.now())}));
    }
    const pending=offers.filter(o=>o.delivery?.scope==="mail-route"&&!done.has(o.id))
      .sort((a,b)=>Number(b.delivery?.caption.startsWith("r1:a:"))-Number(a.delivery?.caption.startsWith("r1:a:")));
    for(const o of pending.slice(0,4)){
      try{added+=await process(p,o);done.add(o.id);}catch{check();failed++;}
    }
    if(done.size>512)done.clear();
    // Отсутствие квитанции означает только неопределённость. Пересылаем тот же конверт.
    for(const r of current()){
      if(r.confirmed||r.returned||r.attempts.length>=MAX_ATTEMPTS)continue;
      const last=r.attempts.at(-1);
      const overdue=last&&Date.now()-last.at>=Math.max(180000,snapshot().settings.interval*3000);
      if(last&&!overdue&&(available||!samePeer(p,last.peer)))continue;
      try{if(await attempt(r))break;}catch{check();failed++;}
    }
    return {added,failed};
  }
  async function discard(rows:MailRoute[]){
    done.clear();
    for(const r of rows){
      for(const copy of r.returned?[...r.attempts,r.returned]:r.attempts){
        try{await channel(copy.peer).forget(copy.outer);}catch{check();}
      }
    }
  }
  return {enabled,start:(row:Row)=>serial(()=>start(row)),
    poll:(p:Peer,available:boolean,offers:Offer[])=>serial(()=>poll(p,available,offers)),
    discard:(rows:MailRoute[])=>serial(()=>discard(rows))};
}
