import {boundedText,bytes,fields,requireValue as check} from "../identity/accountCrypto";
import {checkPlaybill,checkProgramme,leading,playbill,withdraw,type Programme,type Playbill,type Reservation} from "./cinemaPlan";
import type {Choice} from "./audience";
import {lease} from "./management";
import {flood} from "./governance";
import type {Board,Channel,Entry,Hosted,Role,Peer,Store} from "./rooms";

// Объявление остаётся в подписанной карточке. Полный состав, отметки о
// посещении и журнал живут только в защищённом документе владельца.
export const powers={post:"Писать",files:"Прикреплять файлы",events:"Вести мероприятия",erase:"Удалять записи",mute:"Ограничивать запись"};
export type Power=keyof typeof powers;
export const colors=["#bcf18b","#6ce0cc","#94c8ff","#caa7ff","#ffadbc","#ffce82"];
export const moods=["Рассвет","Орбита","Вершины","Волна"];
export const kinds=["Встреча","Кинопоказ","Трансляция","Игра"];
type Grant=Hosted["members"][number];
export type Badge={id:number;name:string;tone:number;allow:Power[]};
type Category={id:number;name:string;gate:number};
type Route={channel:number;category:number;gate:number;locked:boolean;slow:number};
type Seat={hits?:number[];epoch:number;roles:number[];until:number;last:{channel:number;at:number}[]};
export type Look={mood:number;tone:number;about:string;rules:string};
export type EventSpec={title:string;kind:number;start:number;duration:number;detail:string};
type Scheduled=EventSpec&{id:number;channel:number;version:number;cancelled:boolean};
type EventRow=Scheduled&{by:number;guests:number[];programme?:Programme};
export type ServerRequest=
  |Patrol
  |{type:"cinemaVote";id:number;version:number;choice:number}
  |{type:"rsvp";id:number;version:number;going:boolean}
  |{type:"schedule";event:EventSpec}
  |{type:"cancel";id:number;version:number}
  |{type:"report"|"erase";id:number;reason:string}
  |{type:"mute";id:number;minutes:number;reason:string};
export type ServerChange=
  |{type:"defense";strict:boolean;autonomous:boolean}
  |{type:"look";look:Look}
  |{type:"badge";badge:Badge}
  |{type:"order";id:number;step:1|-1}
  |{type:"forget";id:number}
  |{type:"assign";epoch:number;roles:number[]}
  |{type:"category";category:Category}
  |{type:"uncategorize";id:number}
  |{type:"route";route:Route}
  |{type:"restrict";epoch:number;minutes:number;reason:string}
  |{type:"resolve";id:number;erase:boolean}
  |{type:"plan";channel:number;event:EventSpec;films:Choice[];invited:number[]}
  |{type:"clearEvent";id:number}
  |{type:"revise";id:number;event:EventSpec}
  |{type:"event";channel:number;request:Extract<ServerRequest,{type:"schedule"|"cancel"|"rsvp"|"cinemaVote"}>};
export type ServerEdit={op:"server";version:number;change:ServerChange};
const actions={defense:"Защита сервера",spam:"Автоматическая пауза",issue:"Ссылка выдана",cancelPass:"Ссылка отозвана",clearEvent:"Удаление события",look:"Оформление",badge:"Роль",order:"Порядок ролей",forget:"Удаление роли",assign:"Назначение ролей",
 category:"Категория",uncategorize:"Удаление категории",route:"Права канала",restrict:"Ограничение",resolve:"Разбор жалобы",
 revise:"Изменение встречи",schedule:"Новое событие",cancel:"Отмена события",erase:"Удаление записи",mute:"Ограничение записи",
 report:"Жалоба",grant:"Допуск",drop:"Удаление канала",rename:"Название канала",channel:"Новый канал"};
export const auditName=(k:keyof typeof actions)=>actions[k];
type Case={id:number;post:number;by:number;reason:string};
type Audit={at:number;actor:number;action:keyof typeof actions;object:number;note:string};
export type Server={autonomous?:boolean;strict?:boolean;rev:number;look:Look;roles:Badge[];seats:Seat[];categories:Category[];routes:Route[];
 events:EventRow[];cases:Case[];audit:Audit[]};
export type Portal={duty?:Duty;strict?:boolean;rev:number;look:Look;badges:{name:string;tone:number}[];until:number;
 categories:{id:number;name:string}[];routes:{channel:number;category:number;post:boolean;files:boolean;slow:number;next:number}[];
 events:(Scheduled&{count:number;going:boolean;manage:boolean;programme?:Playbill})[];allow:Power[];targets:number[]};
