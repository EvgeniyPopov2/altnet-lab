import {boundedText,fields,requireValue} from "../identity/accountCrypto";
import type {ContactPreview,ProfileView} from "../identity/accountService";
import {readAnnouncement} from "./directory";

export const roles={reader:"Читатель",writer:"Автор",moderator:"Модератор",removed:"Исключён"};
export type Role=keyof typeof roles;
const level={removed:0,reader:1,writer:2,moderator:3};
export type Channel={id:number;name:string;min:Exclude<Role,"removed">};
type Post={id:number;channel:number;author:string;text:string};
export type Peer={id:string;device:string};
type Grant=Peer&{role:Role;epoch:number;seen:number};
export type Content={channels:Channel[];posts:Post[]};
export type Board=Content&{kind:"board";tag:string;seq:number;epoch:number;role:Role};
export type Proposal={kind:"proposal";tag:string;seq:number;epoch:number;channel:number;text:string;remove:number};
export type Packet=Board|Proposal;
export type Hosted=Content&{tag:string;seq:number;members:Grant[]};
export type Letter=Peer&{packet:Packet};
export type Store={hosted:Hosted[];inbox:Letter[];sent:number};
export type Edit=
  | {op:"grant";peer:Peer;role:Role}
  | {op:"channel";name:string;min:Channel["min"]}
  | {op:"drop";channel:number}
  | {op:"post";channel:number;text:string}
  | {op:"erase";id:number}
  | {op:"review";peer:Peer;seq:number;allow:boolean};

export function samePeer(a:Peer,b:Peer){return a.id===b.id&&a.device===b.device;}
export function emptyRooms():Store{return {hosted:[],inbox:[],sent:0};}
export function hosted(store:Store,tag:string):Hosted{
  return store.hosted.find(h=>h.tag===tag)??{tag,seq:1,channels:[{id:1,name:"Общий",min:"reader"}],posts:[],members:[]};
}
export function active(person:{id:string;devices:{id:string;revoked?:boolean}[]}|undefined,peer:Peer){
  return person?.id===peer.id&&person.devices.some(d=>d.id===peer.device&&!d.revoked);
}
export function hasRoom(person:Pick<ContactPreview,"showcase">,tag:string){
  return person.showcase?.items.filter(item=>readAnnouncement(item)?.tag===tag).length===1;
}
const number=(n:unknown)=>typeof n==="number"&&Number.isSafeInteger(n)&&n>0;
const tagId=(s:unknown)=>typeof s==="string"&&/^c[a-f0-9]{15}$/.test(s);
const validRole=(r:unknown):r is Role=>typeof r==="string"&&Object.hasOwn(roles,r);
const validId=(s:unknown)=>typeof s==="string"&&/^[a-f0-9]{64}$/.test(s);
export function canRead(role:Role,c:Channel){return level[role]>=level[c.min];}
function checkContent(content:Content,role:Role){
  const {channels,posts}=content;
  requireValue(Array.isArray(channels)&&channels.length<=12&&Array.isArray(posts)&&posts.length<=64);
  const channelIds=new Set<number>(),ids=new Set<number>();
  for(const c of channels){
    fields(c,["id","name","min"]);
    requireValue(number(c.id)&&!channelIds.has(c.id)&&validRole(c.min)&&level[c.min]>0&&canRead(role,c));
    boundedText(c.name,40,"Канал");channelIds.add(c.id);
  }
  for(const post of posts){
    fields(post,["id","channel","author","text"]);
    requireValue(number(post.id)&&!ids.has(post.id)&&channelIds.has(post.channel));
    boundedText(post.author,32,"Позывной");boundedText(post.text,800,"Сообщение");ids.add(post.id);
  }
  requireValue(new TextEncoder().encode(JSON.stringify({channels,posts})).length<=20500,
    "Лента заполнена. Уберите старые сообщения перед публикацией.");
}
export function parsePacket(value:unknown):Packet{
  const p=value as Packet;
  requireValue(tagId(p.tag)&&number(p.seq)&&number(p.epoch));
  if(p.kind==="board"){
    fields(p,["kind","tag","seq","epoch","role","channels","posts"]);
    requireValue(validRole(p.role)&&p.epoch<=p.seq);
    checkContent(p,p.role);
  }else{
    fields(p,["kind","tag","seq","epoch","channel","remove","text"]);
    requireValue(p.kind==="proposal"&&number(p.channel)&&(p.remove===0||number(p.remove)));
    if(p.remove)requireValue(p.text==="");else boundedText(p.text,800,"Сообщение");
  }
  return p;
}
export function checkedStore(store:Store):Store{
  fields(store,["hosted","inbox","sent"]);
  requireValue(Array.isArray(store.hosted)&&store.hosted.length<=32&&Array.isArray(store.inbox)&&store.inbox.length<=256&&
    (store.sent===0||number(store.sent)));
  const tags=new Set<string>(),keys=new Set<string>();
  for(const h of store.hosted){
    fields(h,["tag","seq","members","channels","posts"]);
    requireValue(tagId(h.tag)&&!tags.has(h.tag)&&number(h.seq)&&Array.isArray(h.members)&&h.members.length<=128);
    tags.add(h.tag);
    checkContent(h,"moderator");
    const seen=new Set<string>();
    for(const g of h.members){
      fields(g,["id","device","role","epoch","seen"]);
      requireValue(validId(g.id)&&validId(g.device)&&!seen.has(g.id)&&validRole(g.role)&&number(g.epoch)&&
        g.epoch<=h.seq&&(g.seen===0||number(g.seen)));
      seen.add(g.id);
    }
  }
  for(const l of store.inbox){
    fields(l,["id","device","packet"]);
    const p=parsePacket(l.packet),key=l.id+":"+p.kind+":"+p.tag;
    requireValue(validId(l.id)&&validId(l.device)&&!keys.has(key));keys.add(key);
  }
  requireValue(JSON.stringify(store).length<=900000,"Недостаточно места в списке серверов.");
  return store;
}

