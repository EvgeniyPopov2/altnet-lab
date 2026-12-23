import {boundedText,fields,requireValue as check} from "../identity/accountCrypto";
import type {ProfileView} from "../identity/accountService";
import {allows,record,rights,type MemberRole} from "./management";
import type {Board,Entry,Hosted,Peer} from "./rooms";

// Во внешней очереди только номера объектов группы. Имена из адресной книги,
// идентификаторы устройств и список подавших жалобу остаются у владельца.
export const powers={admit:"Рассматривать заявки",review:"Разбирать жалобы",restrict:"Ограничивать запись"};
export type Power=keyof typeof powers;
export type Office={revision:number;allow:Power[]};
export const reasons={spam:"Спам",abuse:"Оскорбления",fraud:"Мошенничество",danger:"Опасный контент",other:"Нарушение правил"};
export type Reason=keyof typeof reasons;
export const outcomes={open:"На рассмотрении",dismiss:"Отклонена",erase:"Сообщение удалено"};
type Outcome=keyof typeof outcomes;
export type Complaint={id:number;post:number;by:string;reason:Reason;state:Outcome};
type RequestView={id:number;name:string;role:MemberRole;expires:number};
type ReportView={id:number;post:number;author:string;excerpt:string;reason:Reason};
export type Desk=Office&{requests:RequestView[];reports:ReportView[]};
export type Receipt=Pick<Complaint,"post"|"state">;
export type Decision={kind:"admit";id:number;accept:boolean}|{kind:"review";id:number;result:"dismiss"|"erase"};
export type Control={kind:"report";id:number;reason:Reason}|((Decision|{kind:"restrict";id:number;minutes:number})&{revision:number});
export type GovernanceEdit={op:"delegate";peer:Peer;allow:Power[]}|{op:"decide";decision:Decision}|{op:"guard";strict:boolean};
type Member=Hosted["members"][number];
const pos=(n:number)=>Number.isSafeInteger(n)&&n>0;
const known=(set:object,k:string)=>typeof k==="string"&&Object.hasOwn(set,k);
export function checkPowers(keys:Power[]){
  check(Array.isArray(keys)&&keys.length<=3&&keys.every(k=>known(powers,k))&&new Set(keys).size===keys.length);
}
export function checkControl(v:Control){
  check(v&&pos(v.id));
  if(v.kind==="report"){
    fields(v,["id","kind","reason"]);check(known(reasons,v.reason));return;
  }
  check(pos(v.revision));
  if(v.kind==="admit"){
    fields(v,["id","kind","revision","accept"]);check(typeof v.accept==="boolean");
  }else if(v.kind==="review"){
    fields(v,["id","kind","revision","result"]);check(v.result==="dismiss"||v.result==="erase");
  }else{
    fields(v,["id","kind","revision","minutes"]);check(v.kind==="restrict"&&[5,60,1440].includes(v.minutes));
  }
}
export function checkGovernance(h:Hosted){
  if("strict" in h)check(h.group&&typeof h.strict==="boolean");
  for(const g of h.members){
    if("office" in g){
      const o=g.office;
      check(h.group&&g.role==="moderator"&&o&&pos(o.revision)&&o.revision<=h.seq);
      fields(o,["revision","allow"]);checkPowers(o.allow);check(o.allow.length);
    }
    if("activity" in g)check(h.group&&Array.isArray(g.activity)&&g.activity.length<=20&&g.activity.every(t=>pos(t)&&t<=h.seq));
  }
  if("reports" in h){
    check(h.group&&Array.isArray(h.reports)&&h.reports.length<=128);
    const ids=new Set<number>();
    for(const r of h.reports){
      fields(r,["id","post","by","reason","state"]);
      check(pos(r.id)&&r.id<=h.seq&&!ids.has(r.id)&&pos(r.post)&&r.post<r.id&&typeof r.by==="string"&&/^[a-f0-9]{64}$/.test(r.by)&&
        known(reasons,r.reason)&&known(outcomes,r.state));
      ids.add(r.id);
    }
  }
}
export function checkDesk(b:Board){
  if("strict" in b)check(b.access&&typeof b.strict==="boolean");
  if("receipts" in b){
    check(b.access&&Array.isArray(b.receipts)&&b.receipts.length<=8);
    for(const r of b.receipts){
      fields(r,["post","state"]);check(pos(r.post)&&known(outcomes,r.state));
    }
  }
  if(!("desk" in b))return;
  const d=b.desk;
  check(d&&b.access&&b.role==="moderator"&&pos(d.revision)&&d.revision<=b.seq);
  fields(d,["revision","allow","requests","reports"]);checkPowers(d.allow);
  check(d.allow.length&&Array.isArray(d.requests)&&d.requests.length<=6&&Array.isArray(d.reports)&&d.reports.length<=6);
  for(const r of d.requests){
    fields(r,["id","name","role","expires"]);
    check(d.allow.includes("admit")&&pos(r.id)&&pos(r.expires)&&r.id<=b.seq&&(r.role==="reader"||r.role==="writer"));
    boundedText(r.name,32,"Позывной");
  }
  for(const r of d.reports){
    fields(r,["id","post","author","excerpt","reason"]);
    check(d.allow.includes("review")&&pos(r.id)&&r.id<=b.seq&&pos(r.post)&&known(reasons,r.reason));
    boundedText(r.author,32,"Позывной");boundedText(r.excerpt,100,"Текст");
  }
}
export function requests(h:Hosted,owner=false):RequestView[]{
  return (h.passes??[]).flatMap(p=>p.applied&&p.expires>Date.now()&&(owner||p.role!=="moderator")?
    [{id:p.seq,name:p.applied,role:p.role,expires:p.expires}]:[]);
}
function answerable(h:Hosted,r:Complaint){
  const post=h.posts.find(p=>p.id===r.post);
  const target=h.members.find(m=>m.id===post?.sender);
  return post&&target&&target.role!=="moderator"&&target.role!=="removed"&&target.epoch<=post.id?post:undefined;
}
export function reports(h:Hosted,owner=false,except?:string):ReportView[]{
  return (h.reports??[]).flatMap(r=>{
    if(r.state!=="open"||r.by===except)return [];
    const post=owner?h.posts.find(p=>p.id===r.post):answerable(h,r);
    if(!post)return [];
    return [{id:r.id,post:r.post,author:post.author,excerpt:Array.from(post.text).slice(0,48).join("").trim(),reason:r.reason}];
  });
}
export function deskFor(h:Hosted,g:Member){
  if(!h.group||g.role==="removed")return {};
  const o=g.office;
  const own=(h.reports??[]).filter(r=>r.by===g.id).slice(-8).map(({post,state})=>({post,state}));
  const desk=o&&(!g.pause||g.pause.until<=Date.now())?{...o,
    requests:o.allow.includes("admit")?requests(h).slice(0,6):[],
    reports:o.allow.includes("review")?reports(h,false,g.id).slice(0,6):[]}:undefined;
  return {...(desk?{desk}:{}),...(own.length?{receipts:own}:{}),...(h.strict?{strict:true}:{} )};
}
// Любое удаление, в том числе всей темы, закрывает обращения по удалённым записям.
export function reconcile(h:Hosted):Hosted{
  if(!h.reports?.length)return h;
  const posts=new Set(h.posts.map(p=>p.id));
  return {...h,reports:h.reports.map(r=>r.state==="open"&&!posts.has(r.post)?{...r,state:"erase"}:r)};
}
export function decide(h:Hosted,owner:ProfileView,actor:string,d:Decision):Hosted{
  check(h.group&&pos(d.id));
  const self=actor===owner.id;
  const officer=h.members.find(m=>m.id===actor);
  if(!self)check(officer?.office?.allow.includes(d.kind));
  if(d.kind==="admit"){
    const p=h.passes?.find(p=>p.seq===d.id);
    check(p?.applied&&p.expires>Date.now()&&(self||p.role!=="moderator")&&typeof d.accept==="boolean","Заявка уже рассмотрена или истекла.");
    const remaining={...h,passes:h.passes!.filter(x=>x!==p)};
    if(!d.accept)return record(remaining,{action:"reject",target:p.id,actor,object:p.seq});
    check(owner.contacts.some(c=>c.id===p.id&&c.devices.some(x=>x.id===p.device&&!x.revoked))&&
      !h.members.some(m=>m.id===p.id&&m.role!=="removed"),"Устройство недоступно или уже добавлено.");
    const members=h.members.filter(m=>m.id!==p.id);
    check(members.length<256);
    members.push({id:p.id,device:p.device,role:p.role,epoch:h.seq,chat:0,seen:0});
    return record({...remaining,members},{actor,action:"approve",target:p.id,role:p.role,object:p.seq});
  }
  check(d.kind==="review"&&(d.result==="dismiss"||d.result==="erase"));
  const r=h.reports?.find(x=>x.id===d.id&&x.state==="open");
  check(r&&(self||answerable(h,r)&&r.by!==actor),"Жалоба уже закрыта или недоступна.");
  const erase=d.result==="erase";
  if(erase&&!self)check(officer&&allows(rights(h,officer),"erase"));
  return record({...h,posts:erase?h.posts.filter(x=>x.id!==r.post):h.posts,
    reports:h.reports!.map(x=>x===r?{...x,state:d.result}:x)},{actor,action:erase?"uphold":"dismiss",object:r.post});
}
export function govern(h:Hosted,owner:ProfileView,action:GovernanceEdit):Hosted{
  check(h.group);
  const actor=owner.id;
  if(action.op==="guard"){
    check(typeof action.strict==="boolean");
    return record({...h,strict:action.strict},{actor,action:"guard"});
  }
  if(action.op==="decide")return decide(h,owner,actor,action.decision);
  const m=h.members.find(g=>g.id===action.peer.id&&g.device===action.peer.device);
  check(m?.role==="moderator","Сначала назначьте модератора.");
  checkPowers(action.allow);
  const changed={...m};
  if(action.allow.length)changed.office={revision:h.seq,allow:action.allow};
  else delete changed.office;
  return record({...h,members:h.members.map(g=>m===g?changed:g)},
    {actor,target:m.id,action:action.allow.length?"delegate":"revoke"});
}
export function receiveControl(h:Hosted,owner:ProfileView,actor:Member,e:Entry):Hosted{
  const c=e.control!,now=Date.now();
  checkControl(c);
  check(h.group&&e.policy===rights(h,actor).revision&&(!actor.pause||actor.pause.until<=now));
  if(c.kind==="report"){
    const post=h.posts.find(x=>x.id===c.id&&x.channel===e.channel);
    check(post?.sender&&post.sender!==actor.id);
    const list=h.reports??[],mine=list.filter(r=>r.by===actor.id);
    check(!mine.some(r=>r.post===post.id)&&mine.filter(r=>r.state==="open").length<5&&
      mine.filter(r=>r.id>now-3600000).length<10&&list.filter(r=>r.state==="open").length<64);
    const rows=[...list];
    if(rows.length===128)rows.splice(rows.findIndex(r=>r.state!=="open"),1);
    rows.push({id:h.seq,by:actor.id,post:c.id,reason:c.reason,state:"open"});
    return record({...h,reports:rows},{actor:actor.id,action:"report",object:c.id});
  }
  check(actor.office?.revision===c.revision&&actor.office.allow.includes(c.kind)&&actor.role==="moderator");
  if(c.kind!=="restrict")return decide(h,owner,actor.id,c);
  const post=h.posts.find(x=>x.id===c.id&&x.channel===e.channel);
  const m=h.members.find(g=>g.id===post?.sender);
  check(post&&m&&m.epoch<=post.id&&(m.role==="reader"||m.role==="writer")&&(!m.pause||m.pause.until<=now));
  const until=Math.min(h.seq,e.id)+c.minutes*60000;
  check(e.id<=now+30000&&until>now,"Срок ограничения уже истёк.");
  return record({...h,members:h.members.map(x=>m===x?{...x,pause:{revision:h.seq,until}}:x)},
    {actor:actor.id,action:"pause",target:m.id,until,object:post.id});
}

