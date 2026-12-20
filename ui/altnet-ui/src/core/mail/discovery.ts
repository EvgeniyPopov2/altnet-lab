import {accountService,type Profile} from "../identity/accountService";
import {fileTransfer,helperDevices,type Offer} from "../identity/fileTransfer";
import {trusted} from "../identity/custodians";
import {checkAnswer,createChain,entryFor,openAnswer,sealAnswer,validateReplyKey} from "../identity/mailChain";
import {binaryString,fields,hexFingerprint,random,requireValue} from "../identity/accountCrypto";
import {checkChallenge,FIND_LIMIT,FIND_WINDOW,inspectIntroduction,matchesChallenge,samePeer,
  type Challenge,type MailPeer} from "../identity/mailIntroduction";
import {shortDestination} from "./letter";
import type {MailBook} from "./mailbox";
import type {ReadSlots} from "../identity/rangeReader";

import {registeredOwner,registryGuard} from "./nameRegistry";
export type Search={
  question:Challenge;state:"waiting"|"incoming"|"found"|"forwarded"|"conflict"|"closed";
  peer?:MailPeer;display?:string;proof?:string;
  // Обратный сосед и одноразовый секрет существуют только в локальном зашифрованном архиве.
  back?:MailPeer;secret?:string;terminal?:boolean;linked?:MailPeer;
};
const MAX_REQUESTS=24;
export function checkSearches(rows:Search[],profile:Profile){
  requireValue(Array.isArray(rows)&&rows.length<=MAX_REQUESTS);
  for(const row of rows){
    if(row?.secret!==undefined){
      binaryString(row.secret,32);
      requireValue(!!row.question?.chain&&row.state==="waiting");
    }
    requireValue(row&&row.question?.profile===profile&&Number.isSafeInteger(row.question.until)&&
      ["waiting","incoming","found","forwarded","conflict","closed"].includes(row.state)&&
      (!row.proof||typeof row.proof==="string"&&row.proof.length<=FIND_LIMIT));
  }
}
function questionOf({profile,name,nonce,until,via,requester,chain}:Challenge):Challenge{
  return {profile,name,nonce,until,via,requester,...(chain?{chain}:{})};
}
type Packet={kind:"find"|"deliver";hops:number;proof:string;salt?:string}|{kind:"return";nonce:string;sealed:string};
function pack(packet:Packet){
  const wire=JSON.stringify(packet);
  requireValue(wire.length<=FIND_LIMIT,"Карточка слишком велика для цепочки. Передайте её лично.");
  return wire;
}
function unpack(wire:string):Packet{
  requireValue(wire.length<=FIND_LIMIT);
  const packet=JSON.parse(wire);
  if(packet?.kind==="return"){
    fields(packet,["kind","nonce","sealed"]);
    binaryString(packet.nonce,24);requireValue(typeof packet.sealed==="string");checkAnswer(packet.sealed);
  }else{
    const first=packet?.hops===0;
    fields(packet,first?["kind","hops","proof","salt"]:["kind","hops","proof"]);
    if(first)binaryString(packet.salt,24);
    requireValue((packet.kind==="find"||packet.kind==="deliver")&&typeof packet.proof==="string"&&
      typeof packet.hops==="number"&&Number.isSafeInteger(packet.hops)&&packet.hops>=0);
  }
  return packet as Packet;
}
type Context={profile:Profile;self:MailPeer;signal:AbortSignal;check:()=>void;
  snapshot:()=>MailBook;update:(edit:(b:MailBook)=>MailBook)=>Promise<void>;slots?:ReadSlots};