export const initialServer=(rev:number):Server=>({rev,look:{mood:0,tone:0,about:"",rules:""},roles:[],seats:[],
 categories:[],routes:[],events:[],cases:[],audit:[]});
const num=(n:number,min=0,max=Number.MAX_SAFE_INTEGER)=>Number.isSafeInteger(n)&&n>=min&&n<=max;
const yes=(v:boolean)=>typeof v==="boolean";
const label=(s:string,n:number)=>boundedText(s,n,"Текст");
const optional=(s:string,n:number)=>{if(s!=="")label(s,n);};
const unique=(xs:unknown[])=>new Set(xs).size===xs.length;
const list=(xs:unknown[],max:number)=>Array.isArray(xs)&&xs.length<=max;
const order:Record<Role,number>={removed:0,reader:1,writer:2,moderator:3};
const seat=(s:Server,g:Grant)=>s.seats.find(x=>x.epoch===g.epoch);
export const badges=(s:Server,g:Grant)=>s.roles.filter(r=>seat(s,g)?.roles.includes(r.id));
function position(s:Server,id:number){return id?s.roles.length-s.roles.findIndex(r=>r.id===id):0;}
function rank(s:Server,g:Grant){return position(s,badges(s,g)[0]?.id??0);}
function higher(s:Server,a:Grant,b:Grant){
  return order[a.role]>order[b.role]||a.role===b.role&&rank(s,a)>rank(s,b);
}
export function capabilities(s:Server,g:Grant):Power[]{
  if(g.role==="removed")return [];
  const roles=badges(s,g);
  const allow:Power[]=roles.length?[...new Set(roles.flatMap(x=>x.allow))]:
    g.role==="moderator"?["post","files","erase"]:g.role==="writer"?["post","files"]:[];
  return allow.filter(k=>g.role==="moderator"||k!=="erase"&&k!=="mute"&&(g.role!=="reader"||k==="events"));
}
export function visible(h:Hosted,g:Grant,c:Channel){
  if(order[g.role]<order[c.min])return false;
  const s=h.server;if(!s)return true;
  const r=s.routes.find(x=>x.channel===c.id);
  if(!r)return true;
  const category=s.categories.find(x=>x.id===r.category);
  return rank(s,g)>=Math.max(position(s,r.gate),position(s,category?.gate??0));
}
export function routeFor(s:Server,g:Grant,channel:number){
  const r=s.routes.find(x=>x.channel===channel),m=seat(s,g),allow=capabilities(s,g);
  const post=allow.includes("post")&&!r?.locked,slow=r?.slow??0;
  const last=m?.last.find(l=>l.channel===channel)?.at;
  return {channel,category:r?.category??0,post,files:post&&allow.includes("files"),slow,next:last&&slow?last+slow*1000:0};
}
export function writes(h:Hosted,g:Grant,c:Channel,files=false,now=Date.now()){
  if(!visible(h,g,c)||order[g.role]<2)return false;
  if(!h.server)return true;
  const r=routeFor(h.server,g,c.id);
  return (files?r.files:r.post)&&r.next<=now&&(seat(h.server,g)?.until??0)<=now;
}
export function portalWrite(b:Board,ch:number,files=false,now=Date.now()){
  if(!b.portal)return b.role==="moderator"||b.role==="writer";
  const r=b.portal.routes.find(x=>x.channel===ch);
  return !!r&&(files?r.files:r.post)&&b.portal.until<=now&&r.next<=now;
}
function eligibleAuthor(h:Hosted,g:Grant,c:Channel){
  const route=routeFor(h.server!,g,c.id);
  return visible(h,g,c)&&order[g.role]>=2&&route.post&&!route.slow;
}
export function canMirror(h:Hosted,g:Grant,c:Channel){
  if(!h.server)return visible(h,g,c);
  return eligibleAuthor(h,g,c)&&(seat(h.server,g)?.until??0)<=Date.now();
}
function target(h:Hosted,g:Grant,post:number){
  const p=h.posts.find(x=>x.id===post);
  const other=p?.sender&&h.members.find(x=>x.id===p.sender&&x.epoch<=post&&x.role!=="removed");
  return other&&h.server&&higher(h.server,g,other)?other:undefined;
}

