/** Контекстный ключ только для пары своих активных устройств одного профиля. */
import {base64url} from "jose";
import {ed25519,x25519} from "@noble/curves/ed25519.js";
import {binaryString,fingerprint,requireValue,type SecretKey} from "./accountCrypto";
import {history,type Profile} from "./accountRoster";

async function derive(card:string,profile:Profile,own:SecretKey,otherDevice:string,purpose:"packet"|"transport"|"tor-rendezvous"|"tor-startup",slot?:number) {
  const {roster,persona}=await history(card,profile);
  binaryString(own.x,32); binaryString(own.d,32);
  const self=await fingerprint(own.x),ours=roster.devices.find(d=>d.id===self && !d.revoked),
    other=roster.devices.find(d=>d.id===otherDevice && !d.revoked);
  requireValue(ours && other && self!==other.id,"Устройство не подтверждено или отозвано.");
  const raw=base64url.decode(own.d);
  let secret:Uint8Array|undefined,shared:Uint8Array|undefined;
  try {
    requireValue(base64url.encode(ed25519.getPublicKey(raw))===own.x,"Ключ устройства не соответствует карточке.");
    secret=ed25519.utils.toMontgomerySecret(raw);
    shared=x25519.getSharedSecret(secret,ed25519.utils.toMontgomery(base64url.decode(other.key)));
    const material=await crypto.subtle.importKey("raw",Uint8Array.from(shared),"HKDF",false,["deriveBits"]);
    const fields=["AltNet own-device-sync "+purpose+" key v1",profile,persona.id,...[self,other.id].sort()];
    if(purpose==="tor-startup"){
      requireValue(profile==="anon" && typeof slot==="number" && Number.isSafeInteger(slot) && slot>0,"Некорректное окно встречи.");
      fields.push(String(slot));
    }
    const info=new TextEncoder().encode(fields.join("|"));
    return new Uint8Array(await crypto.subtle.deriveBits({name:"HKDF",hash:"SHA-256",salt:new Uint8Array(32),info},material,
      purpose==="tor-rendezvous" || purpose==="tor-startup"?1024:256));
  } finally {raw.fill(0);secret?.fill(0);shared?.fill(0);}
}
/** Отдельный контекст Tor. Сетевой процесс не получает ключ от содержимого пакета. */
function onionKeys(keys:Uint8Array) {
  const {head,prefix}=ed25519.utils.getExtendedPublicKey(keys.subarray(0,32));
  try {
    return {key:"ED25519-V3:"+btoa(String.fromCharCode(...head,...prefix)),auth:base64url.encode(keys.subarray(32,64)),
      server:base64url.encode(keys.subarray(64,96)),client:base64url.encode(keys.subarray(96,128))};
  } finally {head.fill(0);prefix.fill(0);}
}
export async function deriveOwnTorMeeting(card:string,own:SecretKey,device:string,slot?:number) {
  const keys=await derive(card,"anon",own,device,"tor-rendezvous");
  try {
    const primary=onionKeys(keys);
    if(slot===undefined)return primary;
    // У дополнительного входа свои onion и клиентская авторизация. TLS и
    // подписи по-прежнему проверяются для той же пары активных устройств.
    const start=await derive(card,"anon",own,device,"tor-startup",slot);
    try {return {...primary,startup:onionKeys(start)};}
    finally {start.fill(0);}
  } finally {keys.fill(0);}
}
export function deriveOwnDeviceSyncKey(card:string,profile:Profile,own:SecretKey,otherDevice:string) {
  return derive(card,profile,own,otherDevice,"packet");
}
export function deriveOwnDeviceTransportKey(card:string,profile:Profile,own:SecretKey,otherDevice:string) {
  return derive(card,profile,own,otherDevice,"transport");
}
