import { base64url } from "jose";
import { binaryString, boundedText, digest, envelope, fields, fingerprint, hexFingerprint, keypair, lockOf, open, passwordLock, random, record, recoveryKey, requireValue, seal, sign, unpack, verify } from "./accountCrypto";
import type { Lock, SecretKey } from "./accountCrypto";
import { AIR_ROUTE, type AirEndpoint, device, history, profiles, signedCard, updateInvitation, validateLabels } from "./accountRoster";
import type { Device, Persona, Profile, Roster } from "./accountRoster";
export { confirmInvitation, inspectInvitation, updateInvitation } from "./accountRoster";
export type { Device, Persona, Profile, VerifiedInvite } from "./accountRoster";

const VAULT="altnet-account-v1+jwe", BACKUP="altnet-recovery-v1+jwe", CAPSULE="altnet-offline-roots-v1+jwe";
const PENDING="altnet-enrollment-pending-v1+jwe", DATA="altnet-account-data-v1+jwe";
const REQUEST="alt-enroll-v1.", RESPONSE="alt-approved-v1.", ENROLL_SIGNATURE="altnet-device-enroll+jws", APPROVAL="altnet-enrollment-approval+jws";
type Both<T> = Record<Profile,T>;
type Local = {v:1; cards:Both<string>; keys:Both<SecretKey>; writers:Both<SecretKey>|null; capsule:string|null; storageKey:string};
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
  const docs=await both(p=>history(local.cards[p],p));
  const deviceIds=await both(p=>fingerprint(local.keys[p].x));
  for (const p of profiles) {
    binaryString(local.keys[p].d,32);
    requireValue(docs[p].roster.devices.some(d=>!d.revoked && d.id===deviceIds[p]),"Это устройство отозвано.");
    if (local.writers) { requireValue(local.writers[p].x===docs[p].roster.writer); binaryString(local.writers[p].d,32); }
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
export function invitation(session:AccountSession,profile:Profile) { return owned(session).local.cards[profile]; }
export async function airCard(session:AccountSession, endpoint:AirEndpoint) {
  const local=owned(session).local;
  requireValue(endpoint.device===session.deviceIds.fast);
  const {chain}=await history(local.cards.fast,"fast");
  const air=await sign(AIR_ROUTE,{...endpoint,card:await digest(chain[chain.length-1])},local.keys.fast);
  return envelope("alt://contact/v1/",{chain,air});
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
  const lock=await lockOf(VAULT,vault,password);
  return sessionFor(JSON.parse(await open(VAULT,vault,lock.key,true)),lock);
}
export async function sealAccountData(session:AccountSession,value:string) {
  const key=base64url.decode(owned(session).local.storageKey);
  try { return await seal(DATA,value,key); } finally { key.fill(0); }
}
export async function openAccountData(session:AccountSession,ciphertext:string) {
  const key=base64url.decode(owned(session).local.storageKey);
  try { return await open(DATA,ciphertext,key); } finally { key.fill(0); }
}
export type CreateOptions = {name:string;callsign:string;fastName?:string;fastCallsign?:string;deviceName:string;password:string;fastCertSha256?:string};
type Offline = {v:1;roots:Both<SecretKey>};
async function personaDevice(profile:Profile, x:string, label:string, cert?:string) {
  // Anonymous aliases use only the independently random public key of this persona.
  const alias=profile==="anon" ? "Устройство "+(await fingerprint(x)).slice(0,10).toUpperCase() : label;
  return device(x,alias,profile==="fast"?cert:undefined);
}
async function protectRoots(roots:Both<SecretKey>,code:string) {
  const key=recoveryKey(code);
  try { return await seal(CAPSULE,JSON.stringify({v:1,roots}),key); } finally { key.fill(0); }
}
async function readRoots(capsule:string,code:string):Promise<Offline> {
  const key=recoveryKey(code);
  try { const offline=JSON.parse(await open(CAPSULE,capsule,key)); requireValue(offline.v===1); return offline; }
  finally { key.fill(0); }
}
export async function exportBackup(session:AccountSession,code:string) {
  const {local,capsule}=primary(session);
  const {roots}=await readRoots(capsule,code);
  for (const p of profiles) requireValue(await fingerprint(roots[p].x)===session.personas[p].id);
  const key=recoveryKey(code);
  try { return await seal(BACKUP,JSON.stringify({v:1,capsule,cards:local.cards}),key); } finally { key.fill(0); }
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
  const account=await result({v:1,cards,keys,writers,capsule,storageKey:random()},lock);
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
export async function inspectEnrollment(request:string) {
  const {payload,pairingCode}=await checkedRequest(request);
  return {deviceName:payload.name,pairingCode};
}
export async function createEnrollment(opts:EnrollmentOptions) {
  boundedText(opts.deviceName,64,"Название устройства");
  const [keys,lock]=await Promise.all([both(keypair),passwordLock(opts.password)]);
  const payload:EnrollmentPayload={v:1,nonce:random(),name:opts.deviceName,keys:{anon:keys.anon.x,fast:keys.fast.x},
    ...(opts.fastCertSha256?{certSha256:hexFingerprint(opts.fastCertSha256)}:{})};
  const proofs=await both(p=>sign(ENROLL_SIGNATURE,payload,keys[p]));
  const request=envelope(REQUEST,{payload,proofs});
  const pending=await seal(PENDING,JSON.stringify({keys,request}),lock.key,lock.salt);
  return {pending,request,pairingCode:await digest(request)};
}
export async function approveEnrollment(session:AccountSession,request:string,observedCode:string) {
  const {local,writers,lock}=primary(session);
  const {payload,pairingCode}=await checkedRequest(request);
  requireValue(pairingCode===hexFingerprint(observedCode),"Отпечаток запроса второго устройства не совпадает.");
  const cards=await both(async p=>{
    const added=await personaDevice(p,payload.keys[p],payload.name,payload.certSha256);
    requireValue(!session.personas[p].devices.some(d=>d.id===added.id),"Запрос уже использован, либо устройство отозвано.");
    return revise(local.cards[p],writers[p],r=>({...r,devices:[...r.devices,added]}));
  });
  const account=await result({...local,cards},lock);
  // One private pairing exchange binds both persona cards to the exact receiver's request.
  const proof=await sign(APPROVAL,{request:pairingCode,anon:await digest(cards.anon),fast:await digest(cards.fast)},writers.fast);
  return {...account,response:envelope(RESPONSE,{cards,proof})};
}
export async function finishEnrollment(pending:string,password:string,response:string,expectedFastFingerprint:string) {
  const lock=await lockOf(PENDING,pending,password);
  const pendingBody=JSON.parse(await open(PENDING,pending,lock.key,true));
  const {payload,pairingCode}=await checkedRequest(pendingBody.request);
  const reply=unpack(RESPONSE,response); fields(reply,["cards","proof"]); fields(reply.cards,["anon","fast"]);
  requireValue(typeof reply.cards.fast==="string" && typeof reply.cards.anon==="string" && typeof reply.proof==="string");
  const cards={fast:reply.cards.fast,anon:reply.cards.anon};
  const docs=await both(p=>history(cards[p],p));
  requireValue(docs.fast.persona.fingerprint===hexFingerprint(expectedFastFingerprint),"Отпечаток основного устройства не совпадает.");
  const proof=await verify(APPROVAL,reply.proof,docs.fast.roster.writer);
  fields(proof,["request","fast","anon"]);
  requireValue(proof.request===pairingCode && proof.fast===await digest(cards.fast) && proof.anon===await digest(cards.anon),"Ответ относится к другому сопряжению.");
  for (const p of profiles) requireValue(payload.keys[p]===pendingBody.keys[p].x && docs[p].roster.devices.some(d=>!d.revoked && d.key===payload.keys[p]));
  return result({v:1,cards,keys:pendingBody.keys,writers:null,capsule:null,storageKey:random()},lock);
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

async function revise(token:string,authority:SecretKey,change:(base:Roster)=>Roster) {
  const {roster,chain}=await history(token);
  const next=change({...roster,prev:await digest(chain[chain.length-1]),kind:"edit",revision:roster.revision+1});
  return signedCard(chain,next,authority);
}
export async function renameAccount(session:AccountSession,opts:{profile?:Profile;name:string;callsign:string}) {
  validateLabels(opts.name,opts.callsign);
  const {local,writers,lock}=primary(session);
  const cards=await both(async p=>opts.profile && opts.profile!==p ? local.cards[p] :
    revise(local.cards[p],writers[p],roster=>({...roster,name:opts.name,callsign:opts.callsign})));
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
export type RecoveryOptions = {backup:string;recoveryCode:string;password:string;deviceName:string;fastCertSha256?:string;knownInvitations?:Partial<Both<string>>};
export async function recoverAccount(opts:RecoveryOptions) {
  boundedText(opts.deviceName,64,"Название устройства");
  const key=recoveryKey(opts.recoveryCode);
  let payload;
  try { payload=JSON.parse(await open(BACKUP,opts.backup,key)); } finally { key.fill(0); }
  fields(payload,["v","cards","capsule"]); requireValue(payload.v===1 && typeof payload.capsule==="string");
  fields(payload.cards,["anon","fast"]); const previous=payload.cards;
  const {roots}=await readRoots(payload.capsule,opts.recoveryCode);
  const [writers,keys,lock]=await Promise.all([both(keypair),both(keypair),passwordLock(opts.password)]);
  const cards=await both(async p=>{
    const prior=previous[p]; requireValue(typeof prior==="string");
    const expected=opts.knownInvitations?.[p];
    if (expected) await updateInvitation(expected,prior,p);
    const doc=await history(prior,p); requireValue(doc.roster.root===roots[p].x);
    const added=await personaDevice(p,keys[p].x,opts.deviceName,opts.fastCertSha256);
    return revise(prior,roots[p],r=>({...r,kind:"recover",writer:writers[p].x,
      devices:[...r.devices.map(d=>({...d,revoked:true})),added]}));
  });
  const recoveryCode="ALT-R1-"+random(), capsule=await protectRoots(roots,recoveryCode);
  const account=await result({v:1,cards,keys,writers,capsule,storageKey:random()},lock);
  return {...account,recoveryCode,backup:await exportBackup(account.session,recoveryCode)};
}

