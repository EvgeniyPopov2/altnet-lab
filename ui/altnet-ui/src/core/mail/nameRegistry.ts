import {fields,requireValue} from "../identity/accountCrypto";
import {accountService,type Profile} from "../identity/accountService";
import {trusted} from "../identity/custodians";
import {fileTransfer,type Offer} from "../identity/fileTransfer";
import {samePeer,type MailPeer} from "../identity/mailIntroduction";
import {validMailName} from "../identity/mailClaim";
import {inspectNameVote,makeRoster,NAME_WINDOW,quorum,verifyReady,type Ballot,type NameVote,type Roster,type Witness} from "../identity/nameVote";
import type {ReadSlots} from "../identity/rangeReader";
import type {NetworkBook} from "./networkNames";
import type {MailBook} from "./mailbox";
import {validId} from "./letter";

type Intent={name:string;register:boolean;until:number};
type Request=Intent&{domain:string;proof:string[]};
export type Registry=Roster&{votes:Ballot[];admit:string[];task?:Intent};
type Context={profile:Profile;self:MailPeer;signal:AbortSignal;check:()=>void;slots?:ReadSlots;
  snapshot:()=>MailBook;update:(edit:(b:MailBook)=>MailBook)=>Promise<void>};
const MAX=1024;
const invalid="Проверьте состав реестра и подписи.";
const stale="Заявка изменилась. Откройте настройки заново.";
const seat=(r:Roster,p:MailPeer)=>r.members.some(m=>samePeer(m,p));
const active=(r:Registry)=>r.votes.filter(b=>b.vote.kind==="bound"||b.vote.until>Date.now());
const fixed=(r:Registry)=>r.votes.filter(b=>b.vote.kind==="bound");

export function registeredOwner(r:Registry|NetworkBook,name:string){
  if("records" in r)return r.records.find(p=>p.name===name)?.owner;
  const count=new Map<string,Set<string>>();
  for(const {vote:v} of fixed(r)){
    if(v.name!==name)continue;
    const voters=count.get(v.owner)??new Set<string>();
    voters.add(v.witness);
    count.set(v.owner,voters);
  }
  const owners=[...count].filter(([,keys])=>keys.size>=quorum(r));
  requireValue(owners.length<=1,"Конфликт подписей реестра. Используйте полный адрес.");
  return owners[0]?.[0];
}
function registeredName(r:Registry,owner:string){
  const names=new Set(fixed(r).filter(b=>b.vote.owner===owner).map(b=>b.vote.name));
  return [...names].find(name=>registeredOwner(r,name)===owner);
}
function approvals(r:Registry,t:Intent,id:string){
  const distinct=new Map<string,Ballot>();
  for(const b of active(r)){
    const v=b.vote;
    if(v.name===t.name&&v.owner===id&&(v.kind==="bound"||v.until===t.until)&&
       distinct.get(v.witness)?.vote.kind!=="bound")distinct.set(v.witness,b);
  }
  return [...distinct.values()].sort((a,b)=>a.vote.witness<b.vote.witness?-1:1);
}
export function registryProgress(r:Registry,id:string){
  const t=r.task;
  if(!t)return;
  const owner=registeredOwner(r,t.name),needed=quorum(r);
  const a=approvals(r,t,id);
  const other=registeredName(r,id);
  return {...t,owner,needed,other,ready:a.length,bound:a.filter(b=>b.vote.kind==="bound").length,
    expired:t.until<=Date.now(),finished:!!owner||t.register&&!!other};
}
export function registryGuard(r:Registry|NetworkBook|undefined,name:string,expected?:string){
  if(!r)return;
  const owner=registeredOwner(r,name);
  requireValue(owner,"Сначала проверьте имя в реестре. До подтверждения доступен полный адрес.");
  requireValue(!expected||expected===owner,"Ключ отличается от записи в реестре. Отправка остановлена.");
  return owner;
}
function nextVotes(r:Registry,b:Ballot){
  const v=b.vote;
  const rows=active(r);
  if(rows.some(x=>x.token===b.token))return rows;
  if(v.kind==="bound"){
    requireValue(!rows.some(x=>x.vote.kind==="bound"&&x.vote.witness===v.witness&&
      (x.vote.name===v.name||x.vote.owner===v.owner)),invalid);
  }
  const kept=rows.filter(x=>x.vote.kind==="bound"||x.vote.witness!==v.witness||x.vote.owner!==v.owner);
  requireValue(kept.length<MAX,"Журнал реестра заполнен. Новые записи приостановлены.");
  return [...kept,b];
}
export async function inspectRegistry(r:Registry,profile:Profile){
  const roster=await makeRoster(profile,r.members);
  requireValue(r.profile===profile&&roster.domain===r.domain&&Array.isArray(r.votes)&&r.votes.length<=MAX&&
    Array.isArray(r.admit)&&r.admit.length<=256&&r.admit.every(validId),invalid);
  if(r.task)requireValue(validMailName(r.task.name)&&typeof r.task.register==="boolean"&&Number.isSafeInteger(r.task.until));
  const checked:Registry={...r,...roster,votes:[]};
  for(const b of r.votes){
    const ballot=await inspectNameVote(roster,b.token);
    if(ballot.vote.kind==="bound"||ballot.vote.until>Date.now())checked.votes=nextVotes(checked,ballot);
  }
  return checked;
}

