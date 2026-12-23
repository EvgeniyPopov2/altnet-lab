import {collectCopy,dropCopy} from "./groupArchive";
import {enrollGroup,joined} from "./groups";
import {councilCommand,checkPanel,verifyElection,type CouncilAction,type Ballot,type Proof} from "./council";
import {base64url} from "jose";
import {binaryString,bytes,digest,fields,open,random,readUnverified,requireValue as check,seal,sign,verify,type SecretKey} from "../identity/accountCrypto";
import type {Profile} from "../identity/accountRoster";
import type {ProfileView} from "../identity/accountService";
import {active,boardFrom,checkEntries,checkedStore,emptyRooms,hasRoom,hosted,mergeLetter,samePeer,streamFor,
  type Board,type Entry,type Edit,type Hosted,type Peer,type Store} from "./rooms";
import {record} from "./management";

const AUTH="altnet-group-succession-v1+jws",SAVE="altnet-group-reserve-v1+jws",BOX="altnet-group-reserve-v1+jwe";
export const modes={council:"Восстановление советом",shift:"Передать на время",transfer:"Передать навсегда",return:"Вернуть владельцу",recover:"Восстановить"};
export type Mode=keyof typeof modes;
export type Retired=Peer&{tag:string;pending?:Entry[];resumed?:true};
type Grant={witness?:Proof;profile:Profile;tag:string;from:Peer;to:Peer;mode:Mode;seq:number;nonce:string;prev:string;hash:string};
export type GroupAction=CouncilAction
  | {op:"handoff";tag:string;target:Peer;mode:"shift"|"transfer"|"return";version:number}
  | {op:"exportGroup";tag:string}
  | {op:"takeGroup";tag:string;peer:Peer;file?:string}
  | {op:"saveGroup";tag:string}
  | {op:"recoverGroup";code:string;file:string};
export type Outcome={ballot?:Ballot;recipient?:Peer;state:Store;file?:string;code?:string;selected?:string};
const pair=(p:Peer)=>({id:p.id,device:p.device});
const deviceOf=(o:ProfileView)=>({id:o.id,device:o.deviceId});
const hex=(s:string)=>typeof s==="string"&&/^[a-f0-9]{64}$/.test(s);
const valid=(p:Peer)=>hex(p.id)&&hex(p.device);
const live=(o:ProfileView,p:Peer)=>o.contacts.find(c=>active(c,p));
const tagOk=(s:string)=>typeof s==="string"&&/^c[a-f0-9]{15}$/.test(s);
export function checkRetired(s:Store){
  if(!("retired" in s))return;
  check(Array.isArray(s.retired)&&s.retired.length<=1024);
  for(const p of s.retired){
    fields(p,["id","device","tag",...("pending" in p?["pending"]:[]),...("resumed" in p?["resumed"]:[])]);
    if("pending" in p){check(p.pending);checkEntries(p.pending,128);}
    if("resumed" in p)check(p.pending&&p.resumed===true);
    check(valid(p)&&tagOk(p.tag));
  }
}
export function retired(s:Store,tag:string,p:Peer){
  return s.retired?.some(x=>!x.resumed&&x.tag===tag&&samePeer(x,p));
}
function resumeSource(s:Store,tag:string,p:Peer){
  return (s.retired??[]).flatMap(x=>x.tag!==tag||!samePeer(x,p)?[x]:x.pending?[{...x,resumed:true as const}]:[]);
}
// Только разбор структуры. Перед сменой управления обязательно проверяем подпись.
export function grant(token:string){
  check(typeof token==="string"&&token.length<=3900);
  const a=readUnverified(token) as Grant;
  fields(a,["profile","tag","from","to","mode","seq","nonce","prev","hash",...(a.mode==="council"?["witness"]:[])]);
  fields(a.from,["id","device"]);fields(a.to,["id","device"]);
  check(valid(a.from)&&valid(a.to)&&a.from.device!==a.to.device&&tagOk(a.tag)&&
    (a.profile==="fast"||a.profile==="anon")&&typeof a.mode==="string"&&Object.hasOwn(modes,a.mode)&&
    (a.mode==="recover")===(a.from.id===a.to.id)&&Number.isSafeInteger(a.seq)&&a.seq>0&&hex(a.hash));
  binaryString(a.nonce,16);if(a.prev!=="")binaryString(a.prev,16);
  return a;
}
export const signGrant=(a:Grant,k:SecretKey)=>sign(AUTH,a,k);
const prior=(h:{authority?:string})=>h.authority?grant(h.authority):undefined;
export function checkAuthority(h:Hosted|Board){
  if("authority" in h){const a=grant(h.authority!);check(h.group&&a.tag===h.tag&&a.seq<=h.seq);}
  if("outgoing" in h){const a=grant(h.outgoing!);check(h.group&&a.tag===h.tag&&a.seq===h.seq&&a.mode!=="recover");}
  if("offer" in h){
    check(h.group&&h.role==="moderator"&&typeof h.offer==="string"&&bytes(h.offer).length<=15500);
    const a=grant(unpackOffer(h.offer).proof);check(a.tag===h.tag&&a.seq===h.seq);
  }
}
function unpackOffer(value:string){
  const payload=JSON.parse(value) as {proof:string;room?:Hosted};
  fields(payload,["proof",...("room" in payload?["room"]:[])]);
  return payload;
}
export function canAct(h:Hosted,action:Edit){
  check(!h.outgoing,"Управление уже передано. Сохраните комплект для повторной отправки.");
  const a=prior(h);
  if(a?.mode==="shift"){
    check(action.op!=="disband"&&(!("peer" in action)||action.peer.id!==a.from.id),
      "Временный управляющий не может удалить группу или изменить доступ владельца.");
  }
}

