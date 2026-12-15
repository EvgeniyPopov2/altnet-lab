/**
 * Экспериментальный конфиденциальный конверт персонального Tor-маршрута.
 * Не создаёт onion-службу, не доставляет конверт и не предоставляет хранилище.
 * Статический ECDH не даёт forward secrecy для перехваченных конвертов после
 * компрометации долговременного ключа устройства.
 */
import {base64url} from "jose";
import {ed25519,x25519} from "@noble/curves/ed25519.js";
import {binaryString,digest,fields,fingerprint,open,readUnverified,requireValue,seal,unpack,verify,type SecretKey} from "./accountCrypto";
import {history} from "./accountRoster";
import {inspectAnonymousMailboxRoute} from "./anonymousMailboxRoute";

const PREFIX="alt-anon-mailbox-intro-v2.";
const JWE="altnet-anon-mailbox-intro-v2+jwe";
const TYPE="altnet-anon-mailbox-intro-v2+jws";
const CARD="alt://contact/v1/";
const pin=/^[a-f0-9]{64}$/;
const MAX=256*1024;

type ClientAuth={privateKey:string;publicKey:string};
type Claims={v:2;profile:"anon";issuer:string;sender:string;recipient:string;recipientDevice:string;
  senderCard:string;recipientCard:string;route:string;certificate:string|null;clientAuth:string|null;clientAuthPublic:string|null};
type Floor={generation:number;signatureHash:string;token:string};
export type AnonymousIntroState={revision:number;entries:Record<string,Floor>};
/** Проверяет границы сохранённого состояния; подписи повторно проверяются при использовании. */
export function validateAnonymousIntroState(raw:unknown):AnonymousIntroState {
  fields(raw,["revision","entries"]);
  const state=raw as AnonymousIntroState;
  requireValue(Number.isSafeInteger(state.revision) && state.revision>=0 && state.entries &&
    typeof state.entries==="object" && !Array.isArray(state.entries));
  const entries=Object.entries(state.entries);
  requireValue(entries.length<=1024 && JSON.stringify(state).length<=2*1024*1024);
  for(const [name,value] of entries) {
    requireValue(/^[a-f0-9]{64}(?::[a-f0-9]{64}){3}$/.test(name));
    fields(value,["generation","signatureHash","token"]);
    requireValue(Number.isSafeInteger(value.generation) && value.generation>0 && pin.test(value.signatureHash) &&
      typeof value.token==="string" && value.token.startsWith(PREFIX) && value.token.length<=MAX);
  }
  return state;
}
/** CAS обязан атомарно сверять revision, обе текущие карточки и anon-устройство получателя. */
export type AnonymousIntroStore={
  read():Promise<AnonymousIntroState>;
  commit(expectedRevision:number,recipient:string,recipientDevice:string,
    senderCardHash:string,recipientCardHash:string,next:AnonymousIntroState):Promise<boolean>;
};

function validClaims(raw:unknown):asserts raw is Claims {
  fields(raw,["v","profile","issuer","sender","recipient","recipientDevice","senderCard","recipientCard","route","certificate","clientAuth","clientAuthPublic"]);
  const c=raw as Claims;
  requireValue(c.v===2 && c.profile==="anon" && [c.issuer,c.sender,c.recipient,c.recipientDevice,c.senderCard,c.recipientCard,c.route]
    .every(v=>typeof v==="string" && pin.test(v)) && c.issuer!==c.recipient && c.sender!==c.recipientDevice &&
    (c.certificate===null || typeof c.certificate==="string" && pin.test(c.certificate)) &&
    (c.clientAuth===null || typeof c.clientAuth==="string" && pin.test(c.clientAuth)) &&
    (c.clientAuthPublic===null || typeof c.clientAuthPublic==="string" && pin.test(c.clientAuthPublic)));
}
function validCert(value:unknown):asserts value is string|null {
  if(value===null)return;
  requireValue(typeof value==="string" && /^[A-Za-z0-9_-]+$/.test(value));
  const raw=base64url.decode(value);
  requireValue(raw.length>=128 && raw.length<=8192 && base64url.encode(raw)===value,"Некорректный сертификат маршрута.");
}
/** The public key must be the one passed to the private onion service. */
function validClientAuth(value:unknown):asserts value is ClientAuth|null {
  if(value===null)return;
  fields(value,["privateKey","publicKey"]);
  requireValue(typeof value.privateKey==="string" && typeof value.publicKey==="string");
  const secret=base64url.decode(value.privateKey),pub=base64url.decode(value.publicKey);
  try {
    requireValue(secret.length===32 && pub.length===32 && secret.some(byte=>byte!==0) &&
      base64url.encode(secret)===value.privateKey && base64url.encode(pub)===value.publicKey &&
      base64url.encode(x25519.getPublicKey(secret))===value.publicKey,"Некорректный ключ доступа к Tor.");
  } finally {secret.fill(0);pub.fill(0);}
}

