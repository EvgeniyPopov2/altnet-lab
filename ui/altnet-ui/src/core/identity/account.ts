import type {Destination,FinishHelp,RecoveryMode} from "./recoveryParts";
import { attachmentCrypto } from "./attachmentCrypto";
import { base64url } from "jose";
import { binaryString, boundedText, digest, envelope, fields, fingerprint, headerOf, hexFingerprint, keypair, lockOf, open, passwordLock, random, readUnverified, record, recoveryKey, requireValue, seal, sign, unpack, verify } from "./accountCrypto";
import type { Lock, SecretKey } from "./accountCrypto";
import { AIR_ROUTE, type AirEndpoint, card, device, history, profiles, signedCard, updateInvitation, validateLabels } from "./accountRoster";
import type { Device, Persona, Profile, Roster } from "./accountRoster";
import {makeIntroduction,type Challenge,type Introduction} from "./mailIntroduction";
import {validMailName} from "./mailClaim";
import {signNameVote,type NameVote} from "./nameVote";
import {showcase,type Showcase} from "./profileShowcase";
import {makeReputationStatement, REPUTATION_STATEMENT_TYPE} from "./reputationStatement";
import {makeReputationV2Event, REPUTATION_V2_TYPE, type ReputationV2Subject} from "./reputationV2";
import type {ReputationMark} from "./reputation";
import type {ReputationEntry} from "./reputation";
export { confirmInvitation, inspectInvitation, updateInvitation } from "./accountRoster";
export type { Device, Persona, Profile, VerifiedInvite } from "./accountRoster";

const VAULT="altnet-account-v1+jwe", BACKUP="altnet-recovery-v1+jwe", CAPSULE="altnet-offline-roots-v1+jwe";
const PENDING="altnet-enrollment-pending-v1+jwe", DATA="altnet-account-data-v1+jwe";
const TRANSFER="altnet-enrollment-transfer-v1+jwe";
const REPUTATION_DATA="altnet-account-reputation-v1+jwe";
const REQUEST_PRIVATE="alt-enroll-v2.", RESPONSE_PRIVATE="alt-approved-v2.";
const REQUEST_SEAL="altnet-enrollment-request-v2+jwe", RESPONSE_SEAL="altnet-enrollment-response-v2+jwe";
const REQUEST="alt-enroll-v1.", RESPONSE="alt-approved-v1.", ENROLL_SIGNATURE="altnet-device-enroll+jws", APPROVAL="altnet-enrollment-approval+jws";
type Both<T> = Record<Profile,T>;
type Local = {v:1; pairs?:Both<string>[]; successions?:Both<string[]>; nameAuthority?:Both<string>; cards:Both<string>; keys:Both<SecretKey>; writers:Both<SecretKey>|null; capsule:string|null; storageKey:string};
export type AccountSession = {personas:Both<Persona>; deviceIds:Both<string>};
export type AccountResult = {session:AccountSession; vault:string};
type Private = {local:Local; lock:Lock};
const secrets = new WeakMap<AccountSession,Private>();

function owned(session:AccountSession) {
  const value=secrets.get(session); requireValue(value,"Сначала разблокируйте учётную запись."); return value;
}
export function lockAccount(session:AccountSession) { secrets.delete(session); }
async function both<T>(fn:(p:Profile)=>Promise<T>):Promise<Both<T>> {
  const [anon,fast]=await Promise.all([fn("anon"),fn("fast")]); return {anon,fast};
}
function deepFreeze<T>(data:T):T {
  if (data && typeof data==="object" && !Object.isFrozen(data)) {
    Object.values(data).forEach(deepFreeze); Object.freeze(data);
  }
  return data;
}
async function sessionFor(local:Local, lock:Lock):Promise<AccountSession> {
  requireValue(local.v===1);
  binaryString(local.storageKey,32);
  const {ed25519}=await import("@noble/curves/ed25519.js");
  const checkKeyPair=(key:SecretKey)=>{
    binaryString(key.x,32);binaryString(key.d,32);
    const seed=base64url.decode(key.d);
    try {requireValue(base64url.encode(ed25519.getPublicKey(seed))===key.x,"Закрытый ключ не соответствует карточке. Данные сохранены.");}
    finally {seed.fill(0);}
  };
  const docs=await both(p=>history(local.cards[p],p));
  const deviceIds=await both(p=>fingerprint(local.keys[p].x));
  for (const p of profiles) {
    checkKeyPair(local.keys[p]);
    requireValue(docs[p].roster.devices.some(d=>!d.revoked && d.id===deviceIds[p]),"Это устройство отозвано.");
    if(local.successions)await verifySuccession(docs[p].roster.root,local.successions[p],docs[p].roster.writer);
    if (local.writers) { checkKeyPair(local.writers[p]); requireValue(local.writers[p].x===docs[p].roster.writer); }
  }
  requireValue(docs.fast.roster.root!==docs.anon.roster.root && deviceIds.fast!==deviceIds.anon);
  const session=deepFreeze({personas:{anon:docs.anon.persona,fast:docs.fast.persona},deviceIds});
  secrets.set(session,{local,lock});
  return session;
}
async function result(local:Local,lock:Lock):Promise<AccountResult> {
  const [session,vault]=await Promise.all([sessionFor(local,lock),seal(VAULT,JSON.stringify(local),lock.key,lock.salt)]);
  return {session,vault};
}
function primary(session:AccountSession) {
  const {local,lock}=owned(session);
  requireValue(local.writers && local.capsule,"Это действие выполняется на основном устройстве.");
  return {local,lock,writers:local.writers,capsule:local.capsule};
}
export function isPrimaryAccount(session:AccountSession) { return Boolean(owned(session).local.writers); }
/** Experimental native verifier only; never exposes recovery material. */
export function sameOrdinaryRecoveryState(oldSession:AccountSession,newSession:AccountSession) {
  const before=owned(oldSession).local,after=owned(newSession).local;
  return Boolean(before.writers)===Boolean(after.writers) && before.capsule===after.capsule &&
    profiles.every(p=>JSON.stringify(before.successions?.[p])===JSON.stringify(after.successions?.[p]));
}
const NAME_AUTHORITY="altnet-name-authority-v3+jws";
// Корневые ключи остаются в процедуре создания или восстановления профиля.
// Для допуска достаточно подписи открытого ключа основного устройства.
function nameAuthority(roots:Both<SecretKey>,keys:Both<SecretKey>){
  return both(p=>sign(NAME_AUTHORITY,{root:roots[p].x,device:keys[p].x},roots[p]));
}
export async function claimNetworkName(session:AccountSession,profile:Profile,net:string,name:string,automatic=false){
  const {local}=owned(session);
  requireValue(local.writers&&validMailName(name)&&/^[a-f0-9]{64}$/.test(net));
  const key=local.keys[profile];
  const claim={net,name:await digest("altnet-mail-name-v2/"+name),owner:session.personas[profile].id,
    device:key.x,until:Math.floor(Date.now()/1000)+900};
  let token:string;
  if(automatic){
    const authority=local.nameAuthority?.[profile];
    requireValue(authority,"Для старого профиля сначала создайте резервную копию в настройках профиля. Затем повторите регистрацию в этом сеансе.");
    const {roster}=await history(local.cards[profile],profile);
    const cert=await verify(NAME_AUTHORITY,authority,roster.root);
    fields(cert,["root","device"]);
    requireValue(cert.root===roster.root&&cert.device===key.x);
    token=await sign("altnet-name-request-v3+jws",{...claim,authority},key);
  }else token=await sign("altnet-name-request-v2+jws",claim,key);
  owned(session);
  return token;
}
export async function endorseName(session:AccountSession,vote:NameVote){
  const {local}=owned(session);
  const p=vote.profile;
  requireValue(session.personas[p].id===vote.witness&&session.deviceIds[p]===vote.device);
  const token=await signNameVote(vote,local.keys[p]);
  owned(session);
  return token;
}
export async function signMailIntroduction(session:AccountSession,kind:Introduction["kind"],q:Challenge){
  const {local}=owned(session);
  const proof=await makeIntroduction(kind,q,local.cards[q.profile],session.deviceIds[q.profile],local.keys[q.profile]);
  owned(session);
  return proof;
}
export function invitation(session:AccountSession,profile:Profile) { return owned(session).local.cards[profile]; }
/** Изолированный native-QA вызов. peerCard и token должны поступать из
 * доверенного зашифрованного хранилища, не из страницы. Закрытый ключ и
 * clientAuth не возвращаются; перед фактическим pin/использованием вызывающий
 * обязан повторно проверить владельца, карточки, поколение и CAS хранилища.
 * Строки JavaScript нельзя гарантированно стереть из памяти.
 */
