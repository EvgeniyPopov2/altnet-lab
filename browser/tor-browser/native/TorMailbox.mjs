// Только родительский процесс. В очередь попадает хеш явно выбранной версии.
// Новая личная отметка не даёт разрешения на отправку другой версии.
import {permitsMirror} from "../../../ui/altnet-ui/src/core/communities/keepers.ts";
import {canRequest,portalWrite} from "../../../ui/altnet-ui/src/core/communities/server.ts";
import {canConnect} from "../../../ui/altnet-ui/src/core/communities/management.ts";
import {hasRoom} from "../../../ui/altnet-ui/src/core/communities/rooms.ts";
import {roomExchange,invitation,isPrimaryAccount,contactMeetingKeys,ownTorMeeting,openContactMailbox,sealContactMailbox,sealReputationData,signReputationV2,updateInvitation,sealAccountData}
  from "../../../ui/altnet-ui/src/core/identity/account.ts";
import {readBook} from "../../../ui/altnet-ui/src/core/identity/accountService.ts";
import {digest} from "../../../ui/altnet-ui/src/core/identity/accountCrypto.ts";
import {reputationId} from "../../../ui/altnet-ui/src/core/identity/reputation.ts";
import {inspectReputationV2HistoricalEvent,evaluateReputationV2} from "../../../ui/altnet-ui/src/core/identity/reputationV2.ts";
import {reputationGraphBundle,inspectReputationGraph} from "../../../ui/altnet-ui/src/core/identity/reputationGraph.ts";
import {prepareAnonymousReputationMerge} from "../../../ui/altnet-ui/src/core/identity/anonymousReputationMerge.experimental.ts";

import {MAILBOX_BYTES} from "./EncryptedTorTable.experimental.mjs";