// Выделяем сведения одной группы. Секреты, ссылки, обращения, журнал, персональные
// голоса и черновики владельца никогда не экспортируются другому профилю.
export function project(h:Hosted,a:Pick<Grant,"to"|"from"|"seq"|"mode">):Hosted{
  const {to,from,seq,mode}=a;
  const members:Hosted["members"]=h.members.filter(m=>m.role!=="removed"&&m.id!==to.id).map(m=>({
    ...pair(m),role:m.role,seen:0,chat:0,epoch:m.epoch,...(m.pause?{pause:m.pause}:{})}));
  if(mode==="shift"||mode==="return")members.push({...pair(from),role:"moderator",epoch:seq,seen:0,chat:0});
  const room:Hosted={tag:h.tag,seq,group:h.group,channels:h.channels,members,
    posts:h.posts.map(({id,author,channel,text,sender,topic})=>({id,author,channel,text,
      ...(topic?{topic}:{}),...(sender===to.id?{self:true as const}:sender&&members.some(m=>m.id===sender)?{sender}:{})})),
    ...(h.strict?{strict:true}:{}),...(h.policy?{policy:h.policy}:{})};
  if(h.forum&&h.book){
    const cards=h.book;
    const owner=(id:number)=>cards.find(r=>r.id===id)!.by===to.id;
    room.forum={topics:h.forum.topics,
      polls:h.forum.polls.map(p=>({...p,closed:true,own:owner(p.id),self:false,mine:[]})),
      lists:h.forum.lists.map(l=>({...l,own:owner(l.id),self:false}))};
    room.book=cards.map(r=>({id:r.id,by:r.by,last:r.by,votes:[],
      ...(h.forum!.polls.some(p=>p.id===r.id)?{sealed:true as const}:{})}));
  }
  return room;
}
function packageFor(h:Hosted){
  const proof=h.outgoing!,a=grant(proof);
  return JSON.stringify({proof,room:project(h,a)});
}
export function transferFields(h:Hosted,peer:Peer){
  const a=prior(h),g=h.members.find(m=>samePeer(m,peer));
  const result:{authority?:string;offer?:string}={};
  if(!g||g.role==="removed")return result;
  if(a)result.authority=h.authority;
  if(h.outgoing){
    if(!samePeer(grant(h.outgoing).to,peer))return result;
    const body=packageFor(h);
    result.offer=bytes(body).length<=14500?body:JSON.stringify({proof:h.outgoing});
  }
  return result;
}
function inspect(h:Hosted){
  check(h.group&&!h.outgoing);
  checkedStore({...emptyRooms(),hosted:[h]});
  return h;
}
export function detach(s:Store,tag:string,p:Peer){
  const pending=streamFor(s,tag,p,false)?.pending;
  const texts=pending?.filter(e=>!e.move&&!e.control);
  const old=retired(s,tag,p)?s.retired!:[...s.retired??[],{tag,...pair(p),...(texts?.length?{pending:texts}:{})}];
  return {...s,copies:dropCopy(s,tag,p),retired:old,endorsements:(s.endorsements??[]).filter(r=>r.tag!==tag||!samePeer(r.root,p)),
    inbox:s.inbox.filter(l=>l.packet.tag!==tag||!samePeer(l,p)),
    streams:(s.streams??[]).filter(l=>l.tag!==tag||l.host||!samePeer(l,p)),
    keepers:(s.keepers??[]).filter(k=>k.tag!==tag||!samePeer(k.root,p)),
    enroll:(s.enroll??[]).filter(e=>e.tag!==tag||!samePeer(e,p))};
}
async function authenticate(proof:string,profile:Profile,owner:ProfileView,src:Peer,target:Peer){
  const a=grant(proof);
  check(a.profile===profile&&samePeer(a.from,src)&&samePeer(a.to,target));
  const signer=a.mode==="recover"||a.mode==="council"?target:src;
  const c=live(owner,signer),key=c?.devices.find(d=>!d.revoked&&d.id===signer.device)?.key;
  check(key&&c?.devices.find(d=>!d.revoked)?.id===signer.device,"Нужна проверенная карточка основного устройства.");
  if(a.mode==="recover")check(c?.devices.some(d=>d.id===src.device&&d.revoked));
  await verify(AUTH,proof,key);
  return a;
}
function follows(previous:string|undefined,a:Grant){
  const old=previous?grant(previous):undefined;
  check((old?.nonce??"")===a.prev&&(!old||old.seq<a.seq),"Нарушена последовательность смены управления.");
  if(old?.mode==="shift")check(a.mode==="return"&&samePeer(old.from,a.to));
  else check(a.mode!=="return");
}