// Автономные действия разрешены только внутри согласованного круга
// взаимного хранения. Список старшинства вычисляет владелец, а не инициатор.
type Duty={expires:number;grants:{actor:number;erase:boolean;mute:boolean;targets:number[]}[]};
export type Patrol={type:"patrol";act:"mute"|"erase";subject:number;id:number;end:number};
function dutyFor(h:Hosted,g:Grant,links:NonNullable<Board["links"]>):Duty{
  const s=h.server!;
  const circle=h.members.filter(m=>m===g||links.some(l=>l.epoch===m.epoch));
  return {expires:h.seq+lease,grants:circle.flatMap(actor=>{
    const a=capabilities(s,actor),erase=a.includes("erase"),mute=a.includes("mute");
    if(!erase&&!mute)return [];
    const targets=circle.filter(t=>higher(s,actor,t)).map(t=>t.epoch);
    return targets.length?[{actor:actor.epoch,erase,mute,targets}]:[];
  })};
}
function dutyCheck(b:Board,d:Duty){
  fields(d,["expires","grants"]);
  check(b.chat!==undefined&&b.links&&d.expires===b.seq+lease&&num(d.expires)&&list(d.grants,8)&&unique(d.grants.map(x=>x.actor)));
  const circle=[b.epoch,...b.links!.map(l=>l.epoch)];
  for(const g of d.grants){
    fields(g,["actor","erase","mute","targets"]);
    check(circle.includes(g.actor)&&yes(g.erase)&&yes(g.mute)&&(g.erase||g.mute)&&list(g.targets,7)&&unique(g.targets)&&
      g.targets.every(n=>n!==g.actor&&circle.includes(n)));
  }
  for(const p of b.posts)if(p.subject)check(circle.includes(p.subject));
}
export function patrolAllowed(b:Board,actor:number,ch:number,r:Patrol,stamp:number,now=Date.now()){
  const d=b.portal?.duty;
  if(!d||now>=d.expires||stamp<b.portal!.rev||stamp>now+30000||r.end<=now||
    r.end>Math.min(d.expires,stamp+(r.act==="mute"?3600000:lease)))return false;
  const connected=(n:number)=>n===b.epoch||b.links?.some(l=>l.epoch===n&&l.channels.includes(ch));
  if(!b.channels.some(c=>c.id===ch)||!connected(actor)||!connected(r.subject))return false;
  if(!d.grants.some(g=>g.actor===actor&&g[r.act]&&g.targets.includes(r.subject)))return false;
  return r.act==="mute"&&!r.id||b.posts.some(p=>p.id===r.id&&p.channel===ch&&p.subject===r.subject);
}
export function dutyPreview(state:Store,b:Board,root:Peer,now=Date.now()){
  const hidden=new Set<number>(),until=new Map<number,number>();
  const matches=(p:Peer)=>p.id===root.id&&p.device===root.device;
  function collect(actor:number,entries:Entry[]){
    for(const e of entries){
      const r=e.srv;
      if(r?.type!=="patrol"||e.policy!==b.portal?.rev||!patrolAllowed(b,actor,e.channel,r,e.id,now))continue;
      if(r.act==="erase")hidden.add(r.id);
      else until.set(r.subject,Math.max(until.get(r.subject)??0,r.end));
    }
  }
  if(b.portal?.duty&&b.portal.duty.expires>now){
    const mine=state.streams?.find(s=>!s.host&&s.tag===b.tag&&s.epoch===b.epoch&&matches(s));
    if(mine)collect(b.epoch,mine.pending);
    for(const k of state.keepers??[])if(k.tag===b.tag&&k.epoch===b.epoch&&matches(k.root)&&
      b.links?.some(l=>l.id===k.id&&l.device===k.device&&l.epoch===k.target))collect(k.target,k.saved);
  }
  return {hidden,until};
}
function applyPatrol(h:Hosted,g:Grant,e:Entry,r:Patrol,s:Server,c:Channel,seq:number){
  const other=h.members.find(x=>x.epoch===r.subject),now=Date.now();
  check(s.autonomous&&g.mesh&&other?.mesh&&higher(s,g,other)&&capabilities(s,g).includes(r.act)&&
    // Уже полученная пауза запрещает автору писать, но не мешает другому
    // модератору скрыть его прежнюю запись в рамках той же версии прав.
    canMirror(h,g,c)&&eligibleAuthor(h,other,c)&&e.id>=s.rev&&e.id<=now+30000&&r.end>now&&
    r.end<=Math.min(h.seq+lease,e.id+(r.act==="mute"?3600000:lease)));
  if(r.id)check(target(h,g,r.id)===other&&h.posts.some(p=>p.id===r.id&&p.channel===c.id));
  if(r.act==="mute"){
    const m=slot(s,other.epoch);
    m.until=Math.max(m.until,r.end);
    log(s,seq,g.epoch,"mute",other.epoch,"Автономное решение");
    return h.posts;
  }
  check(r.id);
  log(s,seq,g.epoch,"erase",r.id,"Автономное решение");
  return h.posts.filter(p=>p.id!==r.id);
}

