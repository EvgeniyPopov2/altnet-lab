/**
 * Причинный журнал своих устройств. Вызывающая сторона обязана атомарно хранить полную
 * проверенную историю и перепроверять текущую карточку перед фиксацией.
 */
import {binaryString,digest,envelope,fields,random,readUnverified,requireValue,unpack,verify} from "./accountCrypto";
import {history,type History,type Profile} from "./accountRoster";
import {reputationId,validateReputation,type ReputationMark} from "./reputation";

const PREFIX="alt://device-sync/event/v1/", CONTACT="alt://contact/v1/";
export const DEVICE_SYNC_EVENT_TYPE="altnet-own-device-event-v1+jws";
const pin=/^[a-f0-9]{64}$/;
const MAX_EVENTS=1024, MAX_DOCUMENT=250000, MAX_TOTAL=4*1024*1024, MAX_PARENTS=32;

export type DeviceSyncKind="contact"|"person"|"content"|"received";
export type DeviceSyncValue={token:string;trustedSince:number}|{mark:ReputationMark;label:string}|{sender:string;token:string}|null;
export type DeviceSyncEvent={v:1;profile:Profile;owner:string;device:string;card:string;
  kind:DeviceSyncKind;target:string;value:DeviceSyncValue;parents:string[];nonce:string};
export type DeviceSyncKey={kind:DeviceSyncKind;target:string};
export type DeviceSyncEntry=DeviceSyncKey & {state:"active"|"deleted"|"conflict"|"incomplete";
  value:DeviceSyncValue;heads:string[];missing:string[]};
function normalized(value:DeviceSyncValue) {
  if(value===null)return null;
  if("sender" in value)return {sender:value.sender,token:value.token};
  return "token" in value?{token:value.token,trustedSince:value.trustedSince}:{mark:value.mark,label:value.label};
}

function validKey(kind:unknown,target:unknown):asserts kind is DeviceSyncKind {
  requireValue((kind==="contact"||kind==="person"||kind==="content"||kind==="received") && typeof target==="string");
  if(kind==="contact"||kind==="received") requireValue(pin.test(target));
  else requireValue(reputationId(kind,target)===target);
}
export function validateDeviceSyncEvent(value:unknown):asserts value is DeviceSyncEvent {
  fields(value,["v","profile","owner","device","card","kind","target","value","parents","nonce"]);
  const e=value as DeviceSyncEvent;
  requireValue(e.v===1 && (e.profile==="anon"||e.profile==="fast") &&
    [e.owner,e.device,e.card].every(v=>typeof v==="string" && pin.test(v)));
  validKey(e.kind,e.target);
  requireValue(e.kind!=="person" || e.target!==e.owner,"Нельзя оценить собственный профиль.");
  requireValue(Array.isArray(e.parents) && e.parents.length<=MAX_PARENTS &&
    e.parents.every((p,i)=>typeof p==="string" && pin.test(p) && (i===0||e.parents[i-1]<p)));
  binaryString(e.nonce,32);
  if(e.value===null)return;
  if(e.kind==="contact") {
    fields(e.value,["token","trustedSince"]);
    const contact=e.value as {token:string;trustedSince:number};
    requireValue(typeof contact.token==="string" && contact.token.length<=MAX_DOCUMENT &&
      Number.isSafeInteger(contact.trustedSince) && contact.trustedSince>=0);
  } else if(e.kind==="received") {
    fields(e.value,["sender","token"]);
    const item=e.value as {sender:string;token:string};
    requireValue(typeof item.sender==="string" && pin.test(item.sender) && item.sender!==e.owner && typeof item.token==="string" && item.token.length<=60000 &&
      (item.token.startsWith("alt://reputation/v1/") || item.token.startsWith("alt://reputation/v2/")));
  } else {
    fields(e.value,["mark","label"]);
    // Reuse product limits, canonical IDs and prohibited control characters.
    validateReputation({anon:[],fast:[{kind:e.kind,id:e.target,...e.value}]});
  }
}

async function validateContact(e:DeviceSyncEvent,readHistory:(card:string,profile:Profile)=>Promise<History>=history) {
  if(e.kind==="received" && e.value!==null) {
    const item=e.value as {sender:string;token:string};
    requireValue(await digest(item.token)===e.target);
    if(item.token.startsWith("alt://reputation/v1/")) {
      const {inspectReputationStatement}=await import("./reputationStatement");
      requireValue((await inspectReputationStatement(item.token,e.profile)).issuer===item.sender);
    } else {
      const {inspectReputationV2HistoricalEvent}=await import("./reputationV2");
      const wrapper=unpack("alt://reputation/v2/",item.token);fields(wrapper,["card","signature"]);
      requireValue(typeof wrapper.card==="string" && (await inspectReputationV2HistoricalEvent(item.token,e.profile,wrapper.card)).event.issuer===item.sender);
    }
    return;
  }
  if(e.kind!=="contact" || e.value===null)return;
  const value=e.value as {token:string;trustedSince:number};
  const contact=await readHistory(value.token,e.profile);
  requireValue(contact.persona.id===e.target && contact.persona.id!==e.owner,"Карточка контакта не соответствует записи.");
}