const hex=v=>typeof v==="string" && /^[a-f0-9]{64}$/.test(v);
function check(ok){if(!ok)throw Error("Проверка почтового ящика не пройдена");}
const seconds=()=>Math.floor(Date.now()/1000);
const match=(a,b)=>a.issuer===b.issuer && a.device===b.device;
const same=(a,b)=>a.kind===b.kind && a.id===b.id;
export function decodeMailbox(bytes){
  if(!bytes)return {v:2,entries:[],peers:[]};
  check(bytes.byteLength<=MAILBOX_BYTES);
  const data=JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(bytes));
  check(Array.isArray(data.entries));
  if(data.v===1 && Object.keys(data).sort().join()==="entries,v")return {v:2,entries:data.entries,peers:[]};
  check(data.v===2 && Object.keys(data).sort().join()==="entries,peers,v" && Array.isArray(data.peers) && data.peers.length<=64);
  const seen=new Set();
  for(const p of data.peers){
    check(hex(p.issuer)&&hex(p.device)&&!seen.has(p.issuer+p.device)&&Array.isArray(p.jobs)&&p.jobs.length<=128);
    if("own" in p)check(p.own===true && !p.jobs.length && Object.keys(p).sort().join()==="device,issuer,jobs,own");
    if("cards" in p)check(p.cards===true && !p.own && p.remote && p.local);
    seen.add(p.issuer+p.device);
  }
  return data;
}
export function encodeMailbox(state){
  const bytes=new TextEncoder().encode(JSON.stringify(state));
  if(bytes.length>MAILBOX_BYTES){bytes.fill(0);throw Error("Недостаточно места в хранилище маршрутов");}
  return bytes;
}
export function mailAction(action){
  const d=JSON.parse(action);
  check(d?.profile==="anon" && hex(d.issuer) && hex(d.device));
  const names=["profile","issuer","device","op"];
  let detail;
  if(d.op==="deviceOn" || d.op==="deviceOff"){
    check(Object.keys(d).sort().join()===names.sort().join());
    detail=d.op==="deviceOn"?"Синхронизировать контакты, личные отметки и оценки анонимного профиля через Tor при каждом входе? Доступ действует до отключения или отзыва. Оба устройства должны подтвердить обмен.":"Отключить синхронизацию через Tor с этим устройством? Сохранённые данные останутся на месте.";
    return {d,description:detail+"\nМоё устройство — "+d.device};
  }
  if(d.op==="auto")detail="Разрешить автоматическую привязку на срок до 28 дней? Оба устройства должны подтвердить связь. Отдельный Tor следует настройкам мостов AltNet. Если мосты включены, обмен ждёт проверенного моста. Оценки отправляются отдельно.";
  else if(d.op==="cardsOn")detail="Обмениваться подписанными анонимными карточками через Tor? Контакт увидит подборку, сможет запросить ваши активные публикации и проверить по CID наличие копий, которые вы отдельно закрепили для раздачи. При загрузке сайта у контакта он увидит запрошенный CID. Нужно согласие обоих.";
  else if(d.op==="cardsOff")detail="Отключить обмен карточками и поиск публикаций с этим устройством? Полученные ранее карточки и копии сайтов сохранятся.";
  else if(d.op==="offer")detail="Подготовить зашифрованный код для устройства контакта?";
  else if(d.op==="renew")detail="Заменить маршрут, отменить очередь и выпустить новый код? Оба устройства должны заново обменяться кодами.";
  else if(d.op==="accept"){
    names.push("code");
    check(typeof d.code==="string" && d.code.length<=65536 && /^alt-anon-mailbox-intro-v2\.[\w.-]+$/.test(d.code));
    detail="Включить фоновый обмен с этим устройством при входе? Отдельный Tor следует настройкам мостов AltNet. Если мосты включены, обмен ждёт проверенного моста.";
  }else if(d.op==="disable")detail="Отключить этот маршрут и отменить ожидающие отправки?";
  else if(d.op==="queue"&&d.kind==="community"){
    names.push("id","kind","packet");
    check(typeof d.id==="string"&&/^c[a-f0-9]{15}$/.test(d.id)&&typeof d.packet==="string"&&
      d.packet.length<=60000&&/^alt:\/\/community\/v1\/[\w-]+$/.test(d.packet));
    if("chat" in d){names.push("chat");check(d.chat==="on"||d.chat==="mirror"||d.chat==="stop"||d.chat==="directory"||d.chat==="directoryStop");}
    if(d.chat==="directory")detail="Разрешить автоматический обмен открытыми объявлениями каталога через Tor с этим устройством? Подписанные публикации смогут получить и другие участники.";
    else if(d.chat==="directoryStop")detail="Остановить обмен каталогом с этим устройством? Отправленные объявления могут остаться у получателей.";
    else if(d.chat==="stop")detail="Остановить обмен копиями, убрать временную историю этой пары и уведомить участника?\n#"+d.id;
    else if(d.chat==="mirror")detail="Разрешить взаимное хранение и доставку через Tor с этим устройством? Оно сможет читать сообщения общих каналов. Зашифрованные копии для восстановления будут сохраняться до подтверждения владельцем.\n#"+d.id;
    else if(d.chat)detail="Включить автоматический обмен сообщениями в этом сервере через Tor для указанного устройства? Новые сообщения и доступные каналы будут передаваться при открытом профиле без повторного ввода пароля.\n#"+d.id;
    else detail="Отправить выбранную версию каналов или предложение через Tor? Копия может остаться на устройстве получателя.\n#"+d.id;
  }else if(d.op==="queue"){
    names.push("id","kind","mark");
    check(["person","content"].includes(d.kind)&&typeof d.id==="string"&&reputationId(d.kind,d.id)===d.id);
    const marks={trusted:"Доверяю",caution:"Осторожно",blocked:"Заблокировано"};
    check(d.mark===null || (typeof d.mark==="string"&&Object.hasOwn(marks,d.mark)));
    detail="Передать подписанную историю оценки «"+(d.mark===null?"Отзыв":marks[d.mark])+"» через Tor?\n"+d.id;
  }else throw Error("Нет действия");
  check(Object.keys(d).sort().join()===names.sort().join());
  return {d,description:detail+"\nКонтакт — "+d.issuer+"\nУстройство — "+d.device};
}
function peerCard(live,d){
  const i=live.cards.anon.findIndex(item=>item.id===d.issuer);
  check(i>=0 && !live.book.anon[i].removed && live.cards.anon[i].devices.some(x=>x.id===d.device&&!x.revoked));
  check(!live.book.reputation?.anon.some(x=>x.kind==="person"&&x.id===d.issuer&&x.mark==="blocked"));
  return live.book.anon[i].token;
}
async function graph(session,book,d){
  const card=invitation(session,"anon"),events=[];
  for(const token of book.ownReputationV2?.anon??[]){
    const {event}=await inspectReputationV2HistoricalEvent(token,"anon",card);
    if(same(d,event))events.push(token);
  }
  return {card,events,state:await evaluateReputationV2("anon",card,{kind:d.kind,id:d.id},events)};
}
async function getRemote(session,live,p,now){
  check(p.local && p.local.expires>now && p.remote && p.local.generation===p.generation);
  const remote=await openContactMailbox(session,peerCard(live,p),p.device,p.remote,now);
  check(remote.route.issuer===p.issuer && remote.route.device===p.device && remote.route.onion &&
    remote.route.generation===p.floor && remote.signatureHash===p.signatureHash && remote.clientAuth && remote.certificate);
  return remote;
}
function disconnect(p){
  p.jobs=[];delete p.letters;delete p.local;delete p.remote;delete p.offer;delete p.signatureHash;delete p.meeting;delete p.cards;
}
async function acceptIntro(session,card,p,code,now){
  check(p.local && p.local.expires>now && p.local.generation===p.generation);
  const remote=await openContactMailbox(session,card,p.device,code,now);
  check(remote.route.issuer===p.issuer && remote.route.device===p.device && remote.route.onion &&
    remote.clientAuth && remote.certificate);
  if(remote.route.generation===p.floor){
    check(p.remote && remote.signatureHash===p.signatureHash);
    return false;
  }
  check(remote.route.generation>p.floor);
  p.remote=code;p.floor=remote.route.generation;p.signatureHash=remote.signatureHash;
  return true;
}
export function activeOwnPair(session,p){
  return p?.own===true && p.issuer===session.personas.anon.id && p.device!==session.deviceIds.anon &&
    [session.deviceIds.anon,p.device].every(id=>session.personas.anon.devices.some(d=>d.id===id&&!d.revoked));
}
// Права на взаимный обмен берём только из последней подписанной версии
// владельца. Отправитель копии не может сам себе выдать доступ к каналу.
async function mirrorAllowed(session,live,state,p,body,send){
  const root=state.peers.find(x=>x.issuer===body.root.id&&x.device===body.root.device);
  const letter=root?.letters?.find(l=>l.tag===body.tag&&l.kind==="board");
  if(!root?.cards||!letter||p===root)return false;
  peerCard(live,root);
  const owner=live.cards.anon.find(x=>x.id===root.issuer);
  const board=await roomExchange(session,"anon",owner,root.device,false,letter.token);
  return board.kind==="board"&&(!!board.group||hasRoom(owner,body.tag))&&permitsMirror(board,{id:p.issuer,device:p.device},body,send);
}
// Для закрытой группы основанием служит персональная подписанная версия от
// проверенного устройства. Одной метки из исходящей команды недостаточно.
async function roomAllowed(session,p,other,body){
  if(body.kind==="discovery")return true;
  if(body.kind==="ticket")return false;
  if(body.kind==="ballot")return isPrimaryAccount(session)&&!body.automatic;
  if(body.kind==="board")return body.group?isPrimaryAccount(session):hasRoom(session.personas.anon,body.tag);
  if(body.kind!=="chat")return hasRoom(other,body.tag);
  if(body.claim){
    const t=await roomExchange(session,"anon",other,p.device,false,body.claim);
    return t.kind==="ticket"&&t.tag===body.tag&&t.seq===body.epoch&&t.expires>Date.now();
  }
  const letter=p.letters?.find(l=>l.tag===body.tag&&l.kind==="board");
  if(!letter)return false;
  const invite=await roomExchange(session,"anon",other,p.device,false,letter.token);
  return invite.kind==="board"&&!invite.offer&&invite.epoch===body.epoch&&invite.chat!==undefined&&
    (body.quit?!!invite.group:(!!invite.group||hasRoom(other,body.tag))&&canConnect(invite))&&
    (!body.stored||invite.council?.seat&&invite.part&&invite.stamp?.hash===body.stored.hash&&
      invite.part.offset+invite.part.data.length===body.stored.end&&invite.expires>Date.now())&&
    (!body.relay||(invite.group&&invite.expires>Date.now()||invite.portal?.duty&&invite.portal.duty.expires>Date.now())&&invite.links?.some(l=>
      l.id===body.relay.author.id&&l.device===body.relay.author.device))&&
    body.entries.every(e=>invite.channels.some(c=>c.id===e.channel)&&
      // Читатель подключается для жалоб. Текст, администрирование
      // и создание карточек через этот допуск запрещены.
      (invite.portal?e.policy===invite.portal.rev&&(e.srv?canRequest(invite,e.srv,e.channel):!e.move&&!e.control&&portalWrite(invite,e.channel)):
      invite.role!=="reader"||e.control?.kind==="report"||e.move?.kind==="vote"||e.move?.kind==="tick"));
}
export async function planMailAction(session,row,state,d,generate,guard){
  const live=await readBook(session,row),now=seconds();
  guard();
  let p=state.peers.find(x=>match(x,d));
  if(d.op==="deviceOn" || d.op==="deviceOff"){
    const pair={own:true,issuer:d.issuer,device:d.device,jobs:[]};
    check(activeOwnPair(session,pair) && (!p || p.own===true));
    if(d.op==="deviceOff")state.peers=state.peers.filter(x=>x!==p);
    else if(!p){
      check(state.peers.length<64);
      state.peers.push(pair);
    }
    return {row};
  }
  check(row.reputation!==undefined && isPrimaryAccount(session) && d.issuer!==session.personas.anon.id && !p?.own);
  if(!p){
    check((d.op==="offer"||d.op==="auto")&&state.peers.length<64);
    const legacy=state.entries.filter(x=>match(x,d));
    check(legacy.length<=1);
    p={issuer:d.issuer,device:d.device,generation:0,floor:legacy[0]?.generation??0,jobs:[]};
    state.peers.push(p);
  }
  if(d.op==="disable"){
    disconnect(p);
    return {row};
  }
  const card=peerCard(live,d);
  if(d.op==="renew")disconnect(p);
  if(d.op==="offer"||d.op==="renew"||d.op==="auto"){
    if(d.op==="auto")check(!p.remote || p.local?.expires<=now);
    else check(!p.meeting);
    if(!p.local||p.local.expires<=now){
      disconnect(p);
      guard();
      const endpoint=await generate();
      guard();
      const expires=now+28*86400;
      p.generation++;
      p.offer=await sealContactMailbox(session,card,p.device,endpoint,p.generation,now,expires);
      p.local={host:endpoint.host,key:endpoint.key,cert:endpoint.cert,tls:endpoint.tls,
        auth:endpoint.auth.publicKey,generation:p.generation,expires};
    }
    if(d.op==="auto"){p.meeting=true;return {row};}
    return {row,code:p.offer};
  }
  if(d.op==="accept"){
    check(!p.meeting);
    await acceptIntro(session,card,p,d.code,now);
    return {row};
  }
  if(d.op==="cardsOff"){
    delete p.cards;delete p.letters;
    p.jobs=p.jobs.filter(j=>j.kind!=="community");
    return {row};
  }
  if(d.op==="cardsOn"){
    await getRemote(session,live,p,now);
    guard();
    p.cards=true;
    return {row};
  }
  check(d.op==="queue");
  await getRemote(session,live,p,now);
  if(d.kind==="community"){
    check(p.cards===true);
    const other=live.cards.anon.find(x=>x.id===p.issuer);
    const body=await roomExchange(session,"anon",other,p.device,true,d.packet,true);
    check(body.tag===d.id);
    const automatic=body.kind==="discovery"&&!body.end||body.kind==="mirror"||body.kind==="chat"&&!body.quit&&!body.claim||body.kind==="board"&&!body.offer&&body.chat!==undefined;
    if(body.kind==="discovery"){
      check(d.chat===(body.end?"directoryStop":"directory"));
    }else if(body.kind==="mirror"){
      check(d.chat===(body.end?"stop":"mirror")&&!body.entries.length&&!body.copies.length&&!body.parcel&&await mirrorAllowed(session,live,state,p,body,true));
    }else{
      check(await roomAllowed(session,p,other,body));
      check(automatic?d.chat==="on":!d.chat);
    }
    if(body.kind==="mirror"&&body.end&&p.letters)p.letters=p.letters.filter(l=>l.tag!==d.id||l.kind!=="mirror");
    const hash=await digest(d.packet);
    guard();
    // Разовый голос не заменяет очередь сообщений и не даёт фонового разрешения.
    const ballot=body.kind==="ballot";
    p.jobs=p.jobs.filter(j=>!same(j,d)||!!j.ballot!==ballot);
    check(p.jobs.length<128);
    p.jobs.push({kind:"community",id:d.id,hash,token:d.packet,saved:false,...(ballot?{ballot:true}:{}),...(automatic&&!body.end?{automatic:true}:{})});
    return {row};
  }
  const {events,state:history,card:own}=await graph(session,live.book,d);
  check(["empty","active","revoked"].includes(history.state));
  const mark=live.book.reputation?.anon.find(item=>same(item,d));
  check(d.mark===null?(!mark&&events.length):mark?.mark===d.mark);
  if(!events.length || history.mark!==d.mark){
    const token=await signReputationV2(session,"anon",{kind:d.kind,id:d.id},d.mark,history.heads);
    const previous=live.book.ownReputationV2??{anon:[],fast:[]};
    const updated={...previous,anon:[...previous.anon,token]};
    const {reputation,deviceSync,receivedReputation}=live.book;
    const ciphertext=await sealReputationData(session,JSON.stringify({reputation,receivedReputation,ownReputationV2:updated,deviceSync}));
    row={...row,revision:row.revision+1,reputation:ciphertext};
    await readBook(session,row);
    events.push(token);
  }
  const bundle=reputationGraphBundle(events),checked=await inspectReputationGraph(bundle,"anon",own);
  check(checked.result.mark===d.mark && ["active","revoked"].includes(checked.result.state));
  p.jobs=p.jobs.filter(j=>!same(j,d));check(p.jobs.length<128);
  p.jobs.push({kind:d.kind,id:d.id,hash:await digest(bundle),saved:false});
  return {row};
}