export async function inspectAnonymousIntroForNativeQa(session:AccountSession,token:string,peerCard:string,peerDevice:string,now:number) {
  const {local}=owned(session),mod=await import('./anonymousMailboxIntro');
  owned(session);
  const checked=await mod.openAnonymousMailboxIntro(token,local.cards.anon,session.deviceIds.anon,peerCard,peerDevice,now,local.keys.anon);
  owned(session);
  return {issuer:checked.route.issuer,device:checked.route.device,recipient:checked.recipient,
    recipientDevice:checked.recipientDevice,onion:checked.route.onion,generation:checked.route.generation,
    issued:checked.route.issued,expires:checked.route.expires,certificate:checked.certificate,
    senderCardHash:checked.senderCardHash,recipientCardHash:checked.recipientCardHash,signatureHash:checked.signatureHash};
}
// Только для привилегированного модуля доставки. В интерфейсе панели
// этих методов нет. Закрытый ключ устройства не передаётся транспорту.
export async function contactMeetingKeys(session:AccountSession,peerCard:string,device:string) {
  const {local}=owned(session),mod=await import("./anonymousMailboxIntro");
  const keys=await mod.anonymousMeetingKeys(local.cards.anon,local.keys.anon,peerCard,device);
  owned(session);
  return keys;
}
export async function ownTorMeeting(session:AccountSession,device:string,slot?:number) {
  const {local}=owned(session),{deriveOwnTorMeeting}=await import("./deviceSyncKey");
  const keys=await deriveOwnTorMeeting(local.cards.anon,local.keys.anon,device,slot);
  owned(session);
  return keys;
}
export async function openContactMailbox(session:AccountSession,peerCard:string,device:string,token:string,now:number) {
  const {local}=owned(session),mod=await import("./anonymousMailboxIntro");
  const value=await mod.openAnonymousMailboxIntro(token,local.cards.anon,session.deviceIds.anon,peerCard,device,now,local.keys.anon);
  owned(session);
  return value;
}
export async function sealContactMailbox(session:AccountSession,peerCard:string,device:string,
  endpoint:{host:string;cert:string;auth:{privateKey:string;publicKey:string}},generation:number,now:number,expires:number) {
  const {local}=owned(session),self=session.deviceIds.anon,own=local.cards.anon;
  const route=await import("./anonymousMailboxRoute"),intro=await import("./anonymousMailboxIntro");
  const peer=await history(peerCard,"anon");
  const token=await route.makeAnonymousMailboxRoute(own,self,peer.persona.id,endpoint.host,generation,now,expires,
    async payload=>sign(route.ANONYMOUS_MAILBOX_ROUTE_TYPE,payload,owned(session).local.keys.anon));
  const code=await intro.sealAnonymousMailboxIntro(own,self,peerCard,device,token,endpoint.cert,endpoint.auth,now,
    owned(session).local.keys.anon,async payload=>sign(intro.ANONYMOUS_MAILBOX_INTRO_TYPE,payload,owned(session).local.keys.anon));
  owned(session);
  return code;
}
/** Обновление собственной карточки не даёт устройству права менять её историю. */
export async function advanceOwnCard(session:AccountSession,profile:Profile,token:string) {
  requireValue(profile==="anon" || profile==="fast");
  requireValue(Array.isArray(unpack("alt://contact/v1/",token)),"Нельзя сохранять сетевой маршрут в собственной карточке.");
  const {local,lock}=owned(session),old=await history(local.cards[profile],profile),next=await history(token,profile);
  requireValue(token===card(next.chain,next.presentation) && next.persona.id===old.persona.id && next.chain.length>=old.chain.length &&
    (next.chain.length>old.chain.length || next.presentation===old.presentation) &&
    old.chain.every((v,i)=>v===next.chain[i]),"История собственного профиля расходится или устарела.");
  const self=session.deviceIds[profile],current=old.roster.devices.find(d=>d.id===self && !d.revoked);
  requireValue(current && next.roster.devices.some(d=>d.id===self && d.key===current.key && !d.revoked),
    "Это устройство отозвано. Локальные данные сохранены.");
  if(local.writers) requireValue(local.writers[profile].x===next.roster.writer,"Ключ основного устройства изменился. Локальные данные сохранены.");
  owned(session);
  if(token===local.cards[profile])return {session,vault:undefined};
  return result({...local,cards:{...local.cards,[profile]:token}},lock);
}
export async function signReputationStatement(session:AccountSession,profile:Profile,entry:ReputationEntry) {
  requireValue(profile==="anon" || profile==="fast");
  const {local}=owned(session);
  const token=await makeReputationStatement(local.cards[profile],session.deviceIds[profile],entry,async payload=>{
    owned(session);
    return sign(REPUTATION_STATEMENT_TYPE,payload,local.keys[profile]);
  });
  owned(session);
  return token;
}
export async function signReputationV2(session:AccountSession,profile:Profile,subject:ReputationV2Subject,
  mark:ReputationMark|null,parents:readonly string[]) {
  requireValue(profile==="anon" || profile==="fast");
  const {local}=owned(session);
  const token=await makeReputationV2Event(local.cards[profile],session.deviceIds[profile],subject,mark,parents,
    async payload=>{owned(session);return sign(REPUTATION_V2_TYPE,payload,local.keys[profile]);});
  owned(session);
  return token;
}
export async function airCard(session:AccountSession, endpoint:AirEndpoint) {
  const local=owned(session).local;
  requireValue(endpoint.device===session.deviceIds.fast);
  const {chain,presentation}=await history(local.cards.fast,"fast");
  const air=await sign(AIR_ROUTE,{...endpoint,card:await digest(chain[chain.length-1])},local.keys.fast);
  return envelope("alt://contact/v1/",{chain:presentation?[...chain,presentation]:chain,air});
}
// Only purpose-bound, pair-specific keys leave the unlocked account for the native helper.
export async function fastSyncKeys(session:AccountSession, contacts:Persona[]) {
  const {ed25519,x25519}=await import("@noble/curves/ed25519.js");
  const {local}=owned(session);
  const raw=base64url.decode(local.keys.fast.d);
  const secret=ed25519.utils.toMontgomerySecret(raw);
  raw.fill(0);
  async function derive(material:Uint8Array,context:string) {
    try {
      const key=await crypto.subtle.importKey("raw",Uint8Array.from(material),"HKDF",false,["deriveBits"]);
      const info=new TextEncoder().encode(context);
      return base64url.encode(new Uint8Array(await crypto.subtle.deriveBits({name:"HKDF",hash:"SHA-256",salt:new Uint8Array(32),info},key,256)));
    } finally {material.fill(0);}
  }
  try {
    const own=session.personas.fast.id, self=session.deviceIds.fast;
    const peers=[];
    for(const contact of contacts) {
      requireValue(contact.profile==="fast" && contact.id!==own);
      for(const device of contact.devices.filter(d=>!d.revoked)) {
        const publicKey=ed25519.utils.toMontgomery(base64url.decode(device.key));
        const context=[own+"/"+self,contact.id+"/"+device.id].sort().join("|");
        const key=await derive(x25519.getSharedSecret(secret,publicKey),"AltNet fast contact sync v1|"+context);
        peers.push({id:contact.id,device:device.id,key});
      }
    }
    return {peers,storage:await derive(base64url.decode(local.storageKey),"AltNet fast mailbox storage v1|"+self)};
  } finally {secret.fill(0);}
}
export async function unlockAccount(vault:string,password:string) {
  return unlockWithKey(vault,await lockOf(VAULT,vault,password));
}
export async function unlockWithKey(vault:string,lock:Lock) {
  requireValue(!lock.key.extractable&&headerOf(vault,VAULT,true).salt===lock.salt);
  return sessionFor(JSON.parse(await open(VAULT,vault,lock.key,true)),lock);
}
// Перечитываем результат нативной правки без передачи пароля в панель.
// После смены пароля, восстановления или закрытия старый сеанс непригоден.
export async function reopenEditedAccount(previous:AccountSession,vault:string) {
  const {local,lock}=owned(previous);
  requireValue(headerOf(vault,VAULT,true).salt===lock.salt);
  const next=await sessionFor(JSON.parse(await open(VAULT,vault,lock.key,true)),lock);
  try {
    owned(previous);
    requireValue(sameOrdinaryRecoveryState(previous,next) && owned(next).local.storageKey===local.storageKey);
    for (const p of profiles) requireValue(previous.deviceIds[p]===next.deviceIds[p] &&
      previous.personas[p].id===next.personas[p].id && next.personas[p].revision>=previous.personas[p].revision);
    return next;
  } catch(error) { lockAccount(next); throw error; }
}
export async function changeAccountPassword(session:AccountSession,vault:string,currentPassword:string,newPassword:string) {
  const {local}=owned(session);
  const currentLock=await lockOf(VAULT,vault,currentPassword);
  const plaintext=await open(VAULT,vault,currentLock.key,true);
  requireValue(plaintext===JSON.stringify(local),"Учётная запись изменилась. Откройте её заново.");
  owned(session);
  const nextLock=await passwordLock(newPassword);
  owned(session);
  return result(local,nextLock);
}
export async function sealAccountData(session:AccountSession,value:string) {
  const key=base64url.decode(owned(session).local.storageKey);
  try { return await seal(DATA,value,key); } finally { key.fill(0); }
}
export async function openAccountData(session:AccountSession,ciphertext:string) {
  const key=base64url.decode(owned(session).local.storageKey);
  try { return await open(DATA,ciphertext,key); } finally { key.fill(0); }
}
// Отдельный тип JWE. Между профилями и с адресной книгой записи невзаимозаменяемы.
export async function offlineMusicData(session:AccountSession,scope:string,mode:"read"|"write",value:string){
  const key=base64url.decode(owned(session).local.storageKey);
  const type="altnet-offline-audio-v1-"+scope+"+jwe";
  try{return await (mode==="read"?open(type,value,key):seal(type,value,key));}
  finally{key.fill(0);}
}
export async function movieShelfData(session:AccountSession,profile:Profile,mode:"read"|"write",value:string) {
  const key=base64url.decode(owned(session).local.storageKey);
  const type="altnet-movies-"+profile+"-v1+jwe";
  try {return await (mode==="read"?open(type,value,key):seal(type,value,key));}
  finally {key.fill(0);}
}
const readType="altnet-linked-part-v1+jws";
function access(session:AccountSession,profile:Profile,by:string,reader:string,id:string,sent:boolean,expires:number){
  const me=session.personas[profile];
  const x=me.devices.find(d=>!d.revoked&&d.id===by)?.key;
  requireValue(x&&reader!==by&&me.devices.some(d=>!d.revoked&&d.id===reader)&&typeof sent==="boolean"&&
    /^[0-9a-f]{64}$/.test(id)&&Number.isSafeInteger(expires)&&expires>Date.now()&&expires<=Date.now()+8*86400000);
  return {profile,owner:me.id,x,reader,id,sent,expires};
}
export function signRead(session:AccountSession,profile:Profile,reader:string,f:{id:string;sent:boolean;expires:number}){
  const claims=access(session,profile,session.deviceIds[profile],reader,f.id,f.sent,f.expires);
  return sign(readType,claims,owned(session).local.keys[profile]);
}
export async function checkRead(session:AccountSession,profile:Profile,f:{by:string;id:string;sent:boolean;expires:number;grant:string}){
  const claims=access(session,profile,f.by,session.deviceIds[profile],f.id,f.sent,f.expires);
  requireValue(JSON.stringify(await verify(readType,f.grant,claims.x))===JSON.stringify(claims));
  owned(session);
}

