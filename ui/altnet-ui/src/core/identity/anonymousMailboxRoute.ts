/**
 * Authenticated, recipient-specific onion mailbox route documents.
 *
 * This module does not publish an onion service, transmit a route, or provide
 * a mailbox. Route tokens contain a private address: exchange them only over
 * an authenticated, confidential channel intended for the named recipient.
 */
import {sha3_256} from "@noble/hashes/sha3.js";
import {digest, envelope, fields, readUnverified, requireValue, unpack, verify} from "./accountCrypto";
import {history} from "./accountRoster";

const PREFIX="alt://anon-mailbox-route/v1/";
const CONTACT="alt://contact/v1/";
const TYPE="altnet-anon-mailbox-route-v1+jws";
const MAX_LIFETIME=30*24*60*60;
const MAX_FUTURE_SKEW=300;
const MAX_SAVED_BYTES=2*1024*1024;
const hex=/^[a-f0-9]{64}$/;
const alphabet="abcdefghijklmnopqrstuvwxyz234567";
const isHex=(value:unknown):value is string=>typeof value==="string" && hex.test(value);

type Route={v:1; profile:"anon"; issuer:string; recipient:string; device:string; card:string;
  onion:string|null; generation:number; issued:number; expires:number};
type Floor={generation:number;tokenHash:string;token:string};
export type AnonymousRouteReplayState={revision:number;entries:Record<string,Floor>};

/**
 * The implementation must store state in authenticated encrypted account data,
 * and CAS its revision, the active anonymous persona AND the currently
 * verified contact-card digest in the same transaction. The caller must take
 * recipient from its active anon persona and verifiedCard from that persona's
 * trusted address book. A false result means a conflict; errors fail closed.
 * No storage implementation or public route publication is supplied here.
 */
export type AnonymousRouteReplayStore={
  read():Promise<AnonymousRouteReplayState>;
  compareAndSwap(expectedRevision:number, expectedRecipient:string, expectedContactCardHash:string, next:AnonymousRouteReplayState):Promise<boolean>;
};

function validOnion(value:unknown):value is string {
  if(typeof value!=="string" || !/^[a-z2-7]{56}\.onion$/.test(value))return false;
  const raw=new Uint8Array(35);
  let accumulator=0, bits=0, offset=0;
  for(const char of value.slice(0,56)) {
    accumulator=(accumulator<<5)|alphabet.indexOf(char);bits+=5;
    if(bits>=8) {bits-=8;raw[offset++]=(accumulator>>>bits)&255;accumulator&=(1<<bits)-1;}
  }
  if(offset!==35 || bits!==0 || raw[34]!==3)return false;
  const prefix=new TextEncoder().encode(".onion checksum"), material=new Uint8Array(prefix.length+33);
  material.set(prefix);material.set(raw.subarray(0,32),prefix.length);material[material.length-1]=3;
  const sum=sha3_256(material);
  return raw[32]===sum[0] && raw[33]===sum[1];
}
function validate(value:unknown):asserts value is Route {
  fields(value,["v","profile","issuer","recipient","device","card","onion","generation","issued","expires"]);
  const row=value as Route;
  requireValue(row.v===1 && row.profile==="anon" && isHex(row.issuer) && isHex(row.recipient) &&
    isHex(row.device) && isHex(row.card) && row.issuer!==row.recipient && (row.onion===null || validOnion(row.onion)));
  requireValue(Number.isSafeInteger(row.generation) && row.generation>0 && Number.isSafeInteger(row.issued) &&
    Number.isSafeInteger(row.expires) && row.issued>=0 && row.expires>row.issued && row.expires-row.issued<=MAX_LIFETIME);
}
function validateState(state:AnonymousRouteReplayState) {
  requireValue(state && Number.isSafeInteger(state.revision) && state.revision>=0 && state.entries &&
    typeof state.entries==="object" && !Array.isArray(state.entries));
  const entries=Object.entries(state.entries);
  requireValue(entries.length<=1024 && JSON.stringify(state).length<=MAX_SAVED_BYTES);
  for(const [key,value] of entries)
    requireValue(/^[a-f0-9]{64}:[a-f0-9]{64}:[a-f0-9]{64}$/.test(key) && value &&
      Number.isSafeInteger(value.generation) && value.generation>0 && isHex(value.tokenHash) &&
      typeof value.token==="string" && value.token.startsWith(PREFIX) && value.token.length<=128*1024);
}