/** Подписывает одно событие устройства; подписывающая функция принадлежит открытой учётной записи. */
export async function makeDeviceSyncEvent(card:string,device:string,key:DeviceSyncKey,value:DeviceSyncValue,
  parents:readonly string[],signer:(event:DeviceSyncEvent)=>Promise<string>) {
  requireValue(Array.isArray(unpack(CONTACT,card)),"Карточка с сетевым адресом не допускается.");
  const owner=await history(card);
  requireValue(owner.roster.devices.some(d=>d.id===device && !d.revoked));
  const event:DeviceSyncEvent={v:1,profile:owner.roster.profile,owner:owner.persona.id,device,card:await digest(card),
    kind:key.kind,target:key.target,value,parents:[...parents],nonce:random()};
  validateDeviceSyncEvent(event); await validateContact(event);
  const signature=await signer(event);
  const token=envelope(PREFIX,{card,signature});
  requireValue(token.length<=MAX_DOCUMENT);
  return token;
}

async function inspectEvent(token:string,profile:Profile,currentCard:string,readHistory:(card:string,profile:Profile)=>Promise<History>,
  localRevocations?:Set<string>) {
  requireValue(typeof token==="string" && token.length<=MAX_DOCUMENT);
  const wrapper=unpack(PREFIX,token);
  fields(wrapper,["card","signature"]);
  requireValue(typeof wrapper.card==="string" && typeof wrapper.signature==="string" &&
    envelope(PREFIX,{card:wrapper.card,signature:wrapper.signature})===token,"Неканоническая оболочка события.");
  requireValue(Array.isArray(unpack(CONTACT,wrapper.card)) && Array.isArray(unpack(CONTACT,currentCard)));
  const old=await readHistory(wrapper.card,profile),current=await readHistory(currentCard,profile);
  const untrusted=readUnverified(wrapper.signature); validateDeviceSyncEvent(untrusted);
  requireValue(untrusted.profile===profile && untrusted.owner===old.persona.id && untrusted.card===await digest(wrapper.card));
  requireValue(current.persona.id===old.persona.id && current.chain.length>=old.chain.length &&
    old.chain.every((v,i)=>v===current.chain[i]),"История устройств устарела или расходится.");
  const device=old.roster.devices.find(d=>d.id===untrusted.device && !d.revoked);
  const known=device && current.roster.devices.find(d=>d.id===device.id && d.key===device.key);
  requireValue(device && known && (!known.revoked || localRevocations),
    "Устройство события отозвано или не подтверждено.");
  const event=await verify(DEVICE_SYNC_EVENT_TYPE,wrapper.signature,device.key);
  validateDeviceSyncEvent(event); await validateContact(event,readHistory);
  const hash=await digest(token);
  if(known.revoked)localRevocations?.add(hash);
  return {event,hash};
}
export async function validateDeviceSyncEventContact(event:DeviceSyncEvent) {await validateContact(event);}
export async function inspectDeviceSyncEvent(token:string,profile:Profile,currentCard:string) {
  return inspectEvent(token,profile,currentCard,history);
}

/**
 * Слияние не использует часы и порядок доставки. Независимые ветви не
 * перезаписывают друг друга; удаление сохраняется отдельной подписанной головой.
 * Откат хранилища и неизвестная локальному устройству ветвь не обнаруживаются.
 */
export async function evaluateDeviceSync(profile:Profile,currentCard:string,documents:readonly string[],signal?:AbortSignal) {
  return (await evaluateJournal(profile,currentCard,documents,signal)).entries;
}

