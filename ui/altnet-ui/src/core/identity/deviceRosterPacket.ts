/** Отдельный аутентифицированный перенос только собственной карточки. */
import {base64url} from "jose";
import {digest,fields,open,readUnverified,requireValue,seal,unpack,verify} from "./accountCrypto";
import {card,history,type Profile} from "./accountRoster";

export const OWN_ROSTER_PREFIX="alt-device-roster-v1.";
export const OWN_ROSTER_SIGNATURE="altnet-own-device-roster-v1+jws";
const JWE="altnet-own-device-roster-v1+jwe",hex=/^[a-f0-9]{64}$/;
export type OwnRosterClaims={v:1;profile:Profile;owner:string;sender:string;recipient:string;card:string};
export function validateOwnRosterClaims(value:unknown):asserts value is OwnRosterClaims {
  fields(value,["v","profile","owner","sender","recipient","card"]);
  const c=value as OwnRosterClaims;
  requireValue(c.v===1 && (c.profile==="fast"||c.profile==="anon") &&
    [c.owner,c.sender,c.recipient,c.card].every(x=>typeof x==="string" && hex.test(x)) && c.sender!==c.recipient);
}
function validKey(key:Uint8Array) {requireValue(key instanceof Uint8Array && key.length===32);}

export async function sealOwnRoster(profile:Profile,ownCard:string,sender:string,recipient:string,key:Uint8Array,
  signer:(claims:OwnRosterClaims)=>Promise<string>) {
  validKey(key);requireValue(Array.isArray(unpack("alt://contact/v1/",ownCard)));
  const owner=await history(ownCard,profile);
  requireValue(ownCard===card(owner.chain,owner.presentation) && owner.roster.devices.some(d=>d.id===sender && !d.revoked) &&
    owner.roster.devices.some(d=>d.id===recipient && !d.revoked) && sender!==recipient);
  const claims:OwnRosterClaims={v:1,profile,owner:owner.persona.id,sender,recipient,card:await digest(ownCard)};
  validateOwnRosterClaims(claims);
  const signature=await signer(claims),device=owner.roster.devices.find(d=>d.id===sender)!;
  requireValue(JSON.stringify(await verify(OWN_ROSTER_SIGNATURE,signature,device.key))===JSON.stringify(claims));
  const secret=Uint8Array.from(key);
  try {
    const token=OWN_ROSTER_PREFIX+await seal(JWE,JSON.stringify({card:ownCard,signature}),secret);
    requireValue(token.length<=220000,"Карточка устройств слишком велика для передачи.");return token;
  }
  finally {secret.fill(0);}
}

export async function openOwnRoster(token:string,profile:Profile,currentCard:string,recipient:string,key:Uint8Array) {
  validKey(key);requireValue(typeof token==="string" && token.startsWith(OWN_ROSTER_PREFIX) && token.length<=220000);
  const parts=token.slice(OWN_ROSTER_PREFIX.length).split(".");requireValue(parts.length===5 && parts[1]==="");
  for(const part of [parts[0],parts[2],parts[3],parts[4]])requireValue(/^[A-Za-z0-9_-]+$/.test(part) && base64url.encode(base64url.decode(part))===part);
  const secret=Uint8Array.from(key);let value:unknown;
  try {value=JSON.parse(await open(JWE,token.slice(OWN_ROSTER_PREFIX.length),secret));}finally {secret.fill(0);}
  fields(value,["card","signature"]);
  requireValue(typeof value.card==="string" && typeof value.signature==="string" && Array.isArray(unpack("alt://contact/v1/",value.card)));
  const current=await history(currentCard,profile),next=await history(value.card,profile);
  requireValue(value.card===card(next.chain,next.presentation) && next.persona.id===current.persona.id && next.chain.length>=current.chain.length &&
    (next.chain.length>current.chain.length || next.presentation===current.presentation) &&
    current.chain.every((v,i)=>v===next.chain[i]),"Карточка устарела или её цепочка расходится.");
  const claims=readUnverified(value.signature);validateOwnRosterClaims(claims);
  requireValue(claims.profile===profile && claims.owner===current.persona.id && claims.recipient===recipient && claims.card===await digest(value.card));
  const sender=current.roster.devices.find(d=>d.id===claims.sender && !d.revoked);
  requireValue(sender && next.roster.devices.some(d=>d.id===sender.id && d.key===sender.key && !d.revoked) &&
    current.roster.devices.some(d=>d.id===recipient && !d.revoked) && next.roster.devices.some(d=>d.id===recipient && !d.revoked),
    "Устройство отозвано. Локальные данные сохранены.");
  const verified=await verify(OWN_ROSTER_SIGNATURE,value.signature,sender.key);validateOwnRosterClaims(verified);
  requireValue(JSON.stringify(verified)===JSON.stringify(claims));
  return {sender:sender.id,card:value.card,changed:next.chain.length>current.chain.length};
}