// Вызывается только после проверки подписи адресного конверта. Обновление
// контакта или совпадение названий сами по себе не передают полномочия.
export async function receiveBoard(s:Store,profile:Profile,o:ProfileView,src:Peer,b:Board){
  const result=await acceptBoard(s,profile,o,src,b);
  if(result===s||!b.group||boardFrom(result,b.tag,src)!==b)return result;
  return checkedStore(await collectCopy(result,src,b));
}
async function acceptBoard(s:Store,profile:Profile,o:ProfileView,src:Peer,b:Board){
  const put=(st:Store)=>mergeLetter(st,{...pair(src),packet:b});
  if(!b.group)return put(s);
  const existing=boardFrom(s,b.tag,src);
  if(existing&&existing.seq>=b.seq)return s;
  await checkPanel(o,profile,src,b,existing);
  const home=hosted(s,b.tag);
  if(home.group){
    if(!home.outgoing)return s;
    const sent=grant(home.outgoing);
    if(!samePeer(src,sent.to))return s;
    if(sent.mode==="shift"){
      // Принимаем только возврат, связанный с нашей собственной выдачей.
      if(b.authority!==home.outgoing||!b.offer)return s;
      const offer=unpackOffer(b.offer);
      const back=await authenticate(offer.proof,profile,o,src,deviceOf(o));
      follows(home.outgoing,back);
      return put({...s,retired:resumeSource(s,b.tag,src)});
    }
    // Квитанция от нового управляющего разрешает снова вступить в группу
    // прежнему владельцу. Без совпадения решения архив остаётся закрытым.
    if(b.authority!==home.outgoing||b.role==="removed")return s;
    const next=put({...s,hosted:s.hosted.filter(x=>x!==home),
      streams:(s.streams??[]).filter(x=>!x.host||x.tag!==b.tag),
      retired:resumeSource(s,b.tag,src)});
    check(boardFrom(next,b.tag,src)===b);
    return next;
  }
  const old=boardFrom(s,b.tag,src);
  if(old){
    if(old.role!=="removed"&&old.authority!==b.authority&&b.role!=="removed"){
      // Участник мог пропустить весь срок смены. Здесь канал уже подписан
      // тем же владельцем. Дополнительно проверяем решение его сменщика.
      if(!b.authority)return s;
      const back=grant(b.authority);
      if(back.mode!=="return"||back.seq<=old.seq||back.tag!==b.tag||prior(old)?.mode==="shift")return s;
      await authenticate(b.authority,profile,o,back.from,src);
    }
    return put(s);
  }
  if(!b.authority)return put(s);
  const a=grant(b.authority);
  check(a.tag===b.tag&&a.profile===profile&&samePeer(a.to,src));
  const before=boardFrom(s,b.tag,a.from);
  if(!before?.group||before.role==="removed"&&!before.council){
    // Для нового участника это обычное приглашение. Оно не может вытеснить
    // сохранённую группу с тем же коротким номером.
    if(s.inbox.some(l=>l.packet.kind==="board"&&l.packet.group&&l.packet.tag===b.tag))return s;
    return put(s);
  }
  await authenticate(b.authority,profile,o,a.from,src);
  let resume=false;
  if(a.mode==="council"){
    check(a.witness&&before.council&&before.role!=="removed");
    const checkpoint=await verifyElection(o,profile,a.from,src,before,a.witness,a.seq);
    resume=!!checkpoint&&b.epoch===before.epoch&&b.role===before.role&&
      !!joined(s,a.from,b.tag,b.epoch);
  }else check(!before.council,"Требуется подтверждение совета.");
  follows(before.authority,a);
  check(a.seq>before.seq&&b.seq>=a.seq&&b.role!=="removed","Устаревшая передача группы.");
  // Прежняя очередь не адресована новому устройству. Сохраняем локальный
  // черновик, не переносим согласие на автодоставку.
  const next=detach(s,b.tag,a.from);
  next.retired=resumeSource(next,b.tag,src);
  const result=put(next);
  check(boardFrom(result,b.tag,src)===b,"Не удалось сменить управляющего.");
  return resume?enrollGroup(result,src,b.tag,b.epoch,true):result;
}

