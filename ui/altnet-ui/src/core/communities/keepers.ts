import {fields,requireValue} from "../identity/accountCrypto";
import {patrolAllowed} from "./server";
import {flood,publication} from "./governance";
import {permitted} from "./management";
import {writable} from "./forum";
import {currentEntry,offlineUntil,shareable,boardFrom,checkedStore,checkEntries,parsePacket,samePeer,streamFor,
  type Batch,type Parcel,type Board,type Entry,type Keeper,type Mirror,type Peer,type Store} from "./rooms";

// Резерв хранится у собеседника до подтверждения владельцем. Кроме доступного
// ему текста он получает непрозрачную копию для исходного устройства.
type Box=(value:string)=>Promise<string>;
const pair=(p:Peer)=>({id:p.id,device:p.device});
const numberAfter=(state:Store)=>Math.max(Date.now(),state.sent+1);
export function keeperFor(state:Store,tag:string,root:Peer,peer:Peer){
  return state.keepers?.find(k=>k.tag===tag&&samePeer(k.root,root)&&samePeer(k,peer));
}
function update(state:Store,k:Keeper){
  const old=keeperFor(state,k.tag,k.root,k);
  return checkedStore({...state,keepers:[...(state.keepers??[]).filter(x=>x!==old),k]});
}
export function changeKeeper(state:Store,k:Keeper,restore:boolean){
  requireValue(keeperFor(state,k.tag,k.root,k)===k);
  if(!restore)return checkedStore({...state,keepers:state.keepers!.filter(x=>x!==k)});
  const ask=numberAfter(state);
  return update({...state,sent:ask},{...k,ask,after:0,restored:0});
}

// Эту же проверку выполняет родительский процесс перед фоновой отправкой Tor.
export function allowedCopy(board:Board,peer:Peer,e:Entry,send:boolean,now=Date.now()){
  const link=board.links?.find(x=>samePeer(x,peer));
  if(!link||!link.channels.includes(e.channel)||!shareable(e))return false;
  if(e.srv)return e.srv.type==="patrol"&&e.policy===board.portal?.rev&&
    patrolAllowed(board,send?board.epoch:link.epoch,e.channel,e.srv,e.id,now);
  if(!board.group)return !e.move&&!e.control&&(!board.portal||e.policy===board.portal.rev&&
    (!board.portal.duty||board.portal.duty.expires>now));
  const r=send?board.access:link.access;
  if(!r||!board.expires||now>=board.expires)return false;
  const c=e.control;
  if(c){
    const revision=send?(board.desk?.allow.includes("restrict")?board.desk.revision:undefined):link.limiter;
    return c.kind==="restrict"&&c.revision===revision&&e.policy===r.revision&&r.until<=now&&
      e.id>=c.revision&&e.id<=now+30000&&e.id<=board.expires&&e.id+c.minutes*60000>now&&
      board.posts.some(p=>p.id===c.id&&p.channel===e.channel&&p.subject&&(send?p.restrictable:true));
  }
  if(!permitted(r,e,false,now))return false;
  const m=e.move;
  if(!m)return writable(board.forum,e.channel,e.topic??0);
  if(m.kind==="poll"||m.kind==="tasks")return writable(board.forum,e.channel,m.topic);
  if(m.kind==="tick"){
    const list=board.forum?.lists.find(l=>l.id===m.id&&l.channel===e.channel);
    return !!list&&list.items[m.index]?.rev===m.rev&&writable(board.forum,e.channel,list.topic);
  }
  if(m.kind==="erase")return board.posts.some(x=>x.channel===e.channel&&x.id===m.id);
  if(m.kind==="topic"&&!m.id)return true;
  return "id" in m&&!!board.forum?.topics.some(t=>t.id===m.id&&t.channel===e.channel);
}
export function permitsMirror(board:Board|undefined,peer:Peer,p:Mirror,send:boolean){
  const link=board?.links?.find(x=>samePeer(x,peer));
  return !!(board&&link&&board.tag===p.tag&&board.chat!==undefined&&
    board.epoch===(send?p.epoch:p.target)&&link.epoch===(send?p.target:p.epoch)&&
    (p.end||(!board.group||board.expires!>Date.now()&&board.access&&link.access)&&
      (!board.portal?.duty||board.portal.duty.expires>Date.now())&&
      (!p.parcel||board.group||board.portal?.duty)&&p.entries.every(e=>allowedCopy(board,peer,e,send))));
}
export function hello(state:Store,tag:string,root:Peer,peer:Peer,end=false):Mirror{
  const b=boardFrom(state,tag,root),link=b?.links?.find(x=>samePeer(x,peer));
  requireValue(b&&link&&streamFor(state,tag,root,false)?.epoch===b.epoch&&!!keeperFor(state,tag,root,peer)===end,
    "Нужны приглашение владельца и подключённый чат.");
  return {kind:"mirror",...(end?{end:true as const}:{}),root:pair(root),tag,epoch:b.epoch,target:link.epoch,seq:numberAfter(state),
    entries:[],boxes:[],ack:0,ask:0,after:0,answer:0,copies:[],more:false};
}
export function sentMirror(state:Store,peer:Peer,p:Mirror){
  requireValue(permitsMirror(boardFrom(state,p.tag,p.root),peer,p,true));
  const k=keeperFor(state,p.tag,p.root,peer);
  const next={...state,sent:Math.max(state.sent,p.seq)};
  if(p.end)return k?changeKeeper(next,k,false):next;
  if(!k){
    requireValue(!p.entries.length&&!p.copies.length&&!p.parcel);
    return update(next,{...pair(peer),root:p.root,tag:p.tag,epoch:p.epoch,target:p.target,cursor:p.seq,
      seen:0,notified:false,ack:0,offered:0,reported:0,saved:[],boxes:[],ask:0,after:0,restored:0,
      wants:0,offset:0,answered:0});
  }
  return update(next,{...k,cursor:p.seq,notified:true,reported:p.ack,answered:p.answer,reportedParcel:p.receivedParcel??0,...(p.parcel?{offeredParcel:p.parcel.upto}:{}),
    offered:p.entries.at(-1)?.id??k.offered});
}

