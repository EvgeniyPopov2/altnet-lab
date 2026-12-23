import {binaryString,digest,fields,fingerprint,random,readUnverified,requireValue as check,sign,verify,type SecretKey} from "../identity/accountCrypto";
import type {Profile,ProfileView} from "../identity/accountService";
import {checkGroup} from "./forum";
import {checkPowers} from "./governance";
import {checkRights,lease,record} from "./management";
import {active,applyEdit,boardFrom,checkedStore,hasRoom,hosted,roles,samePeer,type Board,type Edit,type Hosted,type Peer,type Store} from "./rooms";
import {joined} from "./groups";
import {checkUnlock,makeArchive,replica,restoreArchive} from "./groupArchive";
import {detach,grant,signGrant,type FileBox,type Outcome} from "./succession";

// Устав закрепляется первым подписанным конвертом владельца. Адреса и
// карточки совета не входят в общую ленту. Первое место — преемник.
type Charter={salt:string;start:number;seats:string[];heir:string};
type Decision=Extract<Edit,{op:"policy"|"delegate"|"guard"|"drop"|"group"|"grant"}>|{op:"release"};
export type Motion={id:string;start:number;edit:Decision};
export type Proof={key:string;token:string};
type Pending={motion:Motion;votes:Proof[]};
type Seat={index:number;target:Peer;motion?:Motion};
export type Release={id:string;start:number;at:number;votes:Proof[]};
export type Council={charter:Charter;members:Peer[];pending?:Pending};
export type Panel={charter:Charter;seat?:Seat};
export type Ballot={unlock?:string;kind:"ballot";tag:string;seq:number;epoch:number;proof:Proof};
type Vote={checkpoint?:string;saved?:number;scope:string;decision:string;at:number;yes:boolean};
type Endorsement={unlock?:string;tag:string;root:Peer;proof:Proof};
export type CouncilAction=
  |{op:"council";tag:string;version:number;members:Peer[]}
  |{op:"motion";tag:string;version:number;action:"release"|"cancel"|"apply"}
  |{op:"voteCouncil";tag:string;root:Peer;version:number;decision:string;yes:boolean}
  |{op:"archive";tag:string;version:number}
  |{op:"elect";file?:string;tag:string;root:Peer;version:number};