export type FileBox=(peer:Peer,send:boolean,value:string)=>Promise<string>;
const FILE="ALT-GROUP1.",BACKUP="ALT-GROUP-BACKUP1.",CODE="ALT-G1-";
export async function changeOwner(s:Store,profile:Profile,o:ProfileView,cmd:GroupAction,secret:SecretKey,box:FileBox):Promise<Outcome>{
  const self=deviceOf(o);
  check(o.primary&&o.devices.some(d=>d.id===self.device&&!d.revoked&&d.key===secret.x),"Нужен основной профиль.");
  if(cmd.op==="archive"||cmd.op==="council"||cmd.op==="voteCouncil"||cmd.op==="motion"||cmd.op==="elect")return councilCommand(s,profile,o,cmd,secret,box);
  if(cmd.op==="recoverGroup"){
    check(cmd.file.startsWith(BACKUP)&&cmd.file.length<=6300000&&cmd.code.startsWith(CODE));
    const key=cmd.code.slice(CODE.length);binaryString(key,32);
    const raw=base64url.decode(key);
    let signed:string;
    try{signed=await open(BOX,cmd.file.slice(BACKUP.length),raw);}finally{raw.fill(0);}
    const doc=readUnverified(signed) as {profile:Profile;owner:Peer;room:Hosted};
    fields(doc,["profile","owner","room"]);fields(doc.owner,["id","device"]);
    const prev=o.devices.find(d=>d.id===doc.owner.device&&d.revoked);
    check(prev&&doc.profile===profile&&doc.owner.id===o.id,"Сначала восстановите тот же профиль и отзовите прежнее устройство.");
    await verify(SAVE,signed,prev.key);
    const h=inspect(doc.room),tag=h.tag;
    check(!h.council&&prior(h)?.mode!=="shift"&&!hasRoom(o,tag)&&!s.hosted.some(x=>x.tag===tag)&&
      !s.retired?.some(x=>x.tag===tag)&&!s.inbox.some(l=>l.packet.tag===tag),"Эта группа уже существует или была передана.");
    const seq=Math.max(Date.now(),h.seq+1),a:Grant={profile,from:doc.owner,to:self,tag,mode:"recover",nonce:random(16),
      prev:prior(h)?.nonce??"",hash:await digest(JSON.stringify(h)),seq};
    const authority=await sign(AUTH,a,secret);
    const restored={...h,seq,authority,passes:[],members:h.members.map((m,i)=>{
      const row={...m};delete row.office;delete row.mesh;delete row.lastPulse;delete row.declined;
      return {...row,seen:0,epoch:seq-i,...(row.role!=="removed"?{chat:0}:{})};
    })};
    delete restored.cinema;
    const updated=record(restored,{action:"recover",actor:o.id});
    return {state:checkedStore({...s,hosted:[...s.hosted,updated]}),selected:tag};
  }
  const tag=cmd.tag,h=hosted(s,tag);
  if(cmd.op==="saveGroup"){
    check(h.group&&!h.council&&!h.outgoing&&prior(h)?.mode!=="shift","Резерв создаёт действующий владелец.");
    const code=random(),key=base64url.decode(code);
    try{
      const payload=await sign(SAVE,{profile,owner:self,room:h},secret);
      return {state:s,file:BACKUP+await seal(BOX,payload,key),code:CODE+code};
    }finally{key.fill(0);}
  }
  if(cmd.op==="takeGroup"){
    const src=cmd.peer,b=boardFrom(s,tag,src);
    check(valid(src)&&live(o,src)&&src.id!==o.id&&!hasRoom(o,tag)&&(!retired(s,tag,src)||h.outgoing));
    let payload;
    if(cmd.file){
      check(cmd.file.startsWith(FILE)&&cmd.file.length<=6300000);
      payload=unpackOffer(await box(src,false,cmd.file.slice(FILE.length)));
    }else{
      check(b?.offer,"Нужен полный комплект от владельца.");payload=unpackOffer(b.offer);
    }
    const {proof,room}=payload;
    const a=await authenticate(proof,profile,o,src,self);
    check(a.tag===tag&&a.mode!=="recover"&&a.mode!=="council"&&!b?.council&&room&&!room.council&&room.tag===tag&&room.seq===a.seq&&
      a.hash===await digest(JSON.stringify(room)),"Нужен исходный полный комплект для этой группы.");
    inspect(room);
    check(!room.authority&&!room.reports&&!room.log&&!room.passes&&!room.cinema&&
      !room.members.some(m=>m.id===o.id||m.mesh||m.office||m.role==="removed")&&
      !room.book?.some(r=>r.votes.length)&&!room.forum?.polls.some(p=>!p.closed||p.mine.length));
    if(a.mode==="return"){
      check(h.outgoing&&samePeer(grant(h.outgoing).to,src)&&grant(h.outgoing).mode==="shift");
      follows(h.outgoing,a);
    }else{
      check(!h.group&&b?.role==="moderator"&&b.group&&a.seq>=b.seq&&
        s.enroll?.some(x=>x.tag===tag&&samePeer(x,src)&&x.joined&&x.epoch===b.epoch),
        "Нужно действующее приглашение модератора на этом устройстве.");
      follows(b.authority,a);
    }
    // Оставшиеся неподтверждённые записи остаются в личных черновиках.
    const next=detach(s,tag,src);
    // При возврате локальная история модерации владельца остаётся у него.
    const history=a.mode==="return"?{log:h.log??[],reports:h.reports??[]}:{};
    const installed=record({...room,...history,seq:Math.max(room.seq,Date.now()),authority:proof},{action:a.mode,actor:src.id,target:o.id});
    if(a.mode==="shift")check(room.members.some(m=>samePeer(m,src)&&m.role==="moderator"));
    next.hosted=[...next.hosted.filter(x=>x.tag!==tag),installed];
    return {state:checkedStore(next),selected:tag};
  }
  if(cmd.op==="exportGroup"){
    check(h.outgoing);
    return {state:s,file:FILE+await box(grant(h.outgoing).to,true,packageFor(h))};
  }
  check(!h.council,"Сначала распустите совет с двумя подписями.");
  const target=pair(cmd.target),mode=cmd.mode,old=prior(h);
  check(h.group&&!h.outgoing&&cmd.version===h.seq,"Состав группы изменился. Проверьте получателя ещё раз.");
  const m=h.members.find(x=>samePeer(x,target));
  // В подписанном списке устройства добавляются в конец. Смена основного
  // через восстановление отзывает все прежние устройства.
  check(m?.role==="moderator"&&live(o,target)?.devices.find(d=>!d.revoked)?.id===target.device&&target.id!==o.id&&(!m.pause||m.pause.until<=Date.now()),
    "Выберите основное устройство модератора без ограничения записи.");
  check(old?.mode==="shift"?mode==="return"&&samePeer(old.from,target):mode==="shift"||mode==="transfer",
    "Временный управляющий может только вернуть группу.");
  check(!h.reports?.some(r=>r.state==="open")&&!h.passes?.some(p=>p.applied&&p.expires>Date.now()),
    "Сначала разберите открытые жалобы и заявки.");
  const seq=Math.max(Date.now(),h.seq+1);
  const plan={from:self,to:target,mode,seq};
  const room=inspect(project(h,plan));
  check(bytes(JSON.stringify(room)).length<=2900000,"Группа слишком велика для защищённого файла.");
  const proof=await sign(AUTH,{...plan,profile,tag,prev:old?.nonce??"",nonce:random(16),hash:await digest(JSON.stringify(room))},secret);
  // Сначала блокируем старую роль в локальной транзакции. Тот же адресный
  // комплект можно выпустить повторно, не назначая второго преемника.
  const frozen=record({...h,seq,outgoing:proof,passes:[]},{actor:o.id,action:mode,target:target.id});
  return {state:checkedStore({...s,hosted:s.hosted.map(g=>g===h?frozen:g),
    streams:(s.streams??[]).filter(x=>!x.host||x.tag!==tag||samePeer(x,target))})};
}