export function fileExchange(session:AccountSession,profile:Profile,peer:Persona,device:string,check:()=>void){
  return attachmentCrypto(owned(session).local.keys[profile],
    {person:session.personas[profile],device:session.deviceIds[profile]},
    {person:peer,device},()=>{check();owned(session);});
}

type NormalPacket=import("../communities/rooms").Packet|string;
type WirePacket=NormalPacket|import("../communities/catalogue").CatalogueBatch;
export function roomExchange(session:AccountSession,profile:Profile,peer:Persona,device:string,send:boolean,value:NormalPacket):Promise<NormalPacket>;
export function roomExchange(session:AccountSession,profile:Profile,peer:Persona,device:string,send:boolean,value:WirePacket,allow:true):Promise<WirePacket>;
export async function roomExchange(session:AccountSession,profile:Profile,peer:Persona,device:string,send:boolean,
  value:WirePacket,allow=false){
  const {exchange}=await import("../communities/packet");
  const result=await exchange(owned(session).local.keys[profile],{person:session.personas[profile],device:session.deviceIds[profile]},
    {person:peer,device},send,value,allow);
  owned(session);
  return result;
}
export async function groupCommand(session:AccountSession,profile:Profile,owner:import("./accountService").ProfileView,
  state:import("../communities/rooms").Store,command:import("../communities/succession").GroupAction,contact:(p:import("../communities/rooms").Peer)=>Persona){
  const {changeOwner}=await import("../communities/succession");
  const {groupFile}=await import("../communities/packet");
  const local=owned(session).local,person=session.personas[profile],device=session.deviceIds[profile];
  requireValue(local.writers&&person.id===owner.id&&owner.deviceId===device);
  const result=await changeOwner(state,profile,owner,command,local.keys[profile],(p,send,value)=>
    groupFile(local.keys[profile],{person,device},{person:contact(p),device:p.device},send,value));
  owned(session);
  return result;
}
export async function communityData(session:AccountSession,profile:Profile,mode:"read"|"write",value:string,kind:"communities"|"channels"|"channel-history"|"keeper-groups"|"profile-mail"|"external-mail"|"recovery-parts"|"device-space"|"device-part"|"motion"|"story-archive"|"discovery"="communities") {
  const key=base64url.decode(owned(session).local.storageKey);
  const type="altnet-"+kind+"-"+profile+"-v1+jwe";
  try {return await (mode==="read"?open(type,value,key):seal(type,value,key));}
  finally {key.fill(0);}
}
export async function sealReputationData(session:AccountSession,value:string) {
  const key=base64url.decode(owned(session).local.storageKey);
  try { return await seal(REPUTATION_DATA,value,key); } finally { key.fill(0); }
}
export async function openReputationData(session:AccountSession,ciphertext:string) {
  const key=base64url.decode(owned(session).local.storageKey);
  try { return await open(REPUTATION_DATA,ciphertext,key); } finally { key.fill(0); }
}
export type CreateOptions = {name:string;callsign:string;fastName?:string;fastCallsign?:string;deviceName:string;password:string;fastCertSha256?:string};
const SUCCESSION="altnet-mail-succession-v1+jws";
type RecoveryKeys={keys:Both<SecretKey>;links:Both<string[]>};