const TYPE="altnet-group-council-v1+jws";
export const voteLife=86400000;
const positive=(n:number)=>Number.isSafeInteger(n)&&n>0;
const hex=(s:string)=>typeof s==="string"&&/^[a-f0-9]{64}$/.test(s);
const own=(o:ProfileView)=>({id:o.id,device:o.deviceId});
const plain=(p:Peer)=>({id:p.id,device:p.device});
const stable=(c:Charter)=>JSON.stringify([c.salt,c.start,c.seats,c.heir]);
const seatHash=(salt:string,device:string)=>digest(salt+"|"+device);
const targetHash=(salt:string,p:Peer)=>digest(salt+"|"+p.id+"|"+p.device);
const scope=(profile:Profile,tag:string,root:Peer,c:Charter)=>digest(JSON.stringify([profile,tag,root.id,root.device,stable(c)]));
const decision=(m?:Motion)=>m?digest(JSON.stringify([m.id,m.start,m.edit])):"elect";
const absent=(b:Board)=>b.seq+lease;
function peer(p:Peer){fields(p,["id","device"]);check(hex(p.id)&&hex(p.device));}
function distinct(m:Peer[]){
  check(Array.isArray(m)&&[2,3].includes(m.length));
  m.forEach(peer);
  check(new Set(m.map(x=>x.id)).size===m.length&&new Set(m.map(x=>x.device)).size===m.length,"Выберите разных администраторов.");
}
function primary(o:ProfileView,p:Peer){
  const key=(p.id===o.id?o:o.contacts.find(c=>active(c,p)))?.devices.find(d=>!d.revoked);
  check(key?.id===p.device,"Нужна актуальная проверенная карточка основного устройства.");
  return key.key;
}
function checkMotion(m:Motion,seq:number){
  fields(m,["id","start","edit"]);binaryString(m.id,16);
  check(positive(m.start)&&m.start<=seq);
  const a=m.edit;
  if(a.op==="release")fields(a,["op"]);
  else if(a.op==="guard"){fields(a,["op","strict"]);check(typeof a.strict==="boolean");}
  else if(a.op==="group"){fields(a,["op","group","create"]);check(a.create===false);checkGroup(a.group);}
  else if(a.op==="drop"){fields(a,["op","channel"]);check(positive(a.channel)&&a.channel!==1);}
  else if(a.op==="policy"){
    fields(a,["op","role","allow"]);checkRights({revision:1,until:0,allow:a.allow},seq,a.role);
  }else if(a.op==="delegate"){fields(a,["op","peer","allow"]);peer(a.peer);checkPowers(a.allow);}
  else{
    check(a.op==="grant");fields(a,["op","peer","role","mesh"]);peer(a.peer);
    check(typeof a.role==="string"&&Object.hasOwn(roles,a.role)&&typeof a.mesh==="boolean");
  }
}
function unpack(p:Proof){
  fields(p,["key","token"]);binaryString(p.key,32);check(typeof p.token==="string"&&p.token.length<850);
  const v=readUnverified(p.token) as Vote;
  fields(v,["scope","decision","yes","at",...("checkpoint" in v?["checkpoint","saved"]:[])]);
  if("checkpoint" in v)check(v.decision==="elect"&&hex(v.checkpoint!)&&positive(v.saved!)&&v.saved!+lease<=v.at);
  check(hex(v.scope)&&(hex(v.decision)||v.decision==="elect")&&typeof v.yes==="boolean"&&positive(v.at));
  return v;
}
function checkProofs(ps:Proof[],cap:number){
  check(Array.isArray(ps)&&ps.length<=cap&&new Set(ps.map(p=>p.key)).size===ps.length);
  ps.forEach(unpack);
}
function extraKey(p:Ballot|Endorsement){
  const v=unpack(p.proof);
  check(("unlock" in p)===!!v.checkpoint);
  if(!v.checkpoint)return [];
  checkUnlock(p.unlock!);return ["unlock"];
}
export function checkBallot(p:Ballot){
  fields(p,["kind","tag","seq","epoch","proof",...extraKey(p)]);check(positive(p.seq)&&positive(p.epoch)&&p.seq===unpack(p.proof).at);
}
export function checkEndorsements(rows?:Endorsement[]){
  if(rows===undefined)return;
  check(Array.isArray(rows)&&rows.length<=512);
  for(const r of rows){
    fields(r,["tag","root","proof",...extraKey(r)]);peer(r.root);
    check(typeof r.tag==="string"&&/^c[a-f0-9]{15}$/.test(r.tag)&&unpack(r.proof).decision==="elect");
  }
}
export type Endorsements=Endorsement[];
export function checkCouncil(g:Hosted|Board){
  if("release" in g){
    const r=g.release!;check(g.group&&r&&positive(r.at)&&r.at<=g.seq&&positive(r.start)&&r.start<=r.at);
    fields(r,["id","start","at","votes"]);binaryString(r.id,16);checkProofs(r.votes,2);check(r.votes.length===2);
  }
  if(!("council" in g))return;
  check(g.group&&g.council);
  const c=g.council.charter;
  fields(c,["salt","start","seats","heir"]);binaryString(c.salt,16);
  check(positive(c.start)&&c.start<=g.seq&&hex(c.heir)&&Array.isArray(c.seats)&&[2,3].includes(c.seats.length)&&
    c.seats.every(hex)&&new Set(c.seats).size===c.seats.length);
  if("members" in g){
    const d=g.council;
    fields(d,["members","charter",...("pending" in d?["pending"]:[])]);
    distinct(d.members);check(!g.outgoing&&d.members.length===c.seats.length);
    if(d.pending){
      fields(d.pending,["motion","votes"]);checkMotion(d.pending.motion,g.seq);checkProofs(d.pending.votes,d.members.length);
    }
  }else{
    const d=g.council;
    fields(d,["charter",...("seat" in d?["seat"]:[])]);
    if("seat" in d){
      const x=d.seat!;check(x&&g.role==="moderator"&&!g.offer&&Number.isInteger(x.index)&&x.index>=0&&x.index<c.seats.length);
      fields(x,["target","index",...("motion" in x?["motion"]:[])]);peer(x.target);
      if("motion" in x)checkMotion(x.motion!,g.seq);
    }
  }
}
export function panelFor(h:Hosted,p:Peer){
  const d=h.council,index=d?.members.findIndex(m=>samePeer(m,p))??-1;
  const seat=d&&index>=0&&h.members.some(m=>samePeer(m,p)&&m.role==="moderator")?
    {index,target:d.members[0],...(d.pending?{motion:d.pending.motion}:{})}:undefined;
  return {...(d?{council:{charter:d.charter,...(seat?{seat}:{})}}:{}),...(h.release?{release:h.release}:{})};
}
function submit(h:Hosted,actor:string,edit:Decision,seq:number){
  const d=h.council!;
  check(!d.pending||d.pending.motion.start+voteLife<=Date.now(),"В совете уже есть решение. Завершите его или отмените.");
  const motion={id:random(16),start:seq,edit};
  checkMotion(motion,seq);
  return record({...h,seq,council:{...d,pending:{motion,votes:[]}}},{actor,action:"motion",object:seq});
}
// Важное изменение ставится на голосование до любой записи или выдачи ссылки.
export function propose(h:Hosted,actor:string,e:Edit,seq:number){
  if(!h.council)return;
  check(e.op!=="disband"&&!(e.op==="issue"&&e.role==="moderator"),"Сначала завершите работу совета. Модератора назначайте из участников.");
  if(e.op==="guard"||e.op==="policy"||e.op==="drop"||e.op==="group")return submit(h,actor,e,seq);
  if(e.op==="delegate"||e.op==="grant"&&(e.role==="moderator"||h.members.some(m=>m.id===e.peer.id&&m.role==="moderator"))){
    if(e.op==="grant")check(!h.council.members.some(m=>m.id===e.peer.id),"Для смены состава завершите работу совета с двумя подписями.");
    return submit(h,actor,e.op==="grant"?{op:"grant",role:e.role,peer:plain(e.peer),mesh:!!e.mesh}:{...e,peer:plain(e.peer)},seq);
  }
}
function current(h:Hosted,p:Peer){
  const m=h.members.find(x=>samePeer(x,p));
  check(m?.role==="moderator"&&(!m.pause||m.pause.until<=Date.now()),"Нужен действующий модератор без ограничения записи.");
}
async function inspectVote(o:ProfileView,c:Charter,p:Proof,context:string,choice:string,min:number,now:number){
  const v=unpack(p),device=await fingerprint(p.key);
  const index=c.seats.indexOf(await seatHash(c.salt,device));
  check(index>=0&&v.scope===context&&v.decision===choice&&v.at>=min&&v.at<=now+60000&&now<v.at+voteLife,
    "Голос устарел или относится к другому решению.");
  if(o.devices.some(d=>d.id===device))check(primary(o,own(o))===p.key);
  for(const contact of o.contacts)if(contact.devices.some(d=>d.id===device))check(primary(o,{id:contact.id,device})===p.key);
  await verify(TYPE,p.token,p.key);
  return {index,v};
}
async function quorum(o:ProfileView,profile:Profile,tag:string,root:Peer,c:Charter,m:Motion,votes:Proof[],at:number){
  check(at>=m.start&&at<m.start+voteLife&&votes.length===2,"Нужны два действующих одобрения.");
  const context=await scope(profile,tag,root,c),choice=await decision(m),used=new Set<number>();
  for(const p of votes){
    const {index,v}=await inspectVote(o,c,p,context,choice,m.start,at);
    check(v.yes&&!used.has(index));used.add(index);
  }
}
// Смена или снятие ранее закреплённого устава требует решения прежнего состава.
export async function checkPanel(o:ProfileView,profile:Profile,src:Peer,b:Board,old?:Board){
  const d=b.council,c=old?.council?.charter;
  if(c&&(!d||stable(c)!==stable(d.charter))){
    const r=b.release;
    check(r&&r.start>=c.start&&r.at<=b.seq,"Нельзя заменить совет без двух подписей.");
    await quorum(o,profile,b.tag,src,c,{id:r.id,start:r.start,edit:{op:"release"}},r.votes,r.at);
  }
  if(!d)return;
  check(!b.offer&&primary(o,src)&&d.charter.start<=Date.now()+60000);
  const x=d.seat;
  if(x)check(await seatHash(d.charter.salt,o.deviceId)===d.charter.seats[x.index]&&
    await targetHash(d.charter.salt,x.target)===d.charter.heir&&
    await seatHash(d.charter.salt,x.target.device)===d.charter.seats[0]&&samePeer(x.target,own(o))===(x.index===0));
}