async function evaluateJournal(profile:Profile,currentCard:string,documents:readonly string[],signal?:AbortSignal,localRevocations?:Set<string>) {
  requireValue(Array.isArray(documents) && documents.length<=MAX_EVENTS);
  const nodes=new Map<string,DeviceSyncEvent>(); let total=0;
  const cache=new Map<string,Promise<History>>(); let cardWork=0;
  const readHistory=(card:string,requested:Profile)=>{
    let result=cache.get(card);
    if(!result) {
      const packed=unpack(CONTACT,card);
      const chain=Array.isArray(packed)?packed:(packed && typeof packed==="object" && "chain" in packed)?packed.chain:undefined;
      requireValue(Array.isArray(chain) && chain.length>0);
      cardWork+=chain.length; requireValue(cardWork<=512,"Слишком большая суммарная история карточек.");
      result=history(card,requested); cache.set(card,result);
    }
    return result;
  };
  for(const token of new Set(documents)) {
    signal?.throwIfAborted();
    requireValue(typeof token==="string" && token.length<=MAX_DOCUMENT);
    total+=token.length; requireValue(total<=MAX_TOTAL);
    const {event,hash}=await inspectEvent(token,profile,currentCard,readHistory,localRevocations);
    signal?.throwIfAborted(); nodes.set(hash,event);
  }
  const grouped=new Map<string,{key:DeviceSyncKey;events:Map<string,DeviceSyncEvent>}>();
  for(const [hash,event] of nodes) {
    const id=event.kind+":"+event.target;
    if(!grouped.has(id))grouped.set(id,{key:{kind:event.kind,target:event.target},events:new Map()});
    grouped.get(id)!.events.set(hash,event);
  }
  const result:DeviceSyncEntry[]=[];
  for(const {key,events} of grouped.values()) {
    const referenced=new Set<string>(),missing=new Set<string>();
    for(const [hash,event] of events) for(const parent of event.parents) {
      requireValue(parent!==hash);
      // A reference to another object's event must not suppress a valid head.
      requireValue(!nodes.has(parent)||events.has(parent),"Родитель относится к другой записи.");
      referenced.add(parent); if(!events.has(parent))missing.add(parent);
    }
    const heads=[...events.keys()].filter(h=>!referenced.has(h)).sort();
    const done=new Set<string>(),visiting=new Set<string>();
    const visit=(hash:string)=>{
      if(done.has(hash))return;
      requireValue(!visiting.has(hash),"Цикл истории синхронизации."); visiting.add(hash);
      for(const parent of events.get(hash)!.parents)if(events.has(parent))visit(parent);
      visiting.delete(hash);done.add(hash);
    };
    for(const hash of events.keys())visit(hash);
    if(missing.size)result.push({...key,state:"incomplete",value:null,heads,missing:[...missing].sort()});
    else {
      const value=events.get(heads[0])!.value;
      // Independently signed identical values can represent the same initial
      // copy. Keep every head so the next change descends from all of them.
      if(heads.some(h=>JSON.stringify(normalized(events.get(h)!.value))!==JSON.stringify(normalized(value))))
        result.push({...key,state:"conflict",value:null,heads,missing:[]});
      else result.push({...key,state:value===null?"deleted":"active",value,heads,missing:[]});
    }
  }
  return {nodes,entries:result.sort((a,b)=>(a.kind+":"+a.target).localeCompare(b.kind+":"+b.target))};
}

/**
 * Only for the authenticated journal already committed on this device. Never
 * pass packet documents here. Recheck every historical signature and prefix.
 * Keep unaffected ancestors and re-attest each affected branch, including
 * deletions and concurrent heads. Missing history must never become a root.
 */
export async function renewStoredDeviceEvents(profile:Profile,card:string,device:string,stored:readonly string[],
  signer:(event:DeviceSyncEvent)=>Promise<string>,signal:AbortSignal) {
  const revoked=new Set<string>();
  const {nodes,entries}=await evaluateJournal(profile,card,stored,signal,revoked);
  if(!revoked.size)return null;
  requireValue(entries.every(e=>e.state!=="incomplete"),"Восстановите недостающие записи перед обновлением истории.");
  const replacements=new Map<string,string>(),result:string[]=[];
  const pending=new Map(nodes);
  while(pending.size) {
    const count=pending.size;
    for(const [hash,event] of pending) {
      signal.throwIfAborted();
      if(event.parents.some(p=>pending.has(p)))continue;
      pending.delete(hash);
      if(!revoked.has(hash) && !event.parents.some(p=>replacements.has(p)))continue;
      const parents=event.parents.map(p=>replacements.get(p)??p).sort();
      const token=await makeDeviceSyncEvent(card,device,event,event.value,parents,signer);
      replacements.set(hash,await digest(token));
      result.push(token);
    }
    requireValue(pending.size<count);
  }
  for(const token of stored)if(!replacements.has(await digest(token)))result.push(token);
  const checked=await evaluateDeviceSync(profile,card,result,signal);
  requireValue(checked.length===entries.length && entries.every((before,i)=>{
    const after=checked[i];
    return after.kind===before.kind && after.target===before.target && after.state===before.state &&
      JSON.stringify(normalized(after.value))===JSON.stringify(normalized(before.value)) &&
      JSON.stringify(after.heads)===JSON.stringify(before.heads.map(h=>replacements.get(h)??h).sort());
  }),"История изменилась во время отзыва.");
  return result.sort();
}