// Ограничение повторов использует местные часы. Внешним сервисам текст не уходит.
export function serverSpam(h:Hosted,g:Grant,e:Entry,seq:number){
  const s=h.server!;
  const recent=h.posts.slice(-256).filter(p=>p.sender===g.id&&p.id>=seq-30000);
  return flood(!!s.strict,(seat(s,g)?.hits??[]).filter(n=>n>=seq-10000),recent,e);
}

export function serverView(h:Hosted,g:Grant,channels:Channel[],links?:Board["links"]):Portal|undefined{
  const s=h.server;if(!s||g.role==="removed")return;
  const routes=channels.map(c=>routeFor(s,g,c.id)),allow=capabilities(s,g);
  const sees=(channel:number)=>channels.some(x=>x.id===channel);
  return {...(links&&s.autonomous?{duty:dutyFor(h,g,links)}:{}),strict:!!s.strict,rev:s.rev,look:s.look,badges:badges(s,g).map(({name,tone})=>({name,tone})),until:seat(s,g)?.until??0,
    categories:s.categories.filter(k=>routes.some(r=>r.category===k.id)).map(({id,name})=>({id,name})),routes,allow,
    events:s.events.filter(e=>sees(e.channel)&&(!e.programme||e.programme.invited.includes(g.epoch)))
      .map(({by,guests,programme,...x})=>({...x,...(programme?{programme:playbill(programme,g.epoch)}:{}),count:guests.length,
      going:guests.includes(g.epoch),manage:by===g.epoch&&allow.includes("events")})),
    targets:allow.some(k=>k==="erase"||k==="mute")?h.posts.filter(p=>sees(p.channel)).slice(-64)
      .filter(p=>target(h,g,p.id)).map(p=>p.id):[]};
}
function checkLook(x:Look){
  fields(x,["mood","tone","about","rules"]);check(num(x.mood,0,moods.length-1)&&num(x.tone,0,colors.length-1));
  optional(x.about,160);optional(x.rules,300);
}
function spec(e:EventSpec){
  label(e.title,64);optional(e.detail,120);
  check(num(e.kind,0,kinds.length-1)&&num(e.start,1,8640000000000000-86400000)&&num(e.duration,5,1440),"Проверьте время встречи.");
}
const eventKeys=["title","kind","start","duration","detail"];
function timing(e:EventSpec){
  fields(e,eventKeys);spec(e);
  check(e.start>Date.now()&&e.start<=Date.now()+366*86400000,"Выберите будущее время в пределах года.");
}
function checkPowers(v:Power[]){check(list(v,5)&&unique(v)&&v.every(k=>typeof k==="string"&&Object.hasOwn(powers,k)));}
function named(x:{name:string;tone:number}){label(x.name,28);check(num(x.tone,0,colors.length-1));}
function rows<T extends {id:number}>(xs:T[],limit:number){
  check(list(xs,limit)&&unique(xs.map(x=>x.id))&&xs.every(x=>num(x.id,1)),"Проверьте количество и номера записей.");
}
export function checkRequest(r:ServerRequest){
  if(r.type==="patrol"){
    fields(r,["type","act","id","subject","end"]);
    check((r.act==="mute"?r.id===0:r.act==="erase"&&num(r.id,1))&&num(r.subject,1)&&num(r.end,1));return;
  }
  if(r.type==="schedule"){fields(r,["type","event"]);fields(r.event,eventKeys);spec(r.event);return;}
  check(num(r.id,1));
  if(r.type==="cinemaVote"){
    fields(r,["type","id","version","choice"]);check(num(r.version,1)&&num(r.choice,0,5));return;
  }
  if(r.type==="rsvp"||r.type==="cancel"){
    fields(r,["type","id","version",...(r.type==="rsvp"?["going"]:[])]);
    check(num(r.version,1)&&(r.type!=="rsvp"||yes(r.going)));return;
  }
  check(r.type==="erase"||r.type==="mute"||r.type==="report");
  fields(r,["type","id","reason",...(r.type==="mute"?["minutes"]:[])]);
  label(r.reason,120);if(r.type==="mute")check(num(r.minutes,1,1440));
}
function validateEvent(e:Scheduled,channels:Channel[],seq:number){
  spec(e);check(num(e.id,1,seq)&&num(e.version,e.id,seq)&&yes(e.cancelled)&&channels.some(c=>c.id===e.channel));
}
export function checkPortal(b:Board){
  if(!("portal" in b))return;
  const p=b.portal!;
  check(!b.group&&b.role!=="removed"&&p&&num(p.rev,1,b.seq));
  if("strict" in p)check(yes(p.strict!));
  if("duty" in p)dutyCheck(b,p.duty!);
  fields(p,[...("duty" in p?["duty"]:[]),...("strict" in p?["strict"]:[]),"rev","look","badges","until","categories","routes","events","allow","targets"]);
  checkLook(p.look);checkPowers(p.allow);check(num(p.until)&&list(p.badges,12));
  for(const x of p.badges){fields(x,["name","tone"]);named(x);}
  rows(p.categories,10);
  for(const x of p.categories){fields(x,["id","name"]);label(x.name,32);}
  check(list(p.routes,12)&&unique(p.routes.map(x=>x.channel))&&p.routes.length===b.channels.length);
  for(const r of p.routes){
    fields(r,["channel","category","post","files","slow","next"]);
    check(b.channels.some(c=>c.id===r.channel)&&(r.category===0||p.categories.some(c=>c.id===r.category))&&
      yes(r.post)&&yes(r.files)&&num(r.slow,0,3600)&&num(r.next));
  }
  rows(p.events,12);
  for(const e of p.events){
    fields(e,[...eventKeys,"id","channel","version","cancelled","count","going","manage",...("programme" in e?["programme"]:[])]);validateEvent(e,b.channels,b.seq);
    if("programme" in e){
      check(e.programme&&e.kind===1&&!e.manage&&e.count<=33&&b.chat!==undefined);
      checkPlaybill(e.programme,b.seq);
    }
    check(num(e.count,0,257)&&yes(e.going)&&yes(e.manage));
  }
  check(list(p.targets,64)&&p.targets.every(x=>num(x,1,b.seq)));
}
export function checkServer(h:Hosted){
  if(!("server" in h))return;
  const s=h.server!;
  check(!h.group&&s&&num(s.rev,1,h.seq));
  if("strict" in s)check(yes(s.strict!));
  if("autonomous" in s)check(yes(s.autonomous!));
  fields(s,[...("strict" in s?["strict"]:[]),...("autonomous" in s?["autonomous"]:[]),"rev","look","roles","categories","routes","seats","cases","events","audit"]);
  checkLook(s.look);
  rows(s.roles,12);rows(s.categories,10);
  const known=(id:number)=>s.roles.some(r=>r.id===id);
  for(const xs of [s.roles,s.categories])check(unique(xs.map(x=>x.name.toLowerCase())),"Название уже занято.");
  for(const r of s.roles){fields(r,["id","name","tone","allow"]);named(r);checkPowers(r.allow);}
  for(const c of s.categories){fields(c,["id","name","gate"]);label(c.name,32);check(!c.gate?c.gate===0:known(c.gate));}
  const channel=(id:number)=>h.channels.some(x=>x.id===id);
  check(list(s.routes,12)&&unique(s.routes.map(r=>r.channel)));
  for(const r of s.routes){
    fields(r,["channel","category","gate","locked","slow"]);
    check(channel(r.channel)&&yes(r.locked)&&num(r.slow,0,3600)&&(r.category===0||s.categories.some(c=>c.id===r.category))&&
      (r.gate===0||known(r.gate)),"Канал или роль недоступны.");
    check(r.channel!==1||!r.gate&&!s.categories.find(c=>c.id===r.category)?.gate,"Общий канал должен оставаться доступен всем.");
  }
  const member=(id:number)=>h.members.some(m=>m.epoch===id&&m.role!=="removed");
  check(list(s.seats,256)&&unique(s.seats.map(m=>m.epoch)));
  for(const m of s.seats){
    fields(m,["epoch","roles","until","last",...("hits" in m?["hits"]:[])]);
    if("hits" in m)check(list(m.hits!,20)&&m.hits!.every(n=>num(n,1,h.seq)));
    check(member(m.epoch)&&list(m.roles,12)&&unique(m.roles)&&m.roles.every(known)&&num(m.until)&&list(m.last,12)&&unique(m.last.map(x=>x.channel)));
    for(const l of m.last){fields(l,["channel","at"]);check(channel(l.channel)&&num(l.at,1,h.seq));}
  }
  rows(s.events,12);
  for(const e of s.events){
    fields(e,[...eventKeys,"id","channel","version","cancelled","by","guests",...("programme" in e?["programme"]:[])]);validateEvent(e,h.channels,h.seq);
    if("programme" in e){
      check(e.programme&&e.kind===1&&!e.by);
      checkProgramme(e.programme,h.seq,n=>eligible(h,e.channel,n),e.cancelled);
      check(e.guests.every(n=>!n||e.programme!.invited.includes(n)));
    }
    check(num(e.by)&&list(e.guests,257)&&unique(e.guests)&&e.guests.every(x=>x===0||member(x)));
  }
  rows(s.cases,100);
  for(const x of s.cases){fields(x,["id","post","by","reason"]);label(x.reason,120);check(num(x.post,1)&&num(x.by,1));}
  check(list(s.audit,200));
  for(const x of s.audit){
    fields(x,["at","actor","action","object","note"]);
    check(num(x.at,1,h.seq)&&num(x.actor)&&num(x.object)&&typeof x.action==="string"&&Object.hasOwn(actions,x.action));
    optional(x.note,120);
  }
  check(bytes(JSON.stringify({events:s.events.map(e=>({...e,guests:[]})),look:s.look,roles:s.roles,categories:s.categories})).length<10400,
    "Сократите описания или уберите завершённые мероприятия.");
}
function log(s:Server,at:number,actor:number,action:Audit["action"],object:number,note=""){
  s.audit=[...s.audit.slice(-199),{at,actor,action,object,note}];
}
function slot(s:Server,epoch:number){
  let x=s.seats.find(m=>m.epoch===epoch);
  if(!x){x={epoch,roles:[],until:0,last:[]};s.seats.push(x);}
  return x;
}
function replace<T extends {id:number}>(xs:T[],item:T,seq:number){
  check(item.id===0||xs.some(x=>x.id===item.id),"Запись уже изменилась.");
  return item.id?xs.map(x=>x.id===item.id?item:x):[...xs,{...item,id:seq}];
}
function restrict(s:Server,epoch:number,minutes:number,at:number){
  check(num(minutes,0,43200));slot(s,epoch).until=minutes?at+minutes*60000:0;s.rev=at;
}
function eligible(h:Hosted,channel:number,epoch:number){
  const c=h.channels.find(c=>c.id===channel);
  return !!c&&h.members.some(g=>g.epoch===epoch&&g.role!=="removed"&&g.chat!==undefined&&visible(h,g,c));
}