export function mailDiscovery({profile,self,signal,check,snapshot,update,slots}:Context){
  const seen=new Set<string>(),busy=new Set<string>(),retry=new Set<string>();
  const current=()=>snapshot().searches.filter(r=>r.question.until>Date.now());
  const get=(nonce:string)=>current().find(r=>r.question.nonce===nonce);
  const owners=(name:string)=>{
    const r=snapshot().network??snapshot().registry,id=r&&registeredOwner(r,name);
    return accountService.mailOwners(profile,self.id,self.device,name).filter(p=>!id||p.id===id);
  };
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
    registryGuard(snapshot().network??snapshot().registry,name,id);
    const peers=owners(name);
    const pin=snapshot().pins.find(p=>p.name===name);
    requireValue(!peers.some(p=>p.id!==id)&&(!pin||!id||pin.id===id),
      "Имя уже занято или отличается закреплённый ключ. Используйте полный адрес.");
  }
  async function ask(address:string,peer:MailPeer,limit=1){
    const via={id:peer.id,device:peer.device};
    guard(via);
    const target=shortDestination(address);
    requireValue(target,"Введите короткий адрес @mail.alt.");
    const {name}=target;
    unique(name);
    const nonce=random(24);
    const path=limit===1?undefined:await createChain(via,nonce,limit);
    const q:Challenge={profile,via,name,requester:self,nonce,until:Date.now()+FIND_WINDOW,...(path?{chain:path.chain}:{})};
    const signed=await accountService.signMailIntroduction("ask",q);
    const proof=path?pack({kind:"find",hops:0,proof:signed,salt:path.salt}):signed;
    const row:Search={question:q,state:"waiting",...(path?{secret:path.secret}:{})};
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

  function routeAllowed(back:MailPeer,next:MailPeer,q:Challenge,terminal:boolean){
    guard(back);guard(next);checkChallenge(q,profile);
    const settings=snapshot().settings;
    const matches=owners(q.name);
    requireValue(settings.chainSearch&&settings.relaySearch&&!blocked(q.requester.id)&&next.id!==back.id&&
      (terminal?matches.length===1&&matches[0].id===next.id:matches.length===0));
  }
  async function returnPacket(from:MailPeer,packet:Extract<Packet,{kind:"return"}>){
    const row=get(packet.nonce);
    if(!row?.question.chain)return;
    const q=row.question;
    guard(from);
    if(row.state==="forwarded"&&row.back&&row.peer&&samePeer(from,row.peer)){
      const back=row.back;
      const verify=()=>{
        requireValue(get(q.nonce)===row);
        routeAllowed(back,from,q,!!row.terminal);
      };
      verify();
      await link(back).postIntroduction(pack(packet),q.until,verify);
      await store({question:q,state:"closed",...(snapshot().settings.forwardMail?{back,linked:row.peer}:{})},row);
      return;
    }
    if(row.state!=="waiting"||!row.secret||!samePeer(q.requester,self)||!samePeer(q.via,from))return;
    const proof=await openAnswer(row.question.chain,row.secret,packet.sealed);
    const result=await inspectIntroduction(proof,profile,q.via);
    checkChallenge(q,profile);guard(from);
    if(get(q.nonce)!==row||result.q.kind!=="answer"||!matchesChallenge(q,result.q)||
       blocked(result.sender.id)||result.sender.id===self.id)return;
    try{unique(q.name,result.sender.id);}catch{await store({question:q,state:"conflict"},row);return;}
    // Секрет больше не нужен. При подтверждении подпись и закреплённый ключ проверяются заново.
    await store({question:q,state:"found",peer:result.sender,display:result.persona.name,proof},row);
  }
  async function routePacket(from:MailPeer,packet:Packet){
    if(packet.kind==="return")return returnPacket(from,packet);
    const first=packet.hops===0;
    const terminal=packet.kind==="deliver";
    const {q,persona,sender,head}=await inspectIntroduction(packet.proof,profile,first?self:{id:from.id,device:from.device});
    guard(from);
    if(!q.chain||q.kind!=="ask"||!snapshot().settings.chainSearch||get(q.nonce)||current().length>=MAX_REQUESTS||
       sender.id===self.id||blocked(sender.id)||first!==samePeer(sender,from)||
       packet.hops>q.chain.limit||terminal&&first||!terminal&&packet.hops===q.chain.limit)return;
    if(first){
      if(!packet.salt||await entryFor(self,q.nonce,packet.salt)!==q.chain.entry)return;
      await accountService.verifyMailSource(profile,from,head);
    }
    const question=questionOf(q);
    const matches=owners(q.name);
    if(terminal){
      if(!snapshot().settings.acceptSearch||matches.length!==1||matches[0].id!==self.id)return;
      await validateReplyKey(q.chain);
      guard(from);
      if(blocked(sender.id)||!snapshot().settings.chainSearch||!snapshot().settings.acceptSearch)return;
      await store({question,state:"incoming",peer:sender,display:persona.name,proof:packet.proof});
      return;
    }
    if(!snapshot().settings.relaySearch||matches.length>1)return;
    const target=matches[0]?.id;
    const nextIsOwner=!!target;
    if(!nextIsOwner&&packet.hops+1>=q.chain.limit)return;
    // Только один следующий участник. Не передаём соседям список кандидатов и историю переходов.
    const candidates=new Map<string,MailPeer>();
    for(const p of helperDevices(profile,[])){
      if(p.id===from.id||p.id===sender.id||(target&&p.id!==target)||candidates.has(p.id)||!permitted(p))continue;
      candidates.set(p.id,{id:p.id,device:p.device});
    }
    if(!candidates.size)return;
    const peer=[...candidates.values()][crypto.getRandomValues(new Uint32Array(1))[0]%candidates.size];
    const back={id:from.id,device:from.device};
    const row:Search={question,back,peer,terminal:nextIsOwner,state:"forwarded"};
    const verify=()=>{
      requireValue(get(q.nonce)===row);
      routeAllowed(back,peer,q,nextIsOwner);
    };
    const out=pack({kind:nextIsOwner?"deliver":"find",hops:packet.hops+1,proof:packet.proof});
    routeAllowed(back,peer,q,nextIsOwner);
    await store(row);
    try{
      verify();
      await link(peer).postIntroduction(out,q.until,verify);
    }catch(error){
      if(get(q.nonce)===row)await update(b=>({...b,searches:b.searches.filter(r=>r!==row)}));
      throw error;
    }
  }

  // Посредник работает только между своими проверенными соседями, без разглашения списка.
  async function process(from:MailPeer,proof:string){
    if(proof.startsWith("{"))return routePacket(from,unpack(proof));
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
    const {q,sender,persona}=await inspectIntroduction(row.proof,profile,row.question.chain?row.question.via:undefined);
    const incoming=row.state==="incoming";
    const verify=()=>{
      checkChallenge(q,profile);guard(q.via);
      requireValue(get(nonce)===row&&samePeer(sender,row.peer!)&&matchesChallenge(q,row.question)&&
        !blocked(sender.id)&&sender.id!==self.id&&hexFingerprint(fingerprint)===sender.id,"Сверьте отпечаток контакта.");
      if(incoming){
        registryGuard(snapshot().network??snapshot().registry,q.name,self.id);
        requireValue(q.kind==="ask"&&snapshot().settings.acceptSearch&&(!q.chain||snapshot().settings.chainSearch)&&
          owners(q.name).some(p=>p.id===self.id));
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
      const wire=q.chain?pack({kind:"return",nonce:q.nonce,sealed:await sealAnswer(q.chain,answer)}):answer;
      await link(q.via).postIntroduction(wire,q.until,verify);
      await store({question:row.question,state:"closed",linked:sender},row);
    }else{
      await update(b=>{
        verify();
        requireValue(owners(q.name).some(p=>p.id===persona.id));
        const pins=b.pins.some(p=>p.name===q.name)?b.pins:[...b.pins,{name:q.name,id:persona.id}];
        return {...b,pins,searches:current().map(r=>r===row?{question:row.question,state:"closed",linked:sender}:r)};
      });
    }
    return sender;
  }
  function canAsk(address:string){
    try{
      check();
      const name=shortDestination(address)?.name;
      if(name)registryGuard(snapshot().network??snapshot().registry,name);
      return !!name&&owners(name).length===0;
    }catch{return false;}
  }
  return {ask,canAsk,approve,poll,enabled,dismiss:async(nonce:string)=>{
    const row=get(nonce);requireValue(row);await close(row);
  }};
}