async function certDigest(certificate:string|null) { return certificate===null?null:await digest(certificate); }

/** Ключ контекстно ограничен парой действующих устройств разных anon-персон. */
async function derivePair(ownCard:string,own:SecretKey,otherCard:string,otherDevice:string,purpose:string,bits:number) {
  requireValue(Array.isArray(unpack(CARD,ownCard)) && Array.isArray(unpack(CARD,otherCard)));
  const [ours,theirs]=await Promise.all([history(ownCard,"anon"),history(otherCard,"anon")]);
  binaryString(own.x,32);binaryString(own.d,32);
  const self=await fingerprint(own.x);
  const ownDevice=ours.roster.devices.find(d=>d.id===self && !d.revoked);
  const peer=theirs.roster.devices.find(d=>d.id===otherDevice && !d.revoked);
  requireValue(ownDevice && peer && ours.persona.id!==theirs.persona.id && self!==otherDevice,
    "Анонимное устройство отсутствует в проверенной карточке или отозвано.");
  const raw=base64url.decode(own.d); let secret:Uint8Array|undefined,shared:Uint8Array|undefined;
  try {
    requireValue(base64url.encode(ed25519.getPublicKey(raw))===own.x);
    secret=ed25519.utils.toMontgomerySecret(raw);
    shared=x25519.getSharedSecret(secret,ed25519.utils.toMontgomery(base64url.decode(peer.key)));
    const material=await crypto.subtle.importKey("raw",Uint8Array.from(shared),"HKDF",false,["deriveBits"]);
    const pair=[ours.persona.id+"/"+self,theirs.persona.id+"/"+otherDevice].sort().join("|");
    const info=new TextEncoder().encode(purpose+"|"+pair);
    return new Uint8Array(await crypto.subtle.deriveBits({name:"HKDF",hash:"SHA-256",salt:new Uint8Array(32),info},material,bits));
  } finally {raw.fill(0);secret?.fill(0);shared?.fill(0);}
}

export function anonymousContactIntroKey(ownCard:string,own:SecretKey,otherCard:string,otherDevice:string) {
  return derivePair(ownCard,own,otherCard,otherDevice,"AltNet anonymous contact introduction v2",256);
}

/** Материалы встречи известны обоим участникам. Личность подтверждает подпись
 * конверта, а для оценок используются независимые случайные ключи маршрута. */
export async function anonymousMeetingKeys(ownCard:string,own:SecretKey,otherCard:string,device:string) {
  const keys=await derivePair(ownCard,own,otherCard,device,"AltNet anonymous mailbox rendezvous v1",1024);
  try {
    const {head,prefix}=ed25519.utils.getExtendedPublicKey(keys.subarray(0,32));
    try {
      return {
        key:"ED25519-V3:"+btoa(String.fromCharCode(...head,...prefix)),
        auth:base64url.encode(keys.subarray(32,64)),
        server:base64url.encode(keys.subarray(64,96)),
        client:base64url.encode(keys.subarray(96,128)),
      };
    } finally {head.fill(0);prefix.fill(0);}
  } finally {keys.fill(0);}
}