export function reserveShow(h:Hosted,r:Reservation,channel:number,cid:string,seq:number){
  const server=structuredClone(h.server),now=Date.now();
  const e=server?.events.find(x=>x.id===r.id&&x.version===r.version&&x.channel===channel);
  check(server&&e&&e.programme&&!e.cancelled&&!e.programme.started&&now>=e.start&&now<e.start+e.duration*60000,
    "Сеанс ещё не начался, уже запущен или отменён.");
  const p=e.programme;
  checkProgramme(p,h.seq,n=>eligible(h,channel,n));
  const winner=leading(playbill(p,0).votes);
  check(p.films[winner].cid===cid,"Результаты изменились. Откройте сеанс заново.");
  p.started=seq;p.winner=winner;
  return {server,party:{closed:true,invited:[...p.invited],choices:[]}};
}

function eventAction(s:Server,seq:number,actor:number,channel:number,r:Extract<ServerRequest,{type:"schedule"|"cancel"|"rsvp"|"cinemaVote"}>){
  checkRequest(r);
  if(r.type==="schedule"){
    timing(r.event);
    check(s.events.length<12,"Сначала уберите завершённое мероприятие.");
    s.events.push({...r.event,by:actor,id:seq,channel,version:seq,guests:[],cancelled:false});
    log(s,seq,actor,"schedule",seq,r.event.title);return;
  }
  const e=s.events.find(x=>x.id===r.id&&x.channel===channel);
  check(e&&e.version===r.version&&!e.cancelled&&Date.now()<e.start+e.duration*60000,"Встреча уже изменилась или завершилась.");
  const p=e.programme;
  check(!p||!actor||p.invited.includes(actor),"Приглашение недействительно.");
  if(r.type==="cinemaVote"){
    check(p&&p.films.length>1&&r.choice<=p.films.length&&!p.started&&Date.now()<e.start,"Голосование закрыто.");
    p.ballots[actor?p.invited.indexOf(actor)+1:0]=r.choice;return;
  }
  if(r.type==="cancel"){
    check(!p?.started);
    check(!actor||e.by===actor);e.cancelled=true;e.version=seq;log(s,seq,actor,"cancel",e.id);
  }else{
    e.guests=e.guests.filter(n=>n!==actor);if(r.going)e.guests.push(actor);
  }
}
export function editServer(h:Hosted,a:ServerEdit,previous:number){
  check(!h.group&&previous===a.version,"Сервер изменился. Проверьте действие ещё раз.");
  const seq=h.seq,s=structuredClone(h.server??initialServer(seq)),x=a.change;
  const result={...h,server:s};
  let object=0,note="";
  switch(x.type){
    case "defense":
      check(yes(x.strict)&&yes(x.autonomous));s.strict=x.strict;s.autonomous=x.autonomous;s.rev=seq;break;
    case "look":s.look=x.look;break;
    case "badge":s.roles=replace(s.roles,x.badge,seq);object=x.badge.id||seq;note=x.badge.name;s.rev=seq;break;
    case "order":{
      const i=s.roles.findIndex(r=>r.id===x.id),j=i+x.step;
      check(i>=0&&Math.abs(x.step)===1&&s.roles[j]);[s.roles[i],s.roles[j]]=[s.roles[j],s.roles[i]];
      object=x.id;s.rev=seq;break;
    }
    case "forget":
      check(s.roles.some(r=>r.id===x.id)&&!s.categories.some(c=>c.gate===x.id)&&!s.routes.some(r=>r.gate===x.id)&&
        !s.seats.some(m=>m.roles.includes(x.id)),"Сначала снимите роль с участников и правил доступа.");
      s.roles=s.roles.filter(r=>r.id!==x.id);object=x.id;s.rev=seq;break;
    case "assign":slot(s,x.epoch).roles=x.roles;object=x.epoch;s.rev=seq;break;
    case "category":s.categories=replace(s.categories,x.category,seq);object=x.category.id||seq;note=x.category.name;s.rev=seq;break;
    case "uncategorize":
      check(s.categories.some(c=>c.id===x.id)&&!s.routes.some(r=>r.category===x.id),"Перенесите каналы перед удалением.");
      s.categories=s.categories.filter(c=>c.id!==x.id);object=x.id;s.rev=seq;break;
    case "route":s.routes=[...s.routes.filter(r=>r.channel!==x.route.channel),x.route];object=x.route.channel;s.rev=seq;break;
    case "restrict":label(x.reason,120);object=x.epoch;note=x.reason;restrict(s,x.epoch,x.minutes,seq);break;
    case "resolve":{
      const c=s.cases.find(c=>c.id===x.id);check(c&&yes(x.erase));
      object=c.post;note=x.erase?"Удалено":"Отклонено";
      if(x.erase)result.posts=result.posts.filter(p=>p.id!==object);
      s.cases=s.cases.filter(y=>y.id!==c.id);break;
    }
    case "plan":{
      timing(x.event);
      check(x.event.kind===1&&s.events.length<12&&Array.isArray(x.invited)&&x.invited.length<=32,"Проверьте афишу и гостей.");
      const programme={films:x.films,invited:x.invited,ballots:Array(x.invited.length+1).fill(0) as number[]};
      checkProgramme(programme,seq,n=>eligible(h,x.channel,n));
      s.events.push({...x.event,programme,by:0,id:seq,channel:x.channel,version:seq,guests:[0],cancelled:false});
      log(s,seq,0,"schedule",seq,x.event.title);return result;
    }
    case "event":check(h.channels.some(c=>c.id===x.channel));eventAction(s,seq,0,x.channel,x.request);return result;
    case "revise":{
      const e=s.events.find(e=>e.id===x.id);check(e&&!e.cancelled&&!e.programme);timing(x.event);
      Object.assign(e,x.event,{version:seq,guests:[]});object=e.id;note=x.event.title;break;
    }
    case "clearEvent":{
      const e=s.events.find(e=>e.id===x.id);check(e&&(e.cancelled||e.start+e.duration*60000<=Date.now()));
      s.events=s.events.filter(v=>v!==e);object=e.id;break;
    }
    default:throw Error("Неизвестная настройка.");
  }
  log(s,seq,0,x.type,object,note);
  return result;
}
export function reconcileServer(h:Hosted,action?:string,id=0){
  if(!h.server)return h;
  const s=structuredClone(h.server),live=h.members.filter(g=>g.role!=="removed");
  const exists=(n:number)=>h.channels.some(c=>c.id===n);
  s.routes=s.routes.filter(r=>exists(r.channel));
  s.seats=s.seats.filter(m=>live.some(g=>g.epoch===m.epoch));
  for(const m of s.seats)m.last=m.last.filter(x=>exists(x.channel));
  s.events=s.events.filter(e=>exists(e.channel));
  for(const e of s.events){
    if(e.programme){
      withdraw(e.programme,n=>eligible(h,e.channel,n));
      if(!e.programme.invited.length)e.cancelled=true;
    }
    e.guests=e.guests.filter(n=>!n||(e.programme?e.programme.invited.includes(n):
      live.some(g=>g.epoch===n&&visible(h,g,h.channels.find(c=>c.id===e.channel)!))));
  }
  s.cases=s.cases.filter(x=>h.posts.some(p=>p.id===x.post));
  if(s.autonomous&&action==="grant")s.rev=h.seq;
  if(action==="issue"||action==="cancelPass")log(s,h.seq,0,action,id);
  if(action==="grant"||action==="drop"||action==="erase"||action==="channel"||action==="rename")log(s,h.seq,0,action,id);
  return {...h,server:s};
}
export function canRequest(b:Board,r:ServerRequest,ch:number){
  const p=b.portal;
  if(!p||p.until>Date.now()||!b.channels.some(c=>c.id===ch))return false;
  if(r.type==="patrol")return patrolAllowed(b,b.epoch,ch,r,Date.now());
  if(r.type==="schedule")return p.allow.includes("events");
  if(r.type==="cinemaVote")return p.events.some(e=>e.channel===ch&&e.id===r.id&&e.version===r.version&&!e.cancelled&&
    e.programme&&!e.programme.started&&e.start>Date.now()&&e.programme.films.length>1&&r.choice<=e.programme.films.length);
  if(r.type==="cancel"||r.type==="rsvp")return p.events.some(e=>e.channel===ch&&e.id===r.id&&e.version===r.version&&!e.cancelled&&(r.type==="rsvp"||e.manage));
  return b.posts.some(x=>x.channel===ch&&x.id===r.id&&!x.self)&&(r.type==="report"||p.targets.includes(r.id)&&p.allow.includes(r.type));
}
export function rememberPost(h:Hosted,g:Grant,ch:number,at:number){
  if(!h.server)return h;
  const s=structuredClone(h.server),m=slot(s,g.epoch);
  m.hits=[...(m.hits??[]).filter(n=>n>=at-10000).slice(-19),at];
  m.last=[...m.last.filter(x=>x.channel!==ch),{channel:ch,at}];
  return {...h,server:s};
}
export function serverEntry(h:Hosted,g:Grant,e:Entry,seq:number,callsign:string):Hosted{
  const c=h.channels.find(x=>x.id===e.channel),r=e.srv;
  check(h.server&&c&&visible(h,g,c)&&h.server.rev===e.policy&&!e.move&&!e.topic&&!e.control&&
    (seat(h.server,g)?.until??0)<=Date.now());
  if(!r){
    check(writes(h,g,c));
    if(serverSpam(h,g,e,seq)){
      const s=structuredClone(h.server),m=slot(s,g.epoch);
      m.until=seq+300000;m.hits=[];
      log(s,seq,0,"spam",g.epoch,"5 минут");
      return {...h,server:s};
    }
    const updated=rememberPost(h,g,c.id,seq);
    return {...updated,posts:[...h.posts,{id:seq,channel:c.id,author:callsign,text:e.text,sender:g.id}]};
  }
  checkRequest(r);
  const s=structuredClone(h.server),actor=g.epoch,allow=capabilities(s,g),out={...h,server:s};
  if(r.type==="patrol"){
    out.posts=applyPatrol(h,g,e,r,s,c,seq);
  }else if(r.type==="schedule"||r.type==="rsvp"||r.type==="cinemaVote"||r.type==="cancel"){
    check(r.type==="rsvp"||r.type==="cinemaVote"||allow.includes("events"));
    eventAction(s,seq,actor,c.id,r);
  }else{
    const p=h.posts.find(x=>x.channel===c.id&&x.id===r.id);
    check(p&&p.sender!==g.id);
    if(r.type==="report"){
      check(!s.cases.some(x=>x.by===actor&&x.post===p.id)&&s.cases.filter(x=>x.by===actor).length<5&&s.cases.length<100);
      s.cases.push({post:p.id,id:seq,by:actor,reason:r.reason});log(s,seq,actor,"report",p.id);
    }else{
      const other=target(h,g,p.id);check(other&&allow.includes(r.type));
      if(r.type==="mute"){
        restrict(s,other.epoch,r.minutes,seq);
        log(s,seq,actor,"mute",other.epoch,r.reason);
      }else{
        out.posts=h.posts.filter(x=>x.id!==p.id);log(s,seq,actor,"erase",p.id,r.reason);
      }
    }
  }
  return out;
}