// Удаление контакта и блокировка сбрасывают исходящие задания. Минимальный
// номер поколения остаётся, чтобы старый код не восстанавливал обмен.
export function forgetMailbox(bytes,issuer){
  let state;
  try{state=decodeMailbox(bytes);}catch{return bytes;}
  let changed=false;
  for(const p of state.peers)if(p.issuer===issuer){
    changed=true;
    disconnect(p);
  }
  return changed?encodeMailbox(state):bytes;
}

// Вызывается после входа и повторно при переподключении. Даже подписанный
// когда-то конверт не разрешает доступ удалённому контакту.
export async function routesFor(session,row,state,guard,receipts=new Set()){
  const live=await readBook(session,row),routes=[],now=seconds();
  guard();
  // Квитанция относится к версии истории, а не просто к CID или профилю.
  // Проверяем историю один раз для всех адресатов, включая старые очереди.
  const grouped=new Map(),versions=new Map(),card=invitation(session,"anon");
  if(state.peers.some(p=>p.jobs.length)){
    for(const token of live.book.ownReputationV2?.anon??[]){
      const {event}=await inspectReputationV2HistoricalEvent(token,"anon",card);
      guard();
      const key=event.kind+"/"+event.id;
      if(!grouped.has(key))grouped.set(key,[]);
      grouped.get(key).push(token);
    }
  }
  // Одно окно при запуске. Специально не обновляем его по таймеру.
  // Для больших групп оставляем обычную встречу без дополнительных служб.
  const slot=state.peers.filter(p=>p.own).length<=2?Math.floor(now/60):undefined;
  for(const [index,p] of state.peers.entries()){
    if(p.own){
      if(activeOwnPair(session,p)){
        const keys=await ownTorMeeting(session,p.device,slot);
        guard();
        routes.push({index,deviceSync:true,expires:now+86400,meet:{...keys,listen:session.deviceIds.anon<p.device},jobs:[]});
      }
      continue;
    }
    if(!p.remote && !p.meeting)continue;
    try{
      let meet;
      if(p.meeting===true){
        check(p.local?.expires>now && p.local.generation===p.generation && p.offer);
        const keys=await contactMeetingKeys(session,peerCard(live,p),p.device);
        meet={...keys,listen:session.deviceIds.anon<p.device,offer:p.offer};
        guard();
        if(!p.remote){
          routes.push({index,expires:p.local.expires,meet,jobs:[]});
          continue;
        }
      }
      const remote=await getRemote(session,live,p,now);
      const jobs=[];
      for(const j of p.jobs){
        guard();
        if(j.kind==="community"){
          if(!p.cards||await digest(j.token)!==j.hash)continue;
          const other=live.cards.anon.find(x=>x.id===p.issuer);
          const body=await roomExchange(session,"anon",other,p.device,true,j.token,true);
          if(body.tag!==j.id||!!j.ballot!==(body.kind==="ballot"))continue;
          if(body.kind==="mirror"){
            if(!await mirrorAllowed(session,live,state,p,body,true).catch(()=>false))continue;
          }else if(!await roomAllowed(session,p,other,body).catch(()=>false))continue;
          if(j.saved)receipts.add(j);
          else jobs.push({hash:j.hash,token:j.token});
          continue;
        }
        const key=j.kind+"/"+j.id,events=grouped.get(key);
        if(!events)continue;
        if(!versions.has(key)){
          const token=reputationGraphBundle(events);
          const {result}=await inspectReputationGraph(token,"anon",card);
          const mark=live.book.reputation?.anon.find(item=>same(item,j))?.mark??null;
          versions.set(key,["active","revoked"].includes(result.state)&&result.mark===mark?
            {token,hash:await digest(token)}:null);
        }
        const version=versions.get(key);
        if(!version||version.hash!==j.hash)continue;
        if(j.saved)receipts.add(j);
        else jobs.push(version);
      }
      routes.push({index,meet,local:p.local,host:remote.route.onion,cert:remote.certificate,
        ...(p.cards===true && card.length<=1048576?{
          attachmentPeer:await digest("AltNet attachment peer v1:"+p.issuer+":"+p.device),
          showcase:{token:card,items:session.personas.anon.showcase?.items.map(i=>i.cid)??[]},
          knownItems:live.cards.anon.find(x=>x.id===p.issuer)?.showcase?.items.map(i=>i.cid)??[],
        }:{}),
        auth:remote.clientAuth.privateKey,expires:Math.min(p.local.expires,remote.route.expires),jobs});
    }catch{ /* Отозванная карточка не должна останавливать остальные маршруты. */ }
    guard();
  }
  return routes;
}
// Разрешено только продолжение уже проверенной истории того же владельца.
// Нельзя добавить новый контакт, воскресить удалённый или подменить доверие.
export async function receiveShowcase(session,row,state,event,signal){
  const p=state.peers[event.index];
  check(p?.cards===true && !p.own && p.issuer!==session.personas.anon.id &&
    typeof event.token==="string" && event.token.length<=1048576 && await digest(event.token)===event.hash);
  const live=await readBook(session,row);
  await getRemote(session,live,p,seconds());
  const previous=peerCard(live,p);
  const fresh=await updateInvitation(previous,event.token,"anon");
  check(fresh.id===p.issuer && !fresh.air);
  const cids=fresh.showcase?.items.map(item=>item.cid)??[];
  signal.throwIfAborted();
  if(previous===event.token)return {row,cids,restart:false};
  const anon=live.book.anon.map(contact=>contact.token===previous?{...contact,token:event.token}:contact);
  const book=await sealAccountData(session,JSON.stringify({anon,fast:live.book.fast}));
  const next={...row,revision:row.revision+1,book};
  await readBook(session,next);
  const revoked=live.cards.anon.find(c=>c.id===p.issuer).devices.some(d=>
    !d.revoked && !fresh.devices.some(active=>active.id===d.id && !active.revoked));
  let restart=false;
  for(const other of state.peers){
    if(other.issuer===p.issuer && other.local && !fresh.devices.some(d=>d.id===other.device&&!d.revoked)){
      disconnect(other);
      restart=true;
    }
  }
  signal.throwIfAborted();
  return {row:next,cids,restart,revoked};
}
export async function applyMailEvent(session,row,state,event,signal){
  const p=state.peers[event.index];
  check(p && !p.own && hex(event.hash));
  const live=await readBook(session,row),now=seconds();
  if(event.type==="intro"){
    check(p.meeting===true && typeof event.token==="string" && event.token.length<=60000 &&
      await digest(event.token)===event.hash && (!p.remote || event.token===p.remote));
    const changed=await acceptIntro(session,peerCard(live,p),p,event.token,now);
    signal.throwIfAborted();
    if(!changed)return null;
    if(session.deviceIds.anon>p.device)delete p.meeting;
    return row;
  }
  await getRemote(session,live,p,now);
  signal.throwIfAborted();
  if(event.type==="channel"){
    // Вызов только из открытой панели. Фоновая отправка не может создать
    // разрешение, сменить сервер, получателя, тип документа, роль или эпоху.
    check(p.cards===true&&typeof event.token==="string"&&event.token.length<=60000&&await digest(event.token)===event.hash);
    const other=live.cards.anon.find(x=>x.id===p.issuer);
    const body=await roomExchange(session,"anon",other,p.device,true,event.token,true);
    const job=p.jobs.find(j=>j.kind==="community"&&j.id===body.tag&&j.automatic);
    check(job&&await digest(job.token)===job.hash);
    const prior=await roomExchange(session,"anon",other,p.device,true,job.token,true);
    check(prior.kind===body.kind&&prior.tag===body.tag&&prior.epoch===body.epoch&&prior.seq<=body.seq);
    if(body.kind==="discovery"){
      check(!body.end&&!prior.end&&!body.hello);
    }else if(body.kind==="mirror"){
      check(!body.end&&!prior.end&&prior.target===body.target&&prior.root.id===body.root.id&&prior.root.device===body.root.device&&
        await mirrorAllowed(session,live,state,p,body,true));
    }else if(body.kind==="board"){
      // Одобрение фоновой доставки обычной ленты не разрешает передачу владения.
      check(!body.offer&&!prior.offer&&isPrimaryAccount(session)&&!!body.group===!!prior.group&&await roomAllowed(session,p,other,body)&&body.role===prior.role&&
        body.chat!==undefined&&body.chat>=prior.chat);
    }else{
      check(body.kind==="chat"&&!body.quit&&!body.claim&&await roomAllowed(session,p,other,body));
    }
    signal.throwIfAborted();
    if(prior.seq===body.seq){
      check(JSON.stringify(prior)===JSON.stringify(body));
      return null;
    }
    check(job.saved);
    Object.assign(job,{token:event.token,hash:event.hash,saved:false});
    return row;
  }
  if(event.type==="introAck"){
    check(p.meeting===true && session.deviceIds.anon<p.device && await digest(p.offer)===event.hash);
    delete p.meeting;
    return row;
  }
  // Доставка через настоящий парный маршрут тоже подтверждает получение
  // обоих конвертов, если квитанция привязки потерялась при разрыве.
  delete p.meeting;
  if(event.type==="saved"){
    const job=p.jobs.find(j=>j.hash===event.hash);
    check(job && !job.saved);
    job.saved=true;
    return row;
  }
  check(event.type==="incoming");
  if(event.token?.startsWith("alt://community/v1/")){
    check(p.cards===true&&await digest(event.token)===event.hash);
    const other=live.cards.anon.find(x=>x.id===p.issuer);
    const body=await roomExchange(session,"anon",other,p.device,false,event.token,true);
    const {tag,kind,seq}=body;
    if(kind==="ticket")return null;
    if(kind==="discovery"){
      const enabled=p.jobs.find(j=>j.kind==="community"&&j.id===tag&&j.automatic);
      if(!enabled||seq>Date.now()+120000||seq<Date.now()-259200000)return null;
      const previous=await roomExchange(session,"anon",other,p.device,true,enabled.token,true);
      if(previous.kind!=="discovery"||previous.end)return null;
    }
    if(kind==="mirror"){
      if(!await mirrorAllowed(session,live,state,p,body,false))return null;
      if(body.entries.length||body.copies.length||body.parcel){
        const approved=p.jobs.find(j=>j.kind==="community"&&j.id===tag&&j.automatic);
        if(!approved)return null;
        const prior=await roomExchange(session,"anon",other,p.device,true,approved.token);
        if(prior.kind!=="mirror"||prior.target!==body.epoch||prior.epoch!==body.target||
          prior.root.id!==body.root.id||prior.root.device!==body.root.device)return null;
      }
    }
    signal.throwIfAborted();
    const letters=p.letters??[],old=letters.find(x=>x.tag===tag&&x.kind===kind);
    if(old&&old.seq>=seq)return row;
    if(kind==="mirror"&&body.end)p.jobs=p.jobs.filter(j=>j.kind!=="community"||j.id!==tag);
    check(old||letters.length<12);
    p.letters=[...letters.filter(x=>x!==old),{tag,kind,seq,token:event.token}];
    check(state.peers.reduce((sum,peer)=>sum+(peer.letters??[]).reduce((n,l)=>n+l.token.length,0),0)<=786432);
    return row;
  }
  const {next,wireId}=await prepareAnonymousReputationMerge(session,row,
    {sender:p.issuer,device:p.device,id:event.hash,token:event.token},signal);
  check(event.hash===wireId);
  return next??row;
}