function seated(s:Store,o:ProfileView,root:Peer,b:Board){
  const x=b.council?.seat;
  check(o.primary&&x&&b.role==="moderator"&&joined(s,root,b.tag,b.epoch)&&(!b.access?.until||b.access.until<=Date.now()));
  return x;
}
function replace(s:Store,h:Hosted){
  return checkedStore({...s,hosted:s.hosted.map(g=>g.tag===h.tag?h:g)});
}
export async function collectBallot(s:Store,o:ProfileView,profile:Profile,src:Peer,p:Ballot){
  checkBallot(p);
  const proof=p.proof,v=unpack(proof),tag=p.tag,now=Date.now();
  check(o.primary&&primary(o,src)===proof.key);
  const h=hosted(s,tag),d=h.council;
  if(v.decision==="elect"){
    const letter=s.inbox.find(l=>l.packet.tag===tag&&l.packet.kind==="board"&&l.packet.council?.seat?.index===0);
    if(!letter||letter.packet.kind!=="board"||!letter.packet.council)return s;
    const b=letter.packet,root=plain(letter),c=letter.packet.council.charter;
    if(v.checkpoint!==b.stamp?.hash||v.saved!==b.stamp?.at||v.scope!==await scope(profile,tag,root,c)||p.epoch!==c.start||v.at<absent(b)||now>=v.at+voteLife)return s;
    check(seated(s,o,root,b).index===0&&v.yes&&now>=absent(b));
    const {index}=await inspectVote(o,c,proof,v.scope,"elect",absent(b),now);
    check(index!==0);
    const rows=s.endorsements??[];
    const match=(r:Endorsement)=>r.tag===tag&&samePeer(r.root,root)&&r.proof.key===proof.key;
    if(rows.some(r=>match(r)&&unpack(r.proof).at>=v.at))return s;
    return checkedStore({...s,endorsements:[...rows.filter(r=>!match(r)&&unpack(r.proof).at+voteLife>now),{tag,root,proof,...(p.unlock?{unlock:p.unlock}:{})}]});
  }
  if(!d?.pending||p.epoch!==d.charter.start)return s;
  const {motion,votes}=d.pending;
  if(now>=motion.start+voteLife||v.decision!==await decision(motion)||v.scope!==await scope(profile,tag,own(o),d.charter))return s;
  current(h,src);
  const {index}=await inspectVote(o,d.charter,proof,v.scope,v.decision,motion.start,now);
  check(samePeer(d.members[index],src));
  if(votes.some(x=>x.key===proof.key))return s;
  const seq=Math.max(now,h.seq+1);
  return replace(s,record({...h,seq,council:{...d,pending:{motion,votes:[...votes,proof]}}},
    {action:v.yes?"support":"oppose",actor:src.id,object:motion.start}));
}
export function electionVotes(s:Store,root:Peer,b:Board,now=Date.now()){
  return (s.endorsements??[]).filter(r=>r.tag===b.tag&&samePeer(root,r.root)&&
    unpack(r.proof).checkpoint===b.stamp?.hash&&unpack(r.proof).at>=absent(b)&&unpack(r.proof).at+voteLife>now);
}
export function voteOf(d:Council,key?:string){
  const p=d.pending?.votes.find(v=>v.key===key);
  return p?unpack(p).yes:undefined;
}
export async function verifyElection(o:ProfileView,profile:Profile,root:Peer,to:Peer,b:Board,proof:Proof,at:number){
  const c=b.council?.charter;
  check(c&&at>=absent(b)&&at<=Date.now()+60000&&await targetHash(c.salt,to)===c.heir&&
    await seatHash(c.salt,to.device)===c.seats[0],"Не совпадает преемник или владелец недавно был в сети.");
  const {index,v}=await inspectVote(o,c,proof,await scope(profile,b.tag,root,c),"elect",absent(b),at);
  // Участник мог пропустить последнюю рассылку. Старый снимок не
  // вытесняет уже виденную версию, даже если его одобрили позднее.
  const matches=v.checkpoint===b.stamp?.hash&&v.saved===b.stamp?.at;
  check(v.yes&&index!==0&&(matches||!!v.saved&&v.saved>b.seq),"Подтверждена другая версия резерва.");
  return v.checkpoint;
}
function rebuild(b:Board,by:string,seq:number,authority:string):Hosted{
  // Только ранее видимая лента преемника. Доступ к истории никто не
  // получает автоматически, даже если когда-то входил в состав группы.
  const h:Hosted={tag:b.tag,group:b.group,seq,authority,channels:b.channels,members:[],strict:true,
    posts:b.posts.map(({id,author,channel,text,topic,self})=>({id,author,channel,text,...(topic?{topic}:{}),...(self?{self}:{})}))};
  if(b.forum){
    const f=b.forum;
    h.forum={topics:f.topics,polls:f.polls.map(p=>({...p,closed:true,mine:[],own:false,self:false})),
      lists:f.lists.map(l=>({...l,own:false,self:false}))};
    h.book=[...f.polls.map(p=>({id:p.id,by,last:by,votes:[],sealed:true as const})),
      ...f.lists.map(l=>({id:l.id,by,last:by,votes:[]}))];
  }
  return h;
}
export async function councilCommand(s:Store,profile:Profile,o:ProfileView,cmd:CouncilAction,key:SecretKey,box:FileBox):Promise<Outcome>{
  const {tag,version}=cmd,self=own(o),h=hosted(s,tag),d=h.council,now=Date.now(),seq=Math.max(now,h.seq+1);
  check(o.primary&&primary(o,self)===key.x);
  if(cmd.op==="voteCouncil"||cmd.op==="elect"){
    const root=plain(cmd.root),b=boardFrom(s,tag,root);
    check(!h.group&&b?.council&&b.seq===version,"Обновились права или решение. Проверьте их ещё раз.");
    const c=b.council.charter,x=seated(s,o,root,b);
    await checkPanel(o,profile,root,b);
    if(cmd.op==="elect"){
      check(!hasRoom(o,tag)&&x.index===0&&samePeer(x.target,self)&&now>=absent(b));
      const row=electionVotes(s,root,b).find(r=>o.contacts.some(a=>a.devices.some(k=>!k.revoked&&k.key===r.proof.key)));
      check(row,"Нужна свежая подпись другого администратора.");
      await verifyElection(o,profile,root,self,b,row.proof,now);
      const restored=b.stamp?await restoreArchive(s,profile,o,root,b,now,box,row.unlock,cmd.file):rebuild(b,root.id,now,"");
      delete restored.authority;
      restored.authority=await signGrant({mode:"council",profile,tag,seq:now,from:root,to:self,
        prev:b.authority?grant(b.authority).nonce:"",nonce:random(16),hash:await digest(JSON.stringify(restored)),witness:row.proof},key);
      const next=detach(s,tag,root);
      next.hosted=[...next.hosted,record(restored,{action:"councilRecover",actor:self.id})];
      return {state:checkedStore(next),selected:tag};
    }
    const election=cmd.decision==="elect",m=election?undefined:x.motion;
    check(typeof cmd.yes==="boolean");
    if(election)check(cmd.yes&&x.index!==0&&now>=absent(b),"Владелец обновлял группу менее 48 часов назад.");
    else check(m&&m.id===cmd.decision&&now<m.start+voteLife,"Срок голосования истёк.");
    const to=election?x.target:root;
    primary(o,to);
    const at=Math.max(now,s.sent+1,m?.start??0);
    check(at<=now+60000);
    const copy=election&&b.stamp?replica(s,root,b):undefined;
    if(election&&b.stamp)check(copy?.unlock&&copy.data.length===b.stamp.size,"Копия ещё не получена полностью.");
    const token=await sign(TYPE,{...(copy?{checkpoint:copy.hash,saved:copy.at}:{}),scope:await scope(profile,tag,root,c),decision:await decision(m),at,yes:cmd.yes},key);
    const ballot:Ballot={kind:"ballot",seq:at,epoch:c.start,tag,proof:{key:key.x,token},...(copy?{unlock:copy.unlock}:{})};
    return {state:checkedStore({...s,sent:at}),ballot,recipient:to};
  }
  check(h.group&&!h.outgoing&&h.seq===version&&(!h.authority||grant(h.authority).mode!=="shift"),"Группа изменилась. Проверьте решение снова.");
  if(cmd.op==="council"){
    check(!d&&!h.passes?.some(p=>p.role==="moderator"&&p.expires>now),"Сначала отзовите ссылки для модераторов.");
    distinct(cmd.members);
    const members=cmd.members.map(plain),salt=random(16);
    for(const p of members){check(p.id!==self.id&&p.device!==self.device);current(h,p);primary(o,p);}
    const charter={salt,start:seq,seats:await Promise.all(members.map(p=>seatHash(salt,p.device))),heir:await targetHash(salt,members[0])};
    return {state:replace(s,record({...h,seq,council:{charter,members}},{actor:o.id,action:"council",target:members[0].id}))};
  }
  check(d);
  if(cmd.op==="archive"){
    for(const p of d.members){current(h,p);primary(o,p);}
    const archive=await makeArchive(h,seq,profile,o,key,box);
    return {state:replace(s,{...h,seq,archive})};
  }
  if(cmd.action==="release")return {state:replace(s,submit(h,o.id,{op:"release"},seq))};
  check(d.pending);
  const {motion,votes}=d.pending;
  const next={...h,seq,council:{charter:d.charter,members:d.members}};
  if(cmd.action==="cancel")return {state:replace(s,record(next,{actor:o.id,action:"withdraw",object:motion.start}))};
  check(cmd.action==="apply");
  const yes=votes.filter(p=>unpack(p).yes&&d.members.some(m=>o.contacts.some(a=>a.id===m.id&&
    a.devices.find(k=>!k.revoked)?.key===p.key&&h.members.some(g=>samePeer(m,g)&&g.role==="moderator"&&(!g.pause||g.pause.until<=now))))).slice(0,2);
  await quorum(o,profile,tag,self,d.charter,motion,yes,now);
  const plainRoom={...h};delete plainRoom.council;delete plainRoom.archive;
  if(motion.edit.op==="release"){
    const release={id:motion.id,start:motion.start,at:now,votes:yes};
    return {state:replace(s,record({...plainRoom,seq,release},{action:"dissolve",actor:o.id,object:motion.start}))};
  }
  const edit=motion.edit;
  if("peer" in edit&&!(edit.op==="grant"&&edit.role==="removed"))check(o.contacts.some(c=>active(c,edit.peer)));
  const state=applyEdit(replace(s,plainRoom),o,tag,motion.edit);
  return {state:replace(state,{...hosted(state,tag),council:next.council,...(h.archive?{archive:h.archive}:{})})};
}
