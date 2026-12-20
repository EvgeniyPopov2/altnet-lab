import {accountService,type Profile} from "../identity/accountService";
import {fileTransfer,helperDevices,type Offer} from "../identity/fileTransfer";
import {trusted} from "../identity/custodians";
import {hexFingerprint,random,requireValue} from "../identity/accountCrypto";
import {checkChallenge,FIND_LIMIT,FIND_WINDOW,inspectIntroduction,matchesChallenge,samePeer,
  type Challenge,type MailPeer} from "../identity/mailIntroduction";
import {shortDestination} from "./letter";
import type {MailBook} from "./mailbox";
import type {ReadSlots} from "../identity/rangeReader";

export type Search={
  question:Challenge;state:"waiting"|"incoming"|"found"|"forwarded"|"conflict"|"closed";
  peer?:MailPeer;display?:string;proof?:string;
};
const MAX_REQUESTS=24;
export function checkSearches(rows:Search[],profile:Profile){
  requireValue(Array.isArray(rows)&&rows.length<=MAX_REQUESTS);
  for(const row of rows){
    requireValue(row&&row.question?.profile===profile&&Number.isSafeInteger(row.question.until)&&
      ["waiting","incoming","found","forwarded","conflict","closed"].includes(row.state)&&
      (!row.proof||typeof row.proof==="string"&&row.proof.length<=FIND_LIMIT));
  }
}
function questionOf({profile,name,nonce,until,via,requester}:Challenge):Challenge{
  return {profile,name,nonce,until,via,requester};
}
type Context={profile:Profile;self:MailPeer;signal:AbortSignal;check:()=>void;
  snapshot:()=>MailBook;update:(edit:(b:MailBook)=>MailBook)=>Promise<void>;slots?:ReadSlots};