async function verifySuccession(root:string,links:string[],writer:string){
  requireValue(Array.isArray(links)&&links.length>0&&links.length<=63);
  const known=new Set([root]);
  let key=root,last="";
  for(const [index,token] of links.entries()){
    requireValue(typeof token==="string"&&token.length<=460);
    const link=await verify(SUCCESSION,token,key);
    fields(link,["i","key","writer","next"]);
    binaryString(link.writer,32);
    binaryString(link.next,32);
    requireValue(link.i===index+1&&link.key===key&&link.writer!==link.next&&
      !known.has(link.writer)&&!known.has(link.next),"Повреждена история восстановления почты.");
    known.add(link.writer);known.add(link.next);
    key=link.next;last=link.writer;
  }
  requireValue(last===writer,"Ключ управления не соответствует истории восстановления.");
  return key;
}

export function canRestoreMail(session:AccountSession,profile:Profile){
  const local=owned(session).local;
  return !!local.writers&&!!local.successions?.[profile].length;
}

// На проверяющие уходит только открытая цепочка одного профиля.
// Закрытый ключ следующего восстановления запечатан отдельным кодом.
export async function activateMail(session:AccountSession,profile:Profile,net:string,name:string,nonce:string,code:string){
  const {local,writers,capsule}=primary(session);
  const chain=local.successions?.[profile];
  requireValue(chain&&validMailName(name)&&/^[a-f0-9]{64}$/.test(net)&&/^[a-f0-9]{64}$/.test(nonce),
    "Нужна восстановленная основная карточка.");
  const {roots,recovery}=await readRoots(capsule,code);
  const owner=session.personas[profile].id,writer=writers[profile].x;
  requireValue(recovery&&await fingerprint(roots[profile].x)===owner&&
    recovery.keys[profile].x===await verifySuccession(roots[profile].x,chain,writer),
    "Нужен новый код этой резервной копии.");
  owned(session);
  const authorization=await sign("altnet-mail-activate-v1+jws",{
    net,name:await digest("altnet-mail-name-v2/"+name),owner,writer,nonce,head:await digest(JSON.stringify(chain)),
  },writers[profile]);
  owned(session);
  return {owner,nonce,chain:[...chain],authorization};
}

type Offline = {v:1;roots:Both<SecretKey>;recovery?:RecoveryKeys};
async function personaDevice(profile:Profile, x:string, label:string, cert?:string) {
  // Anonymous aliases use only the independently random public key of this persona.
  const alias=profile==="anon" ? "Устройство "+(await fingerprint(x)).slice(0,10).toUpperCase() : label;
  return device(x,alias,profile==="fast"?cert:undefined);
}
async function protectRoots(roots:Both<SecretKey>,code:string,recovery?:RecoveryKeys) {
  const key=recoveryKey(code);
  try { return await seal(CAPSULE,JSON.stringify({v:1,roots,recovery}),key); } finally { key.fill(0); }
}
async function readRoots(capsule:string,code:string):Promise<Offline> {
  const key=recoveryKey(code);
  try { const offline=JSON.parse(await open(CAPSULE,capsule,key)); requireValue(offline.v===1); return offline; }
  finally { key.fill(0); }
}
export async function exportBackup(session:AccountSession,code:string,book?:string) {
  return sealBackup(session,code,book);
}
async function sealBackup(session:AccountSession,code:string,book?:string,planCode?:string){
  const {local,capsule:original}=primary(session);
  const {roots,recovery}=await readRoots(original,code);
  for (const p of profiles) requireValue(await fingerprint(roots[p].x)===session.personas[p].id);
  if(!local.nameAuthority){
    const authority=await nameAuthority(roots,local.keys);
    owned(session);
    local.nameAuthority=authority;
  }
  // Файл у помощника нельзя открыть даже действующим кодом обычной копии.
  const capsule=planCode?await protectRoots(roots,planCode,recovery):original;
  const key=recoveryKey(planCode??code);
  try { return await seal(BACKUP,JSON.stringify(book===undefined
    ? {v:1,capsule,cards:local.cards} : {v:2,capsule,cards:local.cards,book}),key); } finally { key.fill(0); }
}