// Окна считаются по часам принимающего устройства. Повторы доставки уже
// отфильтрованы по номеру записи. Не передаём текст внешним классификаторам.
export function publication(e:Entry){
  return !e.control&&(!e.move||e.move.kind==="poll"||e.move.kind==="tasks"||e.move.kind==="topic"&&!e.move.id);
}
function normalized(s:string){return s.normalize("NFKC").toLowerCase().replace(/\s+/gu," ").trim();}
export function flood(strict:boolean,activity:number[],recent:{text:string;channel:number}[],entry:Entry){
  if(activity.length>=(strict?10:20))return true;
  if(entry.move)return false;
  const text=normalized(entry.text);
  return recent.filter(p=>p.channel===entry.channel&&normalized(p.text)===text).length>=(strict?1:2);
}
export function moderate(h:Hosted,m:Member,e:Entry,seq:number){
  const events=(m.activity??[]).filter(n=>seq-n<=10000);
  const recent=[];
  for(let i=h.posts.length-1;i>=0&&h.posts[i].id>=seq-30000;i--){
    const post=h.posts[i];
    if(post.sender===m.id)recent.push(post);
  }
  if(!flood(!!h.strict,events,recent,e)){
    m.activity=[...events,seq];
    return false;
  }
  m.pause={revision:seq,until:seq+300000};
  m.activity=[];
  return true;
}
