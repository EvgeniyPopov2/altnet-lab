/** Подпись охватывает контакты и необязательную страницу истории в том же зашифрованном пакете. */
import {digest,fields,open,readUnverified,requireValue,seal,unpack,verify} from "./accountCrypto";
import {base64url} from "jose";
import {history,type Profile} from "./accountRoster";
import {evaluateDeviceSync} from "./deviceSync";
import {validateReputationEvents} from "./reputationGraph";
import {inspectReputationV2HistoricalEvent,evaluateReputationV2} from "./reputationV2";

const PREFIX="alt-device-sync-v2.", JWE="altnet-own-device-packet-v2+jwe";
const CARD="alt://contact/v1/", MAX_DOCS=1024, MAX_BYTES=2*1024*1024;
export const DEVICE_SYNC_PACKET_TYPE="altnet-own-device-packet-v2+jws";
const pin=/^[a-f0-9]{64}$/;
export type DeviceSyncClaims={v:2;profile:Profile;owner:string;sender:string;recipient:string;card:string;documents:string};

export function validateDeviceSyncClaims(raw:unknown):asserts raw is DeviceSyncClaims {
  fields(raw,["v","profile","owner","sender","recipient","card","documents"]);
  const c=raw as DeviceSyncClaims;
  requireValue(c.v===2 && (c.profile==="anon"||c.profile==="fast") &&
    [c.owner,c.sender,c.recipient,c.card,c.documents].every(v=>typeof v==="string" && pin.test(v)) && c.sender!==c.recipient);
}
function validDocuments(documents:readonly string[]) {
  requireValue(Array.isArray(documents) && documents.length<=MAX_DOCS && documents.every(d=>typeof d==="string"));
  requireValue(documents.reduce((n,d)=>n+d.length,0)<=MAX_BYTES);
  // Hash a unique, sorted representation; no duplicate changes a signature.
  return [...new Set(documents)].sort();
}
function validKey(key:Uint8Array) { requireValue(key instanceof Uint8Array && key.length===32); }
async function validateOwnHistory(profile:Profile,card:string,historyDocs:readonly string[]) {
  const own=await history(card,profile),source=await validateReputationEvents(profile==="anon"?{anon:historyDocs,fast:[]}:{anon:[],fast:historyDocs});
  const groups=new Map<string,{kind:"person"|"content";id:string;events:string[]}>();
  for(const token of source[profile]) {
    const {event}=await inspectReputationV2HistoricalEvent(token,profile,card);
    requireValue(event.issuer===own.persona.id,"История принадлежит другой персоне.");
    const key=event.kind+":"+event.id;
    if(!groups.has(key))groups.set(key,{kind:event.kind,id:event.id,events:[]});
    groups.get(key)!.events.push(token);
  }
  for(const group of groups.values()) {
    const state=await evaluateReputationV2(profile,card,group,group.events);
    requireValue(state.state!=="incomplete" && state.state!=="empty","Неполная история оценок.");
  }
  return [...source[profile]].sort();
}
function validCompact(value:string) {
  const parts=value.split("."); requireValue(parts.length===5 && parts[1]==="");
  for(const part of [parts[0],parts[2],parts[3],parts[4]])
    requireValue(/^[A-Za-z0-9_-]+$/.test(part) && base64url.encode(base64url.decode(part))===part,
      "Неканонический зашифрованный пакет.");
}

/** Секрет должен быть выведен только для пары действующих устройств выбранного профиля. */
export async function sealDeviceSyncPacket(profile:Profile,card:string,sender:string,recipient:string,
  documents:readonly string[],key:Uint8Array,signer:(claims:DeviceSyncClaims)=>Promise<string>,ownHistory:readonly string[]=[],space?:unknown) {
  validKey(key); requireValue(Array.isArray(unpack(CARD,card)));
  const owner=await history(card,profile);
  requireValue(sender!==recipient && owner.roster.devices.some(d=>d.id===sender && !d.revoked) &&
    owner.roster.devices.some(d=>d.id===recipient && !d.revoked));
  const ordered=validDocuments(documents);
  const ownEvents=await validateOwnHistory(profile,card,ownHistory);
  // Reject malformed, forged or cross-profile events before producing a packet.
  await evaluateDeviceSync(profile,card,ordered);
  const addition=space===undefined?{}:{space};
  const claims:DeviceSyncClaims={v:2,profile,owner:owner.persona.id,sender,recipient,card:await digest(card),documents:await digest(JSON.stringify({events:ordered,own:ownEvents,...addition}))};
  validateDeviceSyncClaims(claims);
  const signature=await signer(claims);
  const senderKey=owner.roster.devices.find(d=>d.id===sender)!.key;
  const signed=await verify(DEVICE_SYNC_PACKET_TYPE,signature,senderKey);
  requireValue(JSON.stringify(readUnverified(signature))===JSON.stringify(claims) && JSON.stringify(signed)===JSON.stringify(claims));
  const secret=Uint8Array.from(key);
  try {return PREFIX+await seal(JWE,JSON.stringify({card,documents:ordered,own:ownEvents,...addition,signature}),secret);}
  finally {secret.fill(0);}
}