async function transferKey(secretKey:SecretKey,publicKey:string,pairingCode:string) {
  const {ed25519,x25519}=await import("@noble/curves/ed25519.js");
  binaryString(secretKey.d,32); binaryString(publicKey,32);
  const raw=base64url.decode(secretKey.d);
  const secret=ed25519.utils.toMontgomerySecret(raw);
  raw.fill(0);
  let shared:Uint8Array|undefined;
  try {
    shared=x25519.getSharedSecret(secret,ed25519.utils.toMontgomery(base64url.decode(publicKey)));
    const material=await crypto.subtle.importKey("raw",Uint8Array.from(shared),"HKDF",false,["deriveBits"]);
    const info=new TextEncoder().encode("AltNet enrollment private data v1|"+pairingCode);
    return new Uint8Array(await crypto.subtle.deriveBits({name:"HKDF",hash:"SHA-256",salt:new Uint8Array(32),info},material,256));
  } finally { secret.fill(0); shared?.fill(0); }
}
export async function createAccount(opts:CreateOptions) {
  validateLabels(opts.name,opts.callsign); validateLabels(opts.fastName??opts.name,opts.fastCallsign??opts.callsign);
  boundedText(opts.deviceName,64,"Название устройства");
  const lock=await passwordLock(opts.password);
  const [roots,writers,keys]=await Promise.all([both(keypair),both(keypair),both(keypair)]);
  const cards=await both(async p=>{
    const row:Roster={v:1,profile:p,root:roots[p].x,writer:writers[p].x,revision:1,prev:null,kind:"create",
      name:(p==="fast" ? opts.fastName : undefined)??opts.name,callsign:(p==="fast" ? opts.fastCallsign : undefined)??opts.callsign,
      devices:[await personaDevice(p,keys[p].x,opts.deviceName,opts.fastCertSha256)]};
    return signedCard([],row,roots[p]);
  });
  const recoveryCode="ALT-R1-"+random();
  const capsule=await protectRoots(roots,recoveryCode);
  const account=await result({v:1,cards,keys,writers,capsule,storageKey:random(),nameAuthority:await nameAuthority(roots,keys)},lock);
  return {...account,recoveryCode,backup:await exportBackup(account.session,recoveryCode)};
}

