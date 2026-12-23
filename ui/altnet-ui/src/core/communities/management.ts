import {boundedText,fields,requireValue as check} from "../identity/accountCrypto";
import type {Move} from "./forum";
import type {Board,Entry,Hosted,Peer,Role} from "./rooms";

// Роль задаёт верхнюю границу. Право выдавать доступ всегда остаётся у владельца.
export const abilities={
  post:"Писать сообщения",poll:"Создавать опросы",vote:"Голосовать",tasks:"Создавать списки",
  tick:"Отмечать задачи",topics:"Управлять темами",erase:"Удалять сообщения",manage:"Управлять чужими карточками",
};
export type Ability=keyof typeof abilities;
export type MemberRole=Exclude<Role,"removed">;
export const ceilings:Record<MemberRole,Ability[]>={
  reader:["vote","tick"],writer:["post","poll","vote","tasks","tick"],
  moderator:Object.keys(abilities) as Ability[],
};
export const preset:Record<MemberRole,Ability[]>={...ceilings,reader:[]};
export type Rights={revision:number;allow:Ability[];until:number};
export type Policy=Partial<Record<MemberRole,{revision:number;allow:Ability[]}>>;
export type Pause={revision:number;until:number};
const actions={
  council:"Совет создан",motion:"Предложено решение",support:"Решение поддержано",oppose:"Голос против",
  withdraw:"Предложение отозвано",dissolve:"Совет распущен",councilRecover:"Управление восстановлено советом",
  create:"Группа создана",group:"Профиль группы обновлён",channel:"Канал создан",drop:"Канал удалён",rename:"Канал переименован",
  grant:"Доступ изменён",quit:"Участник вышел",policy:"Изменены права роли",pause:"Ограничение записи",resume:"Ограничение снято",
  erase:"Сообщение удалено",topic:"Тема создана или изменена",pin:"Закрепление изменено",lock:"Состояние темы изменено",
  delete:"Тема или карточка удалена",close:"Опрос завершён",issue:"Ссылка выпущена",cancel:"Ссылка отозвана",
  transfer:"Передано владение",shift:"Передано временное управление",return:"Управление возвращено",recover:"Группа восстановлена",
  delegate:"Назначены права администратора",revoke:"Права администратора отозваны",request:"Заявка на вступление",
  approve:"Заявка одобрена",reject:"Заявка отклонена",report:"Подана жалоба",dismiss:"Жалоба отклонена",uphold:"Жалоба принята",
  guard:"Изменена защита от спама",spam:"Ограничение за спам",claim:"Ссылка использована",denied:"Действие отклонено",
};
export const auditTitles=actions;
export type RecordLine={at:number;action:keyof typeof actions;actor:string;target?:string;role?:Role;until?:number;object?:number};
export type Pass=Peer&{review?:true;applied?:string;seq:number;expires:number;role:MemberRole;nonce:string};
export type Ticket={server?:true;review?:true;kind:"ticket";tag:string;seq:number;epoch:number;expires:number;role:MemberRole;nonce:string;name:string};
export type Admin=
 |{op:"policy";role:MemberRole;allow:Ability[]}
 |{op:"pause";peer:Peer;minutes:number}
 |{op:"issue";review?:true;peer:Peer;role:MemberRole;minutes:number;nonce:string}
 |{op:"cancel";seq:number}
 |{op:"renew"};