/**
 * Проверка не фиксирует пакет. Необходимо атомарно сверить локальный профиль,
 * карточку и объединённую полную историю перед подтверждением доставки.
 */
export async function inspectDeviceSyncEnvelope(token:string,profile:Profile,currentCard:string,recipient:string,key:Uint8Array) {
  validKey(key);
  if(typeof token==="string" && token.startsWith("alt-device-sync-v1."))
    throw Error("Пробный пакет старой версии не поддерживается. Подготовьте новый пакет на обновлённом устройстве.");
  requireValue(typeof token==="string" && token.startsWith(PREFIX) && token.length<=4*1024*1024 && Array.isArray(unpack(CARD,currentCard)));
  validCompact(token.slice(PREFIX.length));
  const secret=Uint8Array.from(key); let data:unknown;
  try {data=JSON.parse(await open(JWE,token.slice(PREFIX.length),secret));}
  finally {secret.fill(0);}
  const addition=data&&typeof data==="object"&&"space" in data?{space:data.space}:{};
  fields(data,["card","documents","own","signature",...Object.keys(addition)]);
  requireValue(typeof data.card==="string" && Array.isArray(data.documents) && Array.isArray(data.own) && typeof data.signature==="string" && Array.isArray(unpack(CARD,data.card)));
  const ordered=validDocuments(data.documents);
  requireValue(JSON.stringify(ordered)===JSON.stringify(data.documents));
  const prior=await history(data.card,profile),current=await history(currentCard,profile);
  requireValue(current.persona.id===prior.persona.id,"Карточка другого профиля.");
  const newer=prior.chain.length>current.chain.length;
  requireValue(newer ? current.chain.every((v,i)=>v===prior.chain[i]) :
    prior.chain.every((v,i)=>v===current.chain[i]),"История собственного профиля расходится.");
  const effectiveCard=newer?data.card:currentCard,effective=newer?prior:current;
  const candidate=readUnverified(data.signature); validateDeviceSyncClaims(candidate);
  requireValue(candidate.profile===profile && candidate.owner===current.persona.id && candidate.recipient===recipient &&
    candidate.card===await digest(data.card));
  const sender=prior.roster.devices.find(d=>d.id===candidate.sender && !d.revoked);
  // A new device cannot introduce itself: the sender must already be trusted
  // locally and remain active in the signed successor, as must the receiver.
  requireValue(sender && current.roster.devices.some(d=>d.id===sender.id && d.key===sender.key && !d.revoked) &&
    effective.roster.devices.some(d=>d.id===sender.id && d.key===sender.key && !d.revoked) &&
    current.roster.devices.some(d=>d.id===recipient && !d.revoked) &&
    effective.roster.devices.some(d=>d.id===recipient && !d.revoked),"Устройство отозвано. Локальные данные сохранены.");
  const verified=await verify(DEVICE_SYNC_PACKET_TYPE,data.signature,sender.key); validateDeviceSyncClaims(verified);
  requireValue(JSON.stringify(candidate)===JSON.stringify(verified));
  const ownEvents=validDocuments(data.own);
  requireValue(JSON.stringify(ownEvents)===JSON.stringify(data.own) && candidate.documents===await digest(JSON.stringify({events:ordered,own:ownEvents,...addition})));
  return {...addition,sender:sender.id,documents:ordered,ownHistory:ownEvents,updatedCard:newer?data.card:null,effectiveCard};
}
export async function openDeviceSyncPacket(token:string,profile:Profile,currentCard:string,recipient:string,key:Uint8Array) {
  const verified=await inspectDeviceSyncEnvelope(token,profile,currentCard,recipient,key);
  const {sender,documents:ordered,ownHistory,updatedCard,effectiveCard}=verified;
  const ownEvents=await validateOwnHistory(profile,effectiveCard,ownHistory);
  const entries=await evaluateDeviceSync(profile,effectiveCard,ordered);
  return {sender,documents:ordered,ownHistory:ownEvents,entries,updatedCard,...("space" in verified?{space:verified.space}:{})};
}