type EnrollmentPayload = {v:1;nonce:string;name:string;keys:Both<string>;certSha256?:string};
export type EnrollmentOptions = {deviceName:string;password:string;fastCertSha256?:string};
async function checkedRequest(request:string) {
  requireValue(typeof request==="string" && request.length<=12000);
  const packet=unpack(REQUEST,request);
  fields(packet,["payload","proofs"]); requireValue(record(packet.payload));
  const body=packet.payload;
  fields(body,Object.hasOwn(body,"certSha256")?["v","nonce","name","keys","certSha256"]:["v","nonce","name","keys"]);
  requireValue(body.v===1); boundedText(body.name,64,"Название устройства"); binaryString(body.nonce,32);
  fields(body.keys,["anon","fast"]); binaryString(body.keys.anon,32); binaryString(body.keys.fast,32);
  requireValue(body.keys.fast!==body.keys.anon);
  if (Object.hasOwn(body,"certSha256")) requireValue(typeof body.certSha256==="string" && body.certSha256===hexFingerprint(body.certSha256));
  fields(packet.proofs,["anon","fast"]);
  const keys=body.keys, proofs=packet.proofs;
  for (const p of profiles) {
    requireValue(typeof proofs[p]==="string" && typeof keys[p]==="string");
    const attested=await verify(ENROLL_SIGNATURE,proofs[p],keys[p]);
    requireValue(JSON.stringify(attested)===JSON.stringify(body),"Подпись заявки устройства недействительна.");
  }
  return {payload:body as EnrollmentPayload,pairingCode:await digest(request)};
}
function pairingKey(code:string) {
  const hex=hexFingerprint(code);
  return Uint8Array.from(hex.match(/../g)!,part=>parseInt(part,16));
}
async function unwrapRequest(request:string, code?:string) {
  if (!request.startsWith(REQUEST_PRIVATE)) return request;
  requireValue(code!==undefined,"Для просмотра введите секретный код с нового устройства.");
  const key=pairingKey(code);
  try { return await open(REQUEST_SEAL,request.slice(REQUEST_PRIVATE.length),key); }
  finally { key.fill(0); }
}
export async function inspectEnrollment(request:string,code?:string) {
  const inner=await unwrapRequest(request,code);
  const {payload,pairingCode}=await checkedRequest(inner);
  return {deviceName:payload.name,pairingCode:request.startsWith(REQUEST_PRIVATE) ? hexFingerprint(code!) : pairingCode};
}
export async function createEnrollment(opts:EnrollmentOptions) {
  boundedText(opts.deviceName,64,"Название устройства");
  const [keys,lock]=await Promise.all([both(keypair),passwordLock(opts.password)]);
  const payload:EnrollmentPayload={v:1,nonce:random(),name:opts.deviceName,keys:{anon:keys.anon.x,fast:keys.fast.x},
    ...(opts.fastCertSha256?{certSha256:hexFingerprint(opts.fastCertSha256)}:{})};
  const proofs=await both(p=>sign(ENROLL_SIGNATURE,payload,keys[p]));
  const inner=envelope(REQUEST,{payload,proofs});
  const secret=crypto.getRandomValues(new Uint8Array(32));
  const pairingCode=Array.from(secret,b=>b.toString(16).padStart(2,"0")).join("");
  let request:string;
  try { request=REQUEST_PRIVATE+await seal(REQUEST_SEAL,inner,secret); } finally { secret.fill(0); }
  const pending=await seal(PENDING,JSON.stringify({keys,request,inner,pairingCode}),lock.key,lock.salt);
  return {pending,request,pairingCode};
}
export async function approveEnrollment(session:AccountSession,request:string,observedCode:string,book?:string) {
  const {local,writers,lock}=primary(session);
  const privateExchange=request.startsWith(REQUEST_PRIVATE);
  const inner=await unwrapRequest(request,observedCode);
  const {payload,pairingCode}=await checkedRequest(inner);
  if (!privateExchange) requireValue(pairingCode===hexFingerprint(observedCode),"Отпечаток запроса второго устройства не совпадает.");
  async function responseFor(response:string) {
    if (!privateExchange) return response;
    const key=pairingKey(observedCode);
    try { return RESPONSE_PRIVATE+await seal(RESPONSE_SEAL,JSON.stringify({request:await digest(request),response}),key); }
    finally {key.fill(0);}
  }
  const added=await both(p=>personaDevice(p,payload.keys[p],payload.name,payload.certSha256));
  const existing=await both(async p=>session.personas[p].devices.find(d=>d.id===added[p].id));
  for (const p of profiles) requireValue(!existing[p]?.revoked,"Устройство отозвано. Создайте новый запрос.");
  requireValue(Boolean(existing.anon)===Boolean(existing.fast),"Профили устройства не совпадают. Создайте новый запрос.");
  // Reissuing a lost reply requires fresh explicit approval and the original signed request.
  // Reuse the current cards without adding a device twice or reviving a revoked key.
  const cards=existing.fast ? local.cards : await both(async p=>
    revise(local.cards[p],writers[p],r=>({...r,devices:[...r.devices,added[p]]})));

  // Связь между карточками остаётся только в закрытом хранилище основного устройства.
  const pairs=[...(local.pairs??[])];
  if(!pairs.some(p=>p.fast===added.fast.id&&p.anon===added.anon.id))pairs.push({fast:added.fast.id,anon:added.anon.id});
  const account=await result({...local,cards,pairs},lock);
  // One private pairing exchange binds both persona cards to the exact receiver's request.
  const claims={request:pairingCode,anon:await digest(cards.anon),fast:await digest(cards.fast)};
  if (book===undefined) {
    const proof=await sign(APPROVAL,claims,writers.fast);
    return {...account,response:await responseFor(envelope(RESPONSE,{cards,proof}))};
  }
  const sender=local.keys.fast.x;
  const key=await transferKey(local.keys.fast,payload.keys.fast,pairingCode);
  try {
    const data=await seal(TRANSFER,book,key);
    const proof=await sign(APPROVAL,{...claims,sender,data:await digest(data)},writers.fast);
    return {...account,response:await responseFor(envelope(RESPONSE,{cards,proof,sender,data}))};
  } finally {key.fill(0);}
}
export async function finishEnrollment(pending:string,password:string,response:string,expectedFastFingerprint:string) {
  const lock=await lockOf(PENDING,pending,password);
  const pendingBody=JSON.parse(await open(PENDING,pending,lock.key,true));
  const privateExchange=typeof pendingBody.request==="string" && pendingBody.request.startsWith(REQUEST_PRIVATE);
  let inner=pendingBody.request;
  if (privateExchange) {
    requireValue(response.startsWith(RESPONSE_PRIVATE),"Нужен защищённый ответ для нового запроса.");
    const key=pairingKey(pendingBody.pairingCode);
    try {
      inner=await open(REQUEST_SEAL,pendingBody.request.slice(REQUEST_PRIVATE.length),key);
      requireValue(inner===pendingBody.inner);
      const wrapper=JSON.parse(await open(RESPONSE_SEAL,response.slice(RESPONSE_PRIVATE.length),key));
      fields(wrapper,["request","response"]);
      requireValue(wrapper.request===await digest(pendingBody.request) && typeof wrapper.response==="string","Ответ относится к другому запросу.");
      response=wrapper.response;
    } finally {key.fill(0);}
  }
  const {payload,pairingCode}=await checkedRequest(inner);
  const reply=unpack(RESPONSE,response);
  fields(reply,record(reply) && Object.hasOwn(reply,"data") ? ["cards","proof","sender","data"] : ["cards","proof"]);
  fields(reply.cards,["anon","fast"]);
  requireValue(typeof reply.cards.fast==="string" && typeof reply.cards.anon==="string" && typeof reply.proof==="string");
  const cards={fast:reply.cards.fast,anon:reply.cards.anon};
  const docs=await both(p=>history(cards[p],p));
  requireValue(docs.fast.persona.fingerprint===hexFingerprint(expectedFastFingerprint),"Отпечаток основного устройства не совпадает.");
  const proof=await verify(APPROVAL,reply.proof,docs.fast.roster.writer);
  fields(proof,Object.hasOwn(reply,"data") ? ["request","fast","anon","sender","data"] : ["request","fast","anon"]);
  requireValue(proof.request===pairingCode && proof.fast===await digest(cards.fast) && proof.anon===await digest(cards.anon),"Ответ относится к другому сопряжению.");
  for (const p of profiles) requireValue(payload.keys[p]===pendingBody.keys[p].x && docs[p].roster.devices.some(d=>!d.revoked && d.key===payload.keys[p]));
  let transferredBook:string|undefined;
  if (Object.hasOwn(reply,"data")) {
    requireValue(typeof reply.sender==="string" && typeof reply.data==="string" &&
      proof.sender===reply.sender && proof.data===await digest(reply.data),"Данные не соответствуют подписанному ответу.");
    requireValue(docs.fast.roster.devices.some(d=>d.key===reply.sender && !d.revoked),"Отправитель не является действующим устройством.");
    const key=await transferKey(pendingBody.keys.fast,reply.sender,pairingCode);
    try { transferredBook=await open(TRANSFER,reply.data,key); } finally {key.fill(0);}
  }
  const account=await result({v:1,cards,keys:pendingBody.keys,writers:null,capsule:null,storageKey:random()},lock);
  return {...account,transferredBook};
}
export type VoiceProofClaims = {iss:string;aud:string;nonce:string;ownNonce:string;cert:string;peerCert:string};
const VOICE_PROOF="altnet-voice-proof+jwt";
function checkedClaims(claims:VoiceProofClaims) {
  fields(claims,["iss","aud","nonce","ownNonce","cert","peerCert"]);
  for (const value of [claims.iss,claims.aud,claims.cert,claims.peerCert]) requireValue(typeof value==="string" && /^[0-9a-f]{64}$/.test(value));
  binaryString(claims.nonce,32); binaryString(claims.ownNonce,32);
  requireValue(claims.iss!==claims.aud && claims.nonce!==claims.ownNonce && claims.cert!==claims.peerCert);
}
export async function signDeviceVoiceProof(session:AccountSession,claims:VoiceProofClaims) {
  checkedClaims(claims);
  const local=owned(session).local;
  const current=session.personas.fast.devices.find(d=>d.id===session.deviceIds.fast && !d.revoked);
  requireValue(current && current.certSha256===claims.cert && current.id===claims.iss,"Сертификат не привязан к действующему быстрому устройству.");
  return sign(VOICE_PROOF,claims,local.keys.fast);
}
export async function verifyDeviceVoiceProof(verifiedFastDevice:Device,token:string,expectedClaims:VoiceProofClaims) {
  checkedClaims(expectedClaims);
  requireValue(typeof token==="string" && token.length<=4096 && !verifiedFastDevice.revoked && verifiedFastDevice.certSha256===expectedClaims.cert
    && verifiedFastDevice.id===expectedClaims.iss && await fingerprint(verifiedFastDevice.key)===verifiedFastDevice.id);
  const proof=await verify(VOICE_PROOF,token,verifiedFastDevice.key);
  fields(proof,["iss","aud","nonce","ownNonce","cert","peerCert"]);
  for (const key of Object.keys(expectedClaims) as (keyof VoiceProofClaims)[]) requireValue(proof[key]===expectedClaims[key],"Проверка вызова собеседника не прошла.");
}