function waiting(state:Store,k:Keeper){
  const b=boardFrom(state,k.tag,k.root);
  if(b&&offlineUntil(state,b,k.root,b.epoch)>Date.now())return [];
  return streamFor(state,k.tag,k.root,false)?.pending.filter(e=>b&&e.id>k.ack&&allowedCopy(b,k,e,true))??[];
}
const received=(k:Keeper)=>Math.max(k.reported,k.filter?.seen??0,k.saved.at(-1)?.id??0);
export function mirrorReady(state:Store,k:Keeper){
  const board=boardFrom(state,k.tag,k.root);
  if(!k.seen||board?.group&&(!board.expires||board.expires<=Date.now()))return false;
  if(board?.portal?.duty&&board.portal.duty.expires<=Date.now())return false;
  if((board?.group||board?.portal?.duty)&&((k.parcels?.at(-1)?.upto??0)>(k.reportedParcel??0)||
    !k.ask&&k.wants<=k.answered&&relayEntries(state,k).length))return true;
  const entries=waiting(state,k);
  return !k.notified||received(k)>k.reported||k.ask>k.cursor||k.wants>k.answered||
    !!entries.length&&entries[0].id>k.offered;
}
const context=(k:Keeper)=>[k.root.id,k.root.device,k.tag,k.epoch,k.id,k.device,k.target].join("|");
function relayEntries(state:Store,k:Keeper){
  const b=boardFrom(state,k.tag,k.root);
  const duty=b?.portal?.duty;
  if(!b||(duty?duty.expires<=Date.now()||b.portal!.until>Date.now():
     !b.access||b.access.until>Date.now()||!b.expires||b.expires<=Date.now()))return [];
  const after=Math.max(b.chat??0,k.ackedParcel??0);
  // Сегмент отправляется только после сохранения предыдущего на второй стороне.
  if((k.offeredParcel??0)>after)return [];
  const head=streamFor(state,k.tag,k.root,false)?.pending.filter(e=>e.id>after&&currentEntry(e)).slice(0,8)??[];
  // Никогда не обходим начало очереди. Даже голос или скрытый канал
  // передаётся только внутри второго конверта для владельца.
  let size=0;
  const list=[];
  for(const entry of head){
    // Даже во внутреннем конверте не передаём хранителю частные команды сервера.
    if(duty&&!allowedCopy(b,k,entry,true))break;
    size+=new TextEncoder().encode(JSON.stringify(entry)).length+1;
    if(size>3200)break;
    list.push(entry);
  }
  return (list.at(-1)?.id??0)>(k.offeredParcel??0)?list:[];
}
export async function makeMirror(state:Store,k:Keeper,seal:Box,wrap?:(b:Batch)=>Promise<string>):Promise<Mirror>{
  requireValue(mirrorReady(state,k));
  const entries:Entry[]=[],boxes:string[]=[],copies:string[]=[];
  // Оставляем запас под подпись и оба уровня шифрования, включая длинные
  // строки UTF-8. Пока не получена квитанция, повторяем начало очереди.
  let used=0;
  for(const e of waiting(state,k).slice(0,8)){
    const box=await seal(JSON.stringify({context:context(k),entry:e}));
    used+=box.length+new TextEncoder().encode(JSON.stringify(e)).length;
    if(used>9600)break;
    entries.push(e);boxes.push(box);
  }
  let parcel:Parcel|undefined;
  const queue=relayEntries(state,k);
  if(queue.length&&wrap&&k.wants<=k.answered&&!k.ask){
    const upto=queue.at(-1)!.id;
    const after=Math.max(boardFrom(state,k.tag,k.root)?.chat??0,k.ackedParcel??0);
    const token=await wrap({kind:"chat",tag:k.tag,epoch:k.epoch,seq:upto,entries:queue,after});
    requireValue(token.length<=10400);
    parcel={after,upto,token};
  }
  let more=false;
  if(k.wants>k.answered){
    let size=0;
    for(let i=0;i<k.saved.length;i++){
      if(k.saved[i].id<=k.offset)continue;
      size+=k.boxes[i].length;
      if(copies.length===8||size>9600){more=true;break;}
      copies.push(k.boxes[i]);
    }
  }
  return {kind:"mirror",...(parcel?{parcel}:{}),...(k.parcels?.length?{receivedParcel:k.parcels.at(-1)!.upto}:{}),root:k.root,tag:k.tag,epoch:k.epoch,target:k.target,seq:numberAfter(state),
    ack:received(k),entries,boxes,ask:k.ask,after:k.after,answer:k.wants,copies,more};
}