export const linkPrefix="alt://group/v1/",serverPrefix="alt://server/v1/";
export const lease=48*3600000;
const id=(s:string)=>typeof s==="string"&&/^[a-f0-9]{64}$/.test(s);
const positive=(n:number)=>Number.isSafeInteger(n)&&n>0;
const nonce=(s:string)=>typeof s==="string"&&/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(s);
const roleOk=(r:string)=>typeof r==="string"&&Object.hasOwn(ceilings,r);
export function checkTicket(t:Ticket){
  if("server" in t)check(t.server===true&&!t.review&&t.role!=="moderator");
  fields(t,["kind","tag","epoch","seq","nonce","expires","role","name",...("server" in t?["server"]:[]),...("review" in t?["review"]:[])]);
  if("review" in t)check(t.review===true);
  check(t.epoch===t.seq&&nonce(t.nonce)&&roleOk(t.role)&&positive(t.expires)&&t.expires>t.seq&&t.expires<=t.seq+7*86400000);
  boundedText(t.name,48,"Группа");
}
function checkAllow(a:Ability[],role:MemberRole){
  check(roleOk(role)&&Array.isArray(a)&&a.length<=ceilings[role].length&&new Set(a).size===a.length&&
    a.every(k=>ceilings[role].includes(k)),"Такие права недоступны для этой роли.");
}
export function checkRights(r:Rights,seq:number,role:MemberRole="moderator"){
  fields(r,["revision","allow","until"]);
  checkAllow(r.allow,role);
  check(positive(r.revision)&&r.revision<=seq&&(r.until===0||positive(r.until)));
}
export function rights(h:Hosted,m:Hosted["members"][number]):Rights{
  const role=m.role;
  check(role!=="removed");
  const rule=h.policy?.[role];
  return {revision:Math.max(rule?.revision??1,m.pause?.revision??1),allow:rule?.allow??preset[role],until:m.pause?.until??0};
}
export function allows(r:Rights|undefined,k:Ability,now=Date.now()){
  return !!r&&r.until<=now&&r.allow.includes(k);
}
export function canConnect(b:Board){
  return b.role==="moderator"||b.role==="writer"||b.role==="reader"&&(!!b.portal||!!b.group&&!!b.access);
}
export function permitted(r:Rights,e:Pick<Entry,"move"|"policy">,mine=false,now=Date.now()){
  if((e.policy??1)!==r.revision||r.until>now)return false;
  const m=e.move;
  if(!m)return r.allow.includes("post");
  if(m.kind==="topic"||m.kind==="pin"||m.kind==="lock")return r.allow.includes("topics");
  if(m.kind==="delete"||m.kind==="item"||m.kind==="close")return mine||r.allow.includes("manage");
  return r.allow.includes(m.kind);
}
export function record(h:Hosted,line:Omit<RecordLine,"at">):Hosted{
  // При потоке запрещённых команд журнал остаётся полезным. Приём
  // и отклонение каждой операции выполняются независимо от записи в журнал.
  if(line.action==="denied"&&h.log?.some(r=>r.action==="denied"&&r.actor===line.actor&&h.seq-r.at<60000))return h;
  return h.group?{...h,log:[...(h.log??[]).slice(-199),{at:h.seq,...line}]}:h;
}
export function moderation(m:Move){
  if(m.kind==="topic"||m.kind==="lock"||m.kind==="pin"||m.kind==="erase"||m.kind==="delete"||m.kind==="close")
    return {action:m.kind,object:m.id};
}
export function checkManagement(h:Hosted){
  if(!h.group){
    check(!h.policy&&!h.log&&h.members.every(m=>!m.pause));
    if(!h.passes)return;
    check(h.server&&Array.isArray(h.passes)&&h.passes.every(x=>!x.review&&!x.applied&&x.role!=="moderator"));
  }
  if(h.policy){
    for(const [role,r] of Object.entries(h.policy)){
      check(roleOk(role));fields(r,["revision","allow"]);
      check(positive(r.revision)&&r.revision<=h.seq);checkAllow(r.allow,role as MemberRole);
    }
  }
  for(const m of h.members)if(m.pause){
    fields(m.pause,["revision","until"]);
    check(m.role!=="removed"&&positive(m.pause.revision)&&m.pause.revision<=h.seq&&
      (m.pause.until===0||positive(m.pause.until)&&m.pause.until<=m.pause.revision+30*86400000));
  }
  if(h.passes){
    check(Array.isArray(h.passes)&&h.passes.length<=32&&new Set(h.passes.map(t=>t.id)).size===h.passes.length);
    for(const t of h.passes){
      fields(t,["id","device","seq","nonce","expires","role",...("review" in t?["review"]:[]),...("applied" in t?["applied"]:[])]);
      if("review" in t)check(t.review===true);
      if("applied" in t){check(t.review);boundedText(t.applied,32,"Позывной");}
      check(id(t.id)&&id(t.device)&&nonce(t.nonce)&&roleOk(t.role)&&positive(t.seq)&&t.seq<=h.seq&&
        positive(t.expires)&&t.expires>t.seq&&t.expires<=t.seq+7*86400000);
    }
  }
  if(h.log){
    check(Array.isArray(h.log)&&h.log.length<=200);
    for(const l of h.log){
      fields(l,["at","actor","action",...["object","target","until","role"].filter(k=>Object.hasOwn(l,k))]);
      check(id(l.actor)&&positive(l.at)&&l.at<=h.seq&&Object.hasOwn(actions,l.action)&&
        (!("object" in l)||l.object===0||positive(l.object!))&&(!("target" in l)||id(l.target!))&&
        (!("until" in l)||positive(l.until!))&&(!("role" in l)||roleOk(l.role!)||l.role==="removed"));
    }
  }
}
export function administer(h:Hosted,actor:string,a:Admin):Hosted{
  check(h.group||h.server&&(a.op==="issue"&&!a.review&&a.role!=="moderator"||a.op==="cancel"||a.op==="renew"));
  const seq=h.seq;
  if(a.op==="renew")return h;
  if(a.op==="policy"){
    checkAllow(a.allow,a.role);
    return record({...h,policy:{...h.policy,[a.role]:{revision:seq,allow:a.allow}}},{actor,action:a.op,role:a.role});
  }
  if(a.op==="pause"){
    const m=h.members.find(x=>x.id===a.peer.id&&x.device===a.peer.device);
    check(m&&m.role!=="removed"&&Number.isInteger(a.minutes)&&a.minutes>=0&&a.minutes<=43200,"Проверьте участника и срок.");
    const until=a.minutes?seq+a.minutes*60000:0;
    return record({...h,members:h.members.map(x=>x===m?{...m,pause:{revision:seq,until}}:x)},
      {actor,target:m.id,action:until?"pause":"resume",...(until?{until}:{})});
  }
  const open=(h.passes??[]).filter(t=>t.expires>Date.now());
  if(a.op==="cancel"){
    const old=open.find(t=>t.seq===a.seq);
    check(old,"Ссылка больше не действует.");
    return record({...h,passes:open.filter(t=>t!==old)},{actor,action:a.op,target:old.id});
  }
  check(!h.members.some(m=>m.id===a.peer.id&&m.role!=="removed"),"У участника уже есть доступ.");
  check(Number.isInteger(a.minutes)&&a.minutes>=5&&a.minutes<=10080&&nonce(a.nonce)&&roleOk(a.role));
  const pass:Pass={...(a.review?{review:true}:{}),id:a.peer.id,device:a.peer.device,seq,role:a.role,expires:seq+a.minutes*60000,nonce:a.nonce};
  return record({...h,passes:[...open.filter(t=>t.id!==pass.id),pass]},
    {actor,target:pass.id,action:"issue",role:pass.role,until:pass.expires});
}
export function ticket(h:Hosted,p:Pass,serverName?:string):Ticket{
  check((h.group||h.server&&serverName)&&p.expires>Date.now()&&h.passes?.some(x=>x.seq===p.seq&&x.nonce===p.nonce));
  return {kind:"ticket",...(p.review?{review:true}:{}),seq:p.seq,epoch:p.seq,nonce:p.nonce,expires:p.expires,tag:h.tag,role:p.role,name:h.group?.name??serverName!,...(h.server?{server:true as const}:{})};
}