async function revise(token:string,authority:SecretKey,change:(base:Roster)=>Roster,view?:Showcase|null,writer=authority,mailName?:string|null) {
  const {roster,chain,persona}=await history(token);
  const next=change({...roster,prev:await digest(chain[chain.length-1]),kind:"edit",revision:roster.revision+1});
  return signedCard(chain,next,authority,view===undefined?persona.showcase:view??undefined,writer,
    mailName===undefined?persona.mailName:mailName??undefined);
}
export async function setMailName(session:AccountSession,profile:Profile,name:string){
  requireValue((profile==="anon"||profile==="fast")&&(name===""||validMailName(name)),"Проверьте имя почты.");
  const {local,writers,lock}=primary(session);
  const updated=await revise(local.cards[profile],writers[profile],row=>row,undefined,writers[profile],name||null);
  return result({...local,cards:{...local.cards,[profile]:updated}},lock);
}
export async function renameAccount(session:AccountSession,opts:{profile?:Profile;name:string;callsign:string;showcase?:Showcase|null}) {
  validateLabels(opts.name,opts.callsign);
  if(opts.showcase!==undefined)requireValue(opts.profile==="anon" || opts.profile==="fast");
  const view=opts.showcase==null?opts.showcase:showcase(opts.showcase);
  const {local,writers,lock}=primary(session);
  const cards=await both(async p=>opts.profile && opts.profile!==p ? local.cards[p] :
    revise(local.cards[p],writers[p],roster=>({...roster,name:opts.name,callsign:opts.callsign}),view));
  return result({...local,cards},lock);
}
export function pairedDevices(session:AccountSession,profile:Profile){
  return (owned(session).local.pairs??[]).map(row=>row[profile]);
}
export async function revokePair(session:AccountSession,profile:Profile,id:string){
  const {local,writers,lock}=primary(session);
  const target=local.pairs?.find(p=>p[profile]===id);
  requireValue(target,"Для старого подключения отзовите доступ в каждой карточке отдельно.");
  requireValue(session.personas[profile].devices.some(d=>d.id===id&&!d.revoked),"Доступ уже отозван.");
  const cards=await both(async p=>{
    const d=session.personas[p].devices.find(d=>d.id===target[p]);
    requireValue(d&&d.id!==session.deviceIds[p]);
    return d.revoked?local.cards[p]:revise(local.cards[p],writers[p],row=>({...row,devices:row.devices.map(v=>v.id===d.id?{...v,revoked:true}:v)}));
  });
  return result({...local,cards},lock);
}
export async function revokeDevice(session:AccountSession,profile:Profile,id:string) {
  const {local,writers,lock}=primary(session);
  requireValue(session.deviceIds[profile]!==id,"Основное устройство заменяется через восстановление.");
  const known=session.personas[profile].devices.find(d=>d.id===id);
  requireValue(known && !known.revoked,"Устройство отсутствует или уже отозвано.");
  const newer=await revise(local.cards[profile],writers[profile],row=>({...row,devices:row.devices.map(d=>d.id===id?{...d,revoked:true}:d)}));
  return result({...local,cards:{...local.cards,[profile]:newer}},lock);
}
export async function bindFastCertificate(session:AccountSession,sha256:string) {
  const {local,writers,lock}=primary(session);
  const certSha256=hexFingerprint(sha256);
  const fast=await revise(local.cards.fast,writers.fast,row=>({...row,devices:row.devices.map(d=>d.id===session.deviceIds.fast?{...d,certSha256}:d)}));
  return result({...local,cards:{...local.cards,fast}},lock);
}
export type RecoveryOptions = {authority?:{profile:Profile;owner:string;writer:string};backup:string;recoveryCode:string;password:string;deviceName:string;fastCertSha256?:string;knownInvitations?:Partial<Both<string>>;latestCards?:Partial<Both<string>>};
export async function recoverAccount(opts:RecoveryOptions) {
  boundedText(opts.deviceName,64,"Название устройства");
  const key=recoveryKey(opts.recoveryCode);
  let payload;
  try { payload=JSON.parse(await open(BACKUP,opts.backup,key)); } finally { key.fill(0); }
  fields(payload,record(payload) && payload.v===2 ? ["v","cards","capsule","book"] : ["v","cards","capsule"]);
  requireValue((payload.v===1 || payload.v===2) && typeof payload.capsule==="string");
  requireValue(payload.v!==2 || typeof payload.book==="string");
  fields(payload.cards,["anon","fast"]); const previous=payload.cards;
  const {roots,recovery}=await readRoots(payload.capsule,opts.recoveryCode);
  const next=await both(keypair);
  const [writers,keys,lock]=await Promise.all([both(keypair),both(keypair),passwordLock(opts.password)]);
  const cards=await both(async p=>{
    const saved=previous[p]; requireValue(typeof saved==="string");
    const expected=opts.knownInvitations?.[p];
    const prior=opts.latestCards?.[p]||saved;
    if (expected) await updateInvitation(expected,prior,p);
    const doc=await history(prior,p); requireValue(doc.roster.root===roots[p].x);
    if(opts.authority?.profile===p)requireValue(opts.authority.owner===doc.persona.id&&
      opts.authority.writer===doc.roster.writer,"Комплект создан другим владельцем или устройством.");
    if(prior!==saved){
      // A newer public card may extend a backup but cannot authorize a recovery.
      await updateInvitation(saved,prior,p);
      const base=await history(saved,p);
      for(const token of doc.chain.slice(base.chain.length)){
        const row=readUnverified(token);
        requireValue(record(row)&&row.kind==="edit","После этой копии уже было восстановление. Используйте последний комплект.");
      }
    }
    const added=await personaDevice(p,keys[p].x,opts.deviceName,opts.fastCertSha256);
    return revise(prior,roots[p],r=>({...r,kind:"recover",writer:writers[p].x,
      devices:[...r.devices.map(d=>({...d,revoked:true})),added]}),undefined,writers[p]);
  });
  const links=await both(async p=>{
    const signer=recovery?recovery.keys[p]:roots[p];
    const prior=recovery?.links[p]??[];
    if(recovery){
      const card=previous[p]; requireValue(typeof card==="string");
      const base=await history(card,p);
      requireValue(await verifySuccession(roots[p].x,prior,base.roster.writer)===signer.x);
    }
    const token=await sign(SUCCESSION,{i:prior.length+1,key:signer.x,writer:writers[p].x,next:next[p].x},signer);
    return [...prior,token];
  });
  const recoveryCode="ALT-R1-"+random(), capsule=await protectRoots(roots,recoveryCode,{keys:next,links});
  const account=await result({v:1,cards,keys,writers,capsule,storageKey:random(),successions:links,nameAuthority:await nameAuthority(roots,keys)},lock);
  const transferredBook=payload.v===2 ? payload.book as string : undefined;
  return {...account,recoveryCode,backup:await exportBackup(account.session,recoveryCode,transferredBook),transferredBook};
}