export async function receiveMirror(state:Store,peer:Peer,p:Mirror,open:Box):Promise<Store>{
  parsePacket(p);
  const k=keeperFor(state,p.tag,p.root,peer),b=boardFrom(state,p.tag,p.root);
  const s=streamFor(state,p.tag,p.root,false);
  if(!s||!b||!k||p.seq<=k.seen||!permitsMirror(b,peer,p,false))return state;
  if(p.end)return changeKeeper(state,k,false);
  const link=b.links!.find(x=>samePeer(x,peer))!;
  const floor=Math.max(link.chat,received(k));
  const saved=k.saved.slice(),boxes=k.boxes.slice();
  // Автономный просмотр фильтруем по локальным часам, не по присланным
  // меткам. Непрозрачную очередь владельца по-прежнему доставляем целиком.
  const now=Date.now();
  const muted=offlineUntil(state,b,k.root,link.epoch,now)>now;
  const filter={until:k.filter?.until??0,seen:k.filter?.seen??0,times:k.filter?.times.filter(t=>t.at>=now-30000)??[]};
  for(const [i,e] of p.entries.entries()){
    if(e.id<=floor)continue;
    if(muted){filter.seen=e.id;continue;}
    if((b.group||b.portal)&&!e.srv&&publication(e)){
      filter.seen=e.id;
      if(filter.until>now)continue;
      const recent=new Set(filter.times.map(t=>t.id));
      if(flood(!!(b.portal?.strict??b.strict),filter.times.filter(t=>t.at>=now-10000).map(t=>t.at),
        saved.filter(x=>!x.move&&recent.has(x.id)),e)){
        filter.until=now+300000;
        continue;
      }
      filter.times=[...filter.times.slice(-63),{id:e.id,at:now}];
    }
    saved.push(e);boxes.push(p.boxes[i]);
  }
  // Номер подтверждения влияет только на повторы этому хранителю.
  // Очередь владельца очищает исключительно его подписанная версия.
  const parcels=k.parcels?.slice()??[];
  const previous=Math.max(link.chat,parcels.at(-1)?.upto??0);
  if(p.parcel&&p.parcel.upto>previous){
    if(p.parcel.after>previous||parcels.length>=128)return state;
    parcels.push(p.parcel);
  }
  const ackedParcel=p.receivedParcel===k.offeredParcel&&p.receivedParcel?p.receivedParcel:k.ackedParcel??0;
  const next={...k,...(b.group||b.portal?{filter}:{}),parcels,ackedParcel,seen:p.seq,ack:p.ack<=k.offered?Math.max(k.ack,p.ack):k.ack,
    saved,boxes,wants:p.ask,offset:p.after};
  let result=state;
  if(k.ask&&k.ask===p.answer){
    const pending=s.pending.slice();
    let last=k.after;
    for(const box of p.copies){
      const backup=JSON.parse(await open(box)) as {context:string;entry:Entry};
      fields(backup,["context","entry"]);
      const e=backup.entry;
      checkEntries([e]);
      requireValue(shareable(e)&&backup.context===context(k)&&e.id>last&&e.id<=state.sent&&link.channels.includes(e.channel));
      last=e.id;
      if(e.id<=b.chat!||b.portal&&!allowedCopy(b,k,e,true))continue;
      const prior=pending.find(x=>x.id===e.id);
      if(prior)requireValue(JSON.stringify(prior)===JSON.stringify(e));
      else pending.push(e);
      next.restored++;
    }
    const changed=pending.length!==s.pending.length;
    next.ask=p.more?numberAfter(state):0;
    next.after=p.more?last:0;
    result={...state,sent:Math.max(next.ask,state.sent),streams:state.streams!.map(x=>x===s&&changed?
      {...s,pending:pending.sort((a,b)=>a.id-b.id),cursor:1}:x)};
  }
  return update(result,next);
}