export function mailDiscovery({profile,self,signal,check,snapshot,update,slots}:Context){
  const seen=new Set<string>(),busy=new Set<string>(),retry=new Set<string>();
  const current=()=>snapshot().searches.filter(r=>r.question.until>Date.now());
  const get=(nonce:string)=>current().find(r=>r.question.nonce===nonce);
  const owners=(name:string)=>accountService.mailOwners(profile,self.id,self.device,name);
  const blocked=(id:string)=>snapshot().settings.blocked.includes(id)||
    accountService.getSnapshot().reputation?.[profile].some(m=>m.kind==="person"&&m.id===id&&m.mark==="blocked");
  function permitted(p:MailPeer){
    check();
    return p.id!==self.id&&!blocked(p.id)&&trusted(profile,p);
  }
  function guard(p:MailPeer){
    requireValue(permitted(p),"Нужен действующий доверенный контакт этого профиля.");
    requireValue(slots?.()!==0,"Поиск приостановлен сетевым центром.");
  }
  function link(p:MailPeer){
    guard(p);
    return fileTransfer(profile,p.id,p.device,signal,"mail-find",undefined,false,slots);
  }
  function enabled(p:MailPeer){
    const {acceptSearch,relaySearch}=snapshot().settings;
    return (acceptSearch||relaySearch||current().some(r=>r.state==="waiting"&&samePeer(r.question.via,p)))&&permitted(p);
  }
  async function store(row:Search,previous?:Search){
    await update(book=>{
      const list=current();
      const prior=get(row.question.nonce);
      requireValue(prior===previous&&row.question.until>Date.now(),"Запрос уже изменился или истёк.");
      requireValue(!!prior||list.length<MAX_REQUESTS,"Лимит запросов исчерпан. Дождитесь окончания срока.");
      return {...book,searches:[row,...list.filter(v=>v!==prior)]};
    });
  }
  const close=(row:Search)=>store({question:row.question,state:"closed"},row);
  function unique(name:string,id?:string){
    const peers=owners(name);
    const pin=snapshot().pins.find(p=>p.name===name);
    requireValue(!peers.some(p=>p.id!==id)&&(!pin||!id||pin.id===id),
      "Имя уже занято или отличается закреплённый ключ. Используйте полный адрес.");
  }
  async function ask(address:string,peer:MailPeer){
    const via={id:peer.id,device:peer.device};
    guard(via);
    const target=shortDestination(address);
    requireValue(target,"Введите короткий адрес @mail.alt.");
    const {name}=target;
    unique(name);
    const q:Challenge={profile,via,name,requester:self,nonce:random(24),until:Date.now()+FIND_WINDOW};
    const proof=await accountService.signMailIntroduction("ask",q);
    const row:Search={question:q,state:"waiting"};
    await update(b=>{
      guard(via);unique(name);
      const list=current();
      requireValue(!list.some(r=>r.question.name===name&&["waiting","found","conflict"].includes(r.state)),
        "Запрос по этому имени уже есть. Проверьте раздел поиска.");
      requireValue(list.length<MAX_REQUESTS,"Превышен лимит запросов.");
      return {...b,searches:[row,...list]};
    });
    try{
      await link(via).postIntroduction(proof,q.until,()=>{guard(via);unique(name);requireValue(get(q.nonce)===row);});
    }catch(error){
      if(get(q.nonce)===row)await update(b=>({...b,searches:b.searches.filter(r=>r!==row)}));
      throw error;
    }
  }

  // Посредник работает только между своими проверенными соседями, без разглашения списка.
  async function process(from:MailPeer,proof:string){
    const {q,persona,sender,head}=await inspectIntroduction(proof,profile);
    const question=questionOf(q),old=get(q.nonce);
    guard(from);
    if(blocked(sender.id)||blocked(q.requester.id)||sender.id===self.id)return;
    if(samePeer(q.via,self)){
      if(!snapshot().settings.relaySearch||!samePeer(sender,from))return;
      await accountService.verifyMailSource(profile,from,head);
      const local=owners(q.name);
      if(local.length!==1)return;
      const owner=local[0].id;
      if(owner===self.id||owner===q.requester.id)return;
      const stillValid=()=>{
        guard(from);checkChallenge(q,profile);
        const live=owners(q.name);
        requireValue(snapshot().settings.relaySearch&&live.length===1&&live[0].id===owner&&!blocked(owner));
      };
      if(q.kind==="ask"){
        if(old||current().length>=MAX_REQUESTS)return;
        const dest=helperDevices(profile,[]).find(p=>p.id===owner&&permitted(p));
        if(!dest)return;
        const peer={id:dest.id,device:dest.device};
        await link(peer).postIntroduction(proof,q.until,()=>{stillValid();guard(peer);});
        await store({question,state:"forwarded",peer});
      }else{
        if(!old||old.state!=="forwarded"||!old.peer||!samePeer(old.peer,from)||
          !matchesChallenge(q,old.question)||owner!==sender.id)return;
        await link(q.requester).postIntroduction(proof,q.until,()=>{stillValid();guard(q.requester);});
        await close(old);
      }
      return;
    }
    if(!samePeer(q.via,from))return;
    if(q.kind==="ask"){
      if(old||!snapshot().settings.acceptSearch||current().length>=MAX_REQUESTS||
         !owners(q.name).some(p=>p.id===self.id))return;
      await store({question,state:"incoming",peer:sender,display:persona.name,proof});
    }else if(old&&samePeer(self,q.requester)&&matchesChallenge(q,old.question)){
      if(old.state==="found"&&old.peer?.id!==sender.id){
        await store({question,state:"conflict"},old);
      }else if(old.state==="waiting"){
        try{unique(q.name,sender.id);}catch{await store({question,state:"conflict"},old);return;}
        await store({question,state:"found",peer:sender,display:persona.name,proof},old);
      }
    }
  }

  async function poll(peer:MailPeer,offers?:Offer[]){
    const key=peer.id+"|"+peer.device;
    if(!enabled(peer)||busy.has(key))return;
    busy.add(key);
    try{
      const api=link(peer);
      const pending=(offers??await api.list("list",true)).filter(o=>o.delivery?.scope==="mail-find"&&
        Number(o.delivery.caption.split(":")[1])>Date.now()&&!seen.has(key+o.id))
        .sort((a,b)=>Number(retry.has(key+a.id))-Number(retry.has(key+b.id)));
      let failed=false;
      for(const row of pending.slice(0,4)){
        if(!enabled(peer))break;
        const id=key+row.id;
        try{
          const proof=await api.readIntroduction(row);
          guard(peer);
          await process(peer,proof);
          seen.add(id);
          retry.delete(id);
        }catch{
          guard(peer);
          // Повторить после новых пакетов. Ошибка одной передачи не прерывает остальные.
          retry.add(id);failed=true;
        }
      }
      if(failed)throw Error("Некоторые запросы не удалось проверить.");
    }finally{
      busy.delete(key);
      if(seen.size>512)seen.clear();
      if(retry.size>512)retry.clear();
    }
  }
  async function approve(nonce:string,fingerprint:string){
    const row=get(nonce);
    requireValue(row?.proof&&row.peer&&(row.state==="incoming"||row.state==="found"),"Нет действующего запроса.");
    const {q,sender,persona}=await inspectIntroduction(row.proof,profile);
    const incoming=row.state==="incoming";
    const verify=()=>{
      checkChallenge(q,profile);guard(q.via);
      requireValue(get(nonce)===row&&samePeer(sender,row.peer!)&&matchesChallenge(q,row.question)&&
        !blocked(sender.id)&&sender.id!==self.id&&hexFingerprint(fingerprint)===sender.id,"Сверьте отпечаток контакта.");
      if(incoming){
        requireValue(q.kind==="ask"&&snapshot().settings.acceptSearch&&owners(q.name).some(p=>p.id===self.id));
      }else{
        requireValue(q.kind==="answer"&&samePeer(self,q.requester));
        unique(q.name,sender.id);
      }
    };
    verify();
    await accountService.trustContact(profile,q.card,fingerprint);
    verify();
    requireValue(helperDevices(profile,[]).some(p=>samePeer(p,sender)),"Устройство недоступно.");
    if(incoming){
      const answer=await accountService.signMailIntroduction("answer",row.question);
      await link(q.via).postIntroduction(answer,q.until,verify);
      await close(row);
    }else{
      await update(b=>{
        verify();
        requireValue(owners(q.name).some(p=>p.id===persona.id));
        const pins=b.pins.some(p=>p.name===q.name)?b.pins:[...b.pins,{name:q.name,id:persona.id}];
        return {...b,pins,searches:current().map(r=>r===row?{question:row.question,state:"closed"}:r)};
      });
    }
    return sender;
  }
  function canAsk(address:string){
    try{
      check();
      const name=shortDestination(address)?.name;
      return !!name&&owners(name).length===0;
    }catch{return false;}
  }
  return {ask,canAsk,approve,poll,enabled,dismiss:async(nonce:string)=>{
    const row=get(nonce);requireValue(row);await close(row);
  }};
}