// Резервный доступ выдаётся отдельно от обычного подключения устройства.
export async function provisionRecovery(session:AccountSession,profile:Profile,mode:RecoveryMode,
  targets:Destination[],code:string,phrase:string,book?:string){
  const {writers}=primary(session);
  const planCode="ALT-R1-"+random();
  const backup=await sealBackup(session,code,book,planCode);
  const own=session.personas[profile];
  if(mode==="own")requireValue(targets.every(t=>t.device!==session.deviceIds[profile]&&
    own.devices.some(d=>d.id===t.device&&d.key===t.key&&!d.revoked)),"Подключите другое устройство.");
  const {provision}=await import("./recoveryParts");
  owned(session);
  const result=await provision(transferKey,profile,mode,own.id,writers[profile],targets,backup,planCode,phrase);
  owned(session);
  return result;
}

export async function useRecoveryPart(session:AccountSession,profile:Profile,packet:string,
  cardFor:(owner:string)=>string,approval?:{request:string;observed:string}){
  const {unbox,approve}=await import("./recoveryParts");
  const key=owned(session).local.keys[profile];
  const item=await unbox(transferKey,profile,session.personas[profile].id,key,packet);
  const {owner,writer,mode,plan,created}=item.grant;
  const {roster,persona}=await history(cardFor(owner),profile);
  requireValue(persona.id===owner&&roster.writer===writer,"Проверьте карточку владельца. Комплект устарел.");
  owned(session);
  const response=approval?await approve(transferKey,key,item,approval.request,approval.observed):undefined;
  owned(session);
  return {owner,mode,plan,created,callsign:persona.callsign,response};
}

export async function recoverWithHelp(input:FinishHelp & Pick<RecoveryOptions,"deviceName"|"fastCertSha256"|"latestCards">){
  const {assemble}=await import("./recoveryParts");
  const {backup,recoveryCode,authority}=await assemble(transferKey,input);
  const {deviceName,password,fastCertSha256,latestCards}=input;
  return recoverAccount({backup,recoveryCode,deviceName,password,fastCertSha256,latestCards,authority});
}

/** Узкая подпись журнала своего устройства; профиль и актуальную карточку нельзя подменить. */
export async function signOwnDeviceSyncEvent(session:AccountSession,profile:Profile,event:unknown) {
  requireValue(profile==="anon" || profile==="fast");
  const {validateDeviceSyncEvent,validateDeviceSyncEventContact,DEVICE_SYNC_EVENT_TYPE}=await import("./deviceSync");
  const validate:(value:unknown)=>asserts value is import("./deviceSync").DeviceSyncEvent=validateDeviceSyncEvent;
  validate(event);
  const {local}=owned(session),card=local.cards[profile],doc=await history(card,profile);
  requireValue(event.profile===profile && event.owner===session.personas[profile].id && event.device===session.deviceIds[profile] &&
    event.card===await digest(card) && doc.roster.devices.some(d=>d.id===event.device && !d.revoked));
  await validateDeviceSyncEventContact(event);
  owned(session);
  const signature=await sign(DEVICE_SYNC_EVENT_TYPE,event,local.keys[profile]);
  owned(session);return signature;
}

/** Ключ ограничен парой действующих устройств одной конкретной персоны. */
export async function ownDeviceSyncKey(session:AccountSession,profile:Profile,peerDevice:string) {
  requireValue(profile==="anon" || profile==="fast");
  const {local}=owned(session),{deriveOwnDeviceSyncKey}=await import("./deviceSyncKey");
  owned(session);
  const key=await deriveOwnDeviceSyncKey(local.cards[profile],profile,local.keys[profile],peerDevice);
  try {owned(session);return key;} catch(error) {key.fill(0);throw error;}
}

/** Транспортный ключ отделён от ключа расшифрования содержимого. */
export async function ownDeviceTransportKey(session:AccountSession,profile:Profile,peerDevice:string) {
  requireValue(profile==="anon" || profile==="fast");
  const {local}=owned(session),{deriveOwnDeviceTransportKey}=await import("./deviceSyncKey");
  owned(session);
  const key=await deriveOwnDeviceTransportKey(local.cards[profile],profile,local.keys[profile],peerDevice);
  try {owned(session);return key;} catch(error) {key.fill(0);throw error;}
}

/** Подпись пакета разрешена только другому действующему устройству этого профиля. */
export async function signOwnDeviceSyncPacket(session:AccountSession,profile:Profile,claims:unknown) {
  requireValue(profile==="anon" || profile==="fast");
  const {validateDeviceSyncClaims,DEVICE_SYNC_PACKET_TYPE}=await import("./deviceSyncPacket");
  const validate:(value:unknown)=>asserts value is import("./deviceSyncPacket").DeviceSyncClaims=validateDeviceSyncClaims;
  validate(claims);
  const {local}=owned(session),card=local.cards[profile],doc=await history(card,profile);
  requireValue(claims.profile===profile && claims.owner===session.personas[profile].id &&
    claims.sender===session.deviceIds[profile] && claims.card===await digest(card) &&
    doc.roster.devices.some(d=>d.id===claims.sender && !d.revoked) &&
    doc.roster.devices.some(d=>d.id===claims.recipient && !d.revoked));
  owned(session);
  const signature=await sign(DEVICE_SYNC_PACKET_TYPE,claims,local.keys[profile]);
  owned(session);return signature;
}

/** Подпись только актуальной карточки, адресованной своему действующему устройству. */
export async function signOwnDeviceRoster(session:AccountSession,profile:Profile,value:unknown) {
  requireValue(profile==="anon" || profile==="fast");
  const mod=await import("./deviceRosterPacket"),validate:(value:unknown)=>asserts value is import("./deviceRosterPacket").OwnRosterClaims=mod.validateOwnRosterClaims;
  validate(value);
  const {local}=owned(session),ownCard=local.cards[profile],doc=await history(ownCard,profile);
  requireValue(value.profile===profile && value.owner===session.personas[profile].id && value.sender===session.deviceIds[profile] &&
    value.card===await digest(ownCard) && doc.roster.devices.some(d=>d.id===value.sender && !d.revoked) &&
    doc.roster.devices.some(d=>d.id===value.recipient && !d.revoked));
  owned(session);const signature=await sign(mod.OWN_ROSTER_SIGNATURE,value,local.keys[profile]);owned(session);return signature;
}