/** Ключ выводится из собственного устройства и подтверждённой карточки адресата. */
export async function sealAnonymousMailboxIntro(senderCard:string,sender:string,recipientCard:string,recipientDevice:string,
  route:string,certificate:string|null,clientAuth:ClientAuth|null,now:number,ownKey:SecretKey,signer:(claims:Claims)=>Promise<string>) {
  validCert(certificate);validClientAuth(clientAuth);
  requireValue(Array.isArray(unpack(CARD,senderCard)) && Array.isArray(unpack(CARD,recipientCard)));
  const [issuer,recipient]=await Promise.all([history(senderCard,"anon"),history(recipientCard,"anon")]);
  requireValue(await fingerprint(ownKey.x)===sender && issuer.persona.id!==recipient.persona.id && issuer.roster.devices.some(d=>d.id===sender && !d.revoked) &&
    recipient.roster.devices.some(d=>d.id===recipientDevice && !d.revoked));
  const checked=await inspectAnonymousMailboxRoute(route,recipient.persona.id,senderCard,now);
  requireValue(checked.issuer===issuer.persona.id && checked.device===sender && (checked.onion===null)===(certificate===null) && (checked.onion===null)===(clientAuth===null));
  const claims:Claims={v:2,profile:"anon",issuer:issuer.persona.id,sender,recipient:recipient.persona.id,recipientDevice,
    senderCard:await digest(senderCard),recipientCard:await digest(recipientCard),route:await digest(route),certificate:await certDigest(certificate),
    clientAuth:clientAuth===null?null:await digest(clientAuth.privateKey),
    clientAuthPublic:clientAuth===null?null:await digest(clientAuth.publicKey)};
  validClaims(claims);
  const signature=await signer(claims);
  const senderKey=issuer.roster.devices.find(d=>d.id===sender)!.key;
  requireValue(JSON.stringify(readUnverified(signature))===JSON.stringify(claims) &&
    JSON.stringify(await verify(TYPE,signature,senderKey))===JSON.stringify(claims));
  const secret=await anonymousContactIntroKey(senderCard,ownKey,recipientCard,recipientDevice);
  try {
    const token=PREFIX+await seal(JWE,JSON.stringify({senderCard,recipientCard,route,certificate,clientAuth,signature}),secret);
    requireValue(token.length<=MAX);return token;
  } finally {secret.fill(0);}
}

async function inspectIntro(token:string,ownCard:string,ownDevice:string,peerCard:string,
  peerDevice:string,now:number,ownKey:SecretKey,allowExpired:boolean) {
  requireValue(await fingerprint(ownKey.x)===ownDevice,"Ключ не принадлежит активному устройству.");
  requireValue(typeof token==="string" && token.startsWith(PREFIX) && token.length<=MAX);
  const compact=token.slice(PREFIX.length).split(".");requireValue(compact.length===5 && compact[1]==="");
  for(const part of [compact[0],compact[2],compact[3],compact[4]])
    requireValue(/^[A-Za-z0-9_-]+$/.test(part) && base64url.encode(base64url.decode(part))===part);
  const secret=await anonymousContactIntroKey(ownCard,ownKey,peerCard,peerDevice);let value:unknown;
  try {value=JSON.parse(await open(JWE,token.slice(PREFIX.length),secret));} finally {secret.fill(0);}
  fields(value,["senderCard","recipientCard","route","certificate","clientAuth","signature"]);
  requireValue(typeof value.senderCard==="string" && typeof value.recipientCard==="string" && typeof value.route==="string" &&
    typeof value.signature==="string" && Array.isArray(unpack(CARD,value.senderCard)) && Array.isArray(unpack(CARD,value.recipientCard)));
  validCert(value.certificate);validClientAuth(value.clientAuth);
  const [senderOld,senderCurrent,recipientOld,recipientCurrent]=await Promise.all([
    history(value.senderCard,"anon"),history(peerCard,"anon"),history(value.recipientCard,"anon"),history(ownCard,"anon")]);
  requireValue(senderCurrent.persona.id===senderOld.persona.id && recipientCurrent.persona.id===recipientOld.persona.id &&
    senderCurrent.persona.id!==recipientCurrent.persona.id && senderCurrent.chain.length>=senderOld.chain.length &&
    senderOld.chain.every((v,i)=>v===senderCurrent.chain[i]) && recipientCurrent.chain.length>=recipientOld.chain.length &&
    recipientOld.chain.every((v,i)=>v===recipientCurrent.chain[i]),"Карточка устарела или её история расходится.");
  const old=senderOld.roster.devices.find(d=>d.id===peerDevice && !d.revoked);
  requireValue(old && senderCurrent.roster.devices.some(d=>d.id===peerDevice && d.key===old.key && !d.revoked) &&
    recipientOld.roster.devices.some(d=>d.id===ownDevice && !d.revoked) &&
    recipientCurrent.roster.devices.some(d=>d.id===ownDevice && !d.revoked),"Устройство отозвано или не подтверждено.");
  const claims=readUnverified(value.signature);validClaims(claims);
  requireValue(claims.issuer===senderCurrent.persona.id && claims.sender===peerDevice && claims.recipient===recipientCurrent.persona.id &&
    claims.recipientDevice===ownDevice && claims.senderCard===await digest(value.senderCard) &&
    claims.recipientCard===await digest(value.recipientCard) && claims.route===await digest(value.route) &&
    claims.certificate===await certDigest(value.certificate) &&
    claims.clientAuth===(value.clientAuth===null?null:await digest(value.clientAuth.privateKey)) &&
    claims.clientAuthPublic===(value.clientAuth===null?null:await digest(value.clientAuth.publicKey)));
  requireValue(JSON.stringify(await verify(TYPE,value.signature,old.key))===JSON.stringify(claims));
  let routeNow=now;
  if(allowExpired) {
    // Revalidate an already persisted floor even when its route has expired.
    // The untrusted timestamp only chooses the time for signature validation;
    // it never makes the old route available for connection.
    const wrapper=unpack("alt://anon-mailbox-route/v1/",value.route);fields(wrapper,["card","signature"]);
    requireValue(typeof wrapper.signature==="string");
    const raw=readUnverified(wrapper.signature) as {expires?:unknown};
    requireValue(Number.isSafeInteger(raw?.expires) && (raw.expires as number)>0);
    routeNow=Math.min(now,(raw.expires as number)-1);
  }
  const route=await inspectAnonymousMailboxRoute(value.route,recipientCurrent.persona.id,peerCard,routeNow);
  requireValue(route.issuer===claims.issuer && route.device===claims.sender && (route.onion===null)===(value.certificate===null) && (route.onion===null)===(value.clientAuth===null));
  return {route,certificate:value.certificate,clientAuth:value.clientAuth,signatureHash:await digest(value.signature),
    senderCardHash:await digest(peerCard),recipientCardHash:await digest(ownCard),recipient:claims.recipient,recipientDevice:claims.recipientDevice};
}