// null is a signed revocation; once stored its generation blocks older routes.
export async function makeAnonymousMailboxRoute(card:string,device:string,recipient:string,onion:string|null,
  generation:number,issued:number,expires:number,signer:(payload:Route)=>Promise<string>) {
  requireValue(Array.isArray(unpack(CONTACT,card)));
  const owner=await history(card,"anon");
  requireValue(owner.roster.devices.some(d=>d.id===device && !d.revoked));
  const payload:Route={v:1,profile:"anon",issuer:owner.persona.id,recipient,device,card:await digest(card),
    onion,generation,issued,expires};
  validate(payload);
  const signature=await signer(payload);
  const token=envelope(PREFIX,{card,signature});
  requireValue(token.length<=128*1024,"Карточка маршрута слишком велика.");
  return token;
}

export async function inspectAnonymousMailboxRoute(token:string, recipient:string, verifiedCard:string, now:number) {
  requireValue(typeof token==="string" && token.length<=128*1024 && isHex(recipient));
  requireValue(Number.isSafeInteger(now) && now>=0);
  const wrapper=unpack(PREFIX,token);
  fields(wrapper,["card","signature"]);
  requireValue(typeof wrapper.card==="string" && typeof wrapper.signature==="string" &&
    Array.isArray(unpack(CONTACT,wrapper.card)));
  requireValue(token===envelope(PREFIX,{card:wrapper.card,signature:wrapper.signature}),"Неканоническая карточка маршрута.");
  const owner=await history(wrapper.card,"anon"), current=await history(verifiedCard,"anon");
  const untrusted=readUnverified(wrapper.signature);
  validate(untrusted);
  requireValue(untrusted.issuer===owner.persona.id && untrusted.recipient===recipient &&
    untrusted.card===await digest(wrapper.card) && current.persona.id===untrusted.issuer &&
    current.chain.length>=owner.chain.length && owner.chain.every((row,i)=>row===current.chain[i]));
  const old=owner.roster.devices.find(d=>d.id===untrusted.device && !d.revoked);
  requireValue(old && current.roster.devices.some(d=>d.id===old.id && d.key===old.key && !d.revoked),
    "Устройство маршрута отозвано или карточка устарела.");
  const signed=await verify(TYPE,wrapper.signature,old.key);
  validate(signed);
  requireValue(signed.recipient===recipient && signed.issued<=now+MAX_FUTURE_SKEW && signed.expires>now,
    "Маршрут истёк или имеет недопустимое время.");
  return {...signed,tokenHash:await digest(token),contactCardHash:await digest(verifiedCard)};
}

export async function acceptAnonymousMailboxRoute(token:string, recipient:string, verifiedCard:string, now:number,
  store:AnonymousRouteReplayStore) {
  const route=await inspectAnonymousMailboxRoute(token,recipient,verifiedCard,now);
  const key=[route.issuer,route.device,route.recipient].join(":");
  for(let attempt=0;attempt<4;attempt++) {
    const state=await store.read();validateState(state);
    const floor=state.entries[key];
    if(floor)requireValue(await digest(floor.token)===floor.tokenHash,"Повреждено сохранённое состояние маршрута.");
    requireValue(state.revision<Number.MAX_SAFE_INTEGER && (floor || Object.keys(state.entries).length<1024),
      "Нет места для сохранения маршрута.");
    requireValue(!floor || route.generation>floor.generation ||
      (route.generation===floor.generation && route.tokenHash===floor.tokenHash),"Устаревший или противоречивый маршрут.");
    // Even an identical retry must check the card against the same atomic CAS;
    // a contact may have revoked the signing device since the first delivery.
    const next={revision:state.revision+1,entries:{...state.entries,[key]:{generation:route.generation,tokenHash:route.tokenHash,token}}};
    validateState(next);
    if(await store.compareAndSwap(state.revision,recipient,route.contactCardHash,next)) return route;
  }
  throw Error("Карточка контакта или сохранённое состояние изменились. Повторите проверку.");
}

export {TYPE as ANONYMOUS_MAILBOX_ROUTE_TYPE};