// В сеть уходит только выборка для указанного устройства. Состав участников
// и тексты из недоступных каналов не попадают в подписываемый документ.
export function snapshotFor(h:Hosted,peer:Peer):Board{
  const g=h.members.find(m=>samePeer(m,peer));
  requireValue(g,"Сначала задайте доступ.");
  const channels=h.channels.filter(c=>canRead(g.role,c));
  const posts=h.posts.filter(p=>channels.some(c=>c.id===p.channel));
  return {kind:"board",tag:h.tag,seq:h.seq,epoch:g.epoch,role:g.role,channels,posts};
}
export function allowed(h:Hosted,peer:Peer,p:Proposal){
  const grant=h.members.find(m=>samePeer(m,peer)),channel=h.channels.find(c=>c.id===p.channel);
  return !!(grant&&channel&&p.tag===h.tag&&p.epoch===grant.epoch&&p.seq>grant.seen&&
    level[grant.role]>=level.writer&&canRead(grant.role,channel)&&(!p.remove||
    (grant.role==="moderator"&&h.posts.some(post=>post.id===p.remove&&post.channel===p.channel))));
}

export function mergeLetter(state:Store,incoming:Letter):Store{
  const p=parsePacket(incoming.packet);
  const prior=state.inbox.find(l=>l.id===incoming.id&&l.packet.tag===p.tag&&l.packet.kind===p.kind);
  if(p.kind==="board"&&prior&&prior.device!==incoming.device)return state;
  if(p.kind==="proposal"&&!allowed(hosted(state,p.tag),incoming,p))return state;
  if(prior&&prior.packet.epoch===p.epoch&&prior.packet.seq>=p.seq)return state;
  if(prior&&p.kind==="board"&&(prior.packet.seq>=p.seq||prior.packet.epoch>p.epoch))return state;
  if(!prior&&state.inbox.filter(l=>l.id===incoming.id).length>=12)return state;
  return checkedStore({...state,inbox:[...state.inbox.filter(l=>l!==prior),incoming]});
}

export function applyEdit(state:Store,owner:ProfileView,tag:string,action:Edit):Store{
  requireValue(owner.primary&&hasRoom(owner,tag),"Нужна карточка владельца на основном устройстве.");
  const h=hosted(state,tag),seq=Math.max(Date.now(),h.seq+1),next={...h,seq};
  let inbox=state.inbox;
  if(action.op==="grant"){
    const {peer,role}=action;
    requireValue(active(owner.contacts.find(c=>c.id===peer.id),peer)&&validRole(role));
    const prior=h.members.find(m=>m.id===peer.id);
    requireValue(!prior||prior.device===peer.device,"Доступ уже связан с другим устройством.");
    requireValue(prior?.role!==role&&(role!=="removed"||prior));
    next.members=[...h.members.filter(m=>m.id!==peer.id),{id:peer.id,device:peer.device,role,epoch:seq,seen:0}];
  }else if(action.op==="channel"){
    const name=action.name.trim();
    requireValue(h.channels.length<12&&!h.channels.some(c=>c.name.toLowerCase()===name.toLowerCase()),"Имя занято или достигнут предел каналов.");
    next.channels=[...h.channels,{id:seq,name,min:action.min}];
  }else if(action.op==="drop"){
    requireValue(action.channel!==1&&!h.posts.some(p=>p.channel===action.channel),"Можно удалить только пустой дополнительный канал.");
    next.channels=h.channels.filter(c=>c.id!==action.channel);
  }else if(action.op==="post"){
    next.posts=[...h.posts,{id:seq,channel:action.channel,text:action.text.trim(),author:owner.callsign}];
  }else if(action.op==="erase"){
    next.posts=h.posts.filter(p=>p.id!==action.id);
  }else{
    const letter=inbox.find(l=>samePeer(l,action.peer)&&l.packet.tag===tag&&l.packet.kind==="proposal");
    const p=letter?.packet,person=owner.contacts.find(c=>c.id===action.peer.id);
    requireValue(person&&active(person,action.peer)&&p?.kind==="proposal"&&p.seq===action.seq&&allowed(h,action.peer,p),
      "Предложение устарело или доступ изменён.");
    next.members=h.members.map(g=>samePeer(g,action.peer)?{...g,seen:p.seq}:g);
    if(action.allow){
      if(p.remove)next.posts=h.posts.filter(post=>post.id!==p.remove);
      else next.posts=[...h.posts,{id:seq,channel:p.channel,text:p.text,author:person.callsign}];
    }
  }
  inbox=inbox.filter(l=>l.packet.kind!=="proposal"||l.packet.tag!==tag||allowed(next,l,l.packet));
  return checkedStore({...state,hosted:[...state.hosted.filter(r=>r.tag!==tag),next],inbox});
}