// Участники сверяют отпечаток состава вне переписки. Сетевой пакет никогда не меняет состав.
export function nameRegistry({profile,self,signal,check,slots,snapshot,update}:Context){
  const state=()=>snapshot().network?undefined:snapshot().registry;
  function get(){
    check();signal.throwIfAborted();
    const r=state();
    requireValue(r,"Сначала подключите реестр в настройках ящиков.");
    return r;
  }
  const own=()=>accountService.getSnapshot().profiles?.[profile];
  const allowed=(p:MailPeer)=>!snapshot().settings.blocked.includes(p.id)&&trusted(profile,p);
  const enabled=(p:MailPeer)=>{
    const r=state();
    return !!r&&allowed(p)&&(seat(r,p)||seat(r,self));
  };
  function guard(p:MailPeer){
    const r=get();
    requireValue(slots?.()!==0&&(samePeer(self,p)?seat(r,self):enabled(p)),"Связь с участником реестра приостановлена.");
    return r;
  }
  const link=(p:MailPeer)=>fileTransfer(profile,p.id,p.device,signal,"mail-registry",undefined,false,slots);
  let jobs=Promise.resolve();
  function serial<T>(work:()=>Promise<T>){
    const result=jobs.then(work);
    jobs=result.then(()=>{},()=>{});
    return result;
  }
  function candidates(){
    check();
    const me=own();
    requireValue(me&&me.id===self.id&&me.deviceId===self.device);
    return [me,...me.contacts].flatMap(c=>c.devices.flatMap(d=>{
      const w={id:c.id,device:d.id,key:d.key};
      return !d.revoked&&(c.id===self.id?samePeer(self,w):allowed(w))?[w]:[];
    }));
  }
  async function connect(members:Witness[],expected:string){
    const roster=await makeRoster(profile,members);
    requireValue(roster.domain===expected,invalid);
    await update(book=>{
      requireValue(!book.network&&!book.registry,"Группа уже закреплена. Её нельзя заменить новой заявкой.");
      const known=candidates();
      requireValue(roster.members.every(m=>known.some(p=>samePeer(m,p)&&m.key===p.key)),invalid);
      return {...book,registry:{...roster,votes:[],admit:[]}};
    });
  }
  async function admit(id:string,allow:boolean){
    await update(book=>{
      const r=get();
      requireValue(seat(r,self)&&validId(id)&&(!allow||candidates().some(x=>x.id===id)));
      const admit=r.admit.filter(a=>a!==id);
      if(allow)admit.push(id);
      requireValue(admit.length<=256);
      return {...book,registry:{...r,admit}};
    });
  }
  async function save(b:Ballot,verify:()=>void){
    await update(book=>{
      verify();
      const r=get();
      if(r.votes.some(x=>x.token===b.token))return book;
      return {...book,registry:{...r,votes:nextVotes(r,b)}};
    });
  }
  const authorized=(r:Registry,from:MailPeer)=>seat(r,from)||r.admit.includes(from.id);
  // Имя владельца выводится из аутентифицированного канала. Он не может подать заявку от чужого имени.
  async function decide(from:MailPeer,q:Request){
    const r=guard(from);
    requireValue(seat(r,self)&&q.domain===r.domain);
    const previous=fixed(r).filter(b=>b.vote.witness===self.id);
    const taken=previous.find(b=>b.vote.name===q.name);
    if(taken)return taken.token;
    if(!q.register||!authorized(r,from))return;
    const quota=previous.find(b=>b.vote.owner===from.id);
    if(quota)return quota.token;
    const bound=q.proof.length>0;
    // До истечения предварительного согласия не поддерживаем конкурирующую заявку.
    const ready=active(r).find(b=>b.vote.kind==="ready"&&b.vote.witness===self.id&&
      (b.vote.owner===from.id||b.vote.name===q.name));
    if(bound)await verifyReady(r,q.proof,from.id,q.name,q.until);
    else if(ready){
      if(ready.vote.owner===from.id&&ready.vote.name===q.name&&ready.vote.until===q.until)return ready.token;
      return;
    }
    const v:NameVote={profile,domain:r.domain,witness:self.id,device:self.device,owner:from.id,name:q.name,
      kind:bound?"bound":"ready",until:bound?0:q.until};
    const token=await accountService.endorseName(v);
    const b=await inspectNameVote(r,token);
    // Публикация возможна только после записи голоса в зашифрованный архив с проверкой версии.
    await save(b,()=>requireValue(q.until>Date.now()&&authorized(guard(from),from)));
    return token;
  }

  function certificate(r:Registry,name:string){
    const id=registeredOwner(r,name);
    if(!id)return [];
    return fixed(r).filter(b=>b.vote.name===name&&b.vote.owner===id).slice(0,quorum(r)).map(b=>b.token);
  }
  async function learn(tokens:string[],name:string,from:MailPeer){
    const r=guard(from);
    requireValue(Array.isArray(tokens)&&tokens.length===quorum(r));
    const ballots=await Promise.all(tokens.map(t=>inspectNameVote(r,t)));
    requireValue(new Set(ballots.map(b=>b.vote.witness)).size===quorum(r)&&
      ballots.every(b=>b.vote.kind==="bound"&&b.vote.name===name&&b.vote.owner===ballots[0].vote.owner),invalid);
    await update(book=>{
      guard(from);
      const next={...get()};
      if(registeredOwner(next,name)===ballots[0].vote.owner)return book;
      for(const b of ballots)next.votes=nextVotes(next,b);
      return {...book,registry:next};
    });
  }
  function request(r:Registry):Request|undefined{
    const t=r.task,info=registryProgress(r,self.id);
    if(!t||!info||info.expired||info.finished)return;
    const proof=info.register&&info.ready>=info.needed?approvals(r,t,self.id).slice(0,info.needed).map(b=>b.token):[];
    return {...t,domain:r.domain,proof};
  }
  const dirty=new Set<string>();
  async function publish(){
    if(!state()?.task||slots?.()===0)return;
    const initial=request(get());
    if(initial&&initial.register&&seat(get(),self)){
      await decide(self,initial);
      const second=request(get());
      if(!initial.proof.length&&second?.proof.length)await decide(self,second);
    }
    const r=get(),q=request(r),t=r.task;
    if(!t||t.until<=Date.now())return;
    const cert=t.register&&registeredOwner(r,t.name)===self.id?certificate(r,t.name):[];
    if(!q&&!cert.length)return;
    const message=JSON.stringify(q??{domain:r.domain,name:t.name,certificate:cert});
    for(const p of r.members){
      if(samePeer(p,self)||!allowed(p))continue;
      try{
        await link(p).postIntroduction(message,t.until,()=>{guard(p);requireValue(state()?.task===t,stale);},"q");
        dirty.delete(p.device);
      }catch{check();dirty.add(p.device);}
    }
  }
  async function start(name:string,register:boolean){
    const r=get();
    requireValue(validMailName(name),"Введите короткое имя без @mail.alt.");
    if(register){
      requireValue(own()?.primary,"Подайте заявку с основного устройства.");
      const owner=registeredOwner(r,name),used=registeredName(r,self.id);
      requireValue(!owner||owner===self.id,"Такое имя уже занято в реестре.");
      requireValue(!used||used===name,"У профиля уже есть зарегистрированное имя.");
      requireValue(!snapshot().pins.some(p=>p.name===name),"Это имя закреплено за другим ключом.");
    }
    const pending=registryProgress(r,self.id);
    if(pending&&!pending.finished&&!pending.expired&&pending.register){
      requireValue(pending.name===name&&register,"Дождитесь завершения текущей заявки.");
      await publish();return;
    }
    await update(book=>({...book,registry:{...get(),task:{name,register,until:Date.now()+NAME_WINDOW}}}));
    await publish();
  }
  async function process(from:MailPeer,o:Offer){
    const caption=o.delivery!.caption,until=Number(caption.split(":")[1]);
    if(until<=Date.now())return;
    requireValue(until<=Date.now()+NAME_WINDOW+60000);
    const api=link(from);
    const packet=JSON.parse(await api.readIntroduction(o));
    const r=guard(from);
    requireValue(packet&&packet.domain===r.domain&&validMailName(packet.name));
    if(caption.startsWith("names-r:")){
      const t=r.task;
      if(!t||t.until!==until||t.name!==packet.name||!seat(r,from))return;
      fields(packet,["domain","name","tokens"]);
      const tokens=packet.tokens;
      requireValue(Array.isArray(tokens));
      if(tokens.length!==1)return learn(tokens,t.name,from);
      const b=await inspectNameVote(r,tokens[0]),v=b.vote;
      requireValue(v.witness===from.id&&v.device===from.device&&
        (v.kind==="bound"?v.name===t.name||t.register&&v.owner===self.id:
          t.register&&v.until===t.until&&v.owner===self.id&&v.name===t.name));
      await save(b,()=>guard(from));
      return;
    }
    requireValue(seat(r,self));
    if(Object.hasOwn(packet,"certificate")){
      fields(packet,["domain","name","certificate"]);
      await learn(packet.certificate as string[],String(packet.name),from);
      return;
    }
    const q=packet as Request;
    fields(q,["domain","name","register","until","proof"]);
    requireValue(typeof q.register==="boolean"&&q.until===until&&Array.isArray(q.proof)&&
      (q.proof.length===0||q.register&&q.proof.length===quorum(r)));
    const tokens=certificate(r,q.name);
    if(!tokens.length){
      const token=await decide(from,q);
      if(!token)return;
      tokens.push(token);
    }
    await api.postIntroduction(JSON.stringify({domain:r.domain,name:q.name,tokens}),until,()=>guard(from),"r");
  }
  const done=new Set<string>();
  let sent="";
  async function poll(p:MailPeer,offers:Offer[]){
    if(!enabled(p))return 0;
    let failed=0;
    const pending=offers.filter(o=>o.delivery?.scope==="mail-registry"&&!done.has(o.id));
    for(const o of pending.slice(0,2)){
      try{await process(p,o);}catch{check();failed++;continue;}
      done.add(o.id);
    }
    if(done.size>512)done.clear();
    const r=get();
    const key=JSON.stringify([r.task,registryProgress(r,self.id)]);
    if(key!==sent||dirty.has(p.device)){
      await publish();
      sent=key;
    }
    return failed;
  }
  async function refresh(p:MailPeer){
    guard(p);
    const offers=await link(p).list("list",true);
    guard(p);
    return poll(p,offers);
  }
  return {enabled,candidates,refresh:(p:MailPeer)=>serial(()=>refresh(p)),connect:(m:Witness[],d:string)=>serial(()=>connect(m,d)),
    admit:(id:string,v:boolean)=>serial(async()=>{await admit(id,v);done.clear();}),
    request:(name:string,register:boolean)=>serial(()=>start(name,register)),
    poll:(p:MailPeer,offers:Offer[])=>serial(()=>poll(p,offers))};
}