/** Проверка не сохраняет маршрут; вызывающий обязан затем выполнить атомарный CAS. */
export async function openAnonymousMailboxIntro(token:string,ownCard:string,ownDevice:string,peerCard:string,
  peerDevice:string,now:number,ownKey:SecretKey) {
  return inspectIntro(token,ownCard,ownDevice,peerCard,peerDevice,now,ownKey,false);
}

/** Принимает маршрут только после атомарной фиксации поколения и проверки обеих карточек. */
export async function acceptAnonymousMailboxIntro(token:string,ownCard:string,ownDevice:string,peerCard:string,peerDevice:string,
  now:number,ownKey:SecretKey,store:AnonymousIntroStore) {
  const checked=await openAnonymousMailboxIntro(token,ownCard,ownDevice,peerCard,peerDevice,now,ownKey);
  const name=[checked.route.issuer,checked.route.device,checked.recipient,checked.recipientDevice].join(":");
  for(let i=0;i<4;i++) {
    const state=await store.read();
    requireValue(state && Number.isSafeInteger(state.revision) && state.revision>=0 && state.revision<Number.MAX_SAFE_INTEGER &&
      state.entries && typeof state.entries==="object" && !Array.isArray(state.entries) && Object.keys(state.entries).length<=1024);
    const prior=state.entries[name];
    if(prior) {
      requireValue(Number.isSafeInteger(prior.generation) && prior.generation>0 && pin.test(prior.signatureHash) &&
        typeof prior.token==="string" && prior.token.startsWith(PREFIX) && prior.token.length<=MAX);
      const old=await inspectIntro(prior.token,ownCard,ownDevice,peerCard,peerDevice,now,ownKey,true);
      requireValue(prior.generation===old.route.generation && prior.signatureHash===old.signatureHash &&
        old.route.issuer===checked.route.issuer && old.route.device===checked.route.device &&
        old.recipient===checked.recipient && old.recipientDevice===checked.recipientDevice,
        "Повреждено сохранённое состояние маршрута.");
    }
    requireValue(prior || Object.keys(state.entries).length<1024,"Нет места для сохранения маршрута.");
    requireValue(!prior || checked.route.generation>prior.generation || checked.route.generation===prior.generation &&
      checked.signatureHash===prior.signatureHash,"Устаревший или противоречивый маршрут.");
    const next={revision:state.revision+1,entries:{...state.entries,[name]:{generation:checked.route.generation,signatureHash:checked.signatureHash,token}}};
    requireValue(JSON.stringify(next).length<=2*1024*1024);
    if(await store.commit(state.revision,checked.recipient,checked.recipientDevice,checked.senderCardHash,checked.recipientCardHash,next))return checked;
  }
  throw Error("Профиль, карточка или сохранённое состояние изменились. Повторите проверку.");
}

export {TYPE as ANONYMOUS_MAILBOX_INTRO_TYPE};
