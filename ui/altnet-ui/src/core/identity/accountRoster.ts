import { binaryString, boundedText, digest, envelope, fields, fingerprint, hexFingerprint, readUnverified, record, requireValue, sign, unpack, verify } from "./accountCrypto";
import type { SecretKey } from "./accountCrypto";
import {SHOWCASE_PREFIX,signShowcase,verifyShowcase,type Showcase} from "./profileShowcase";

import {MAIL_PREFIX,signMailClaim,verifyMailClaim} from "./mailClaim";

export type Profile = "anon" | "fast";
export const profiles: readonly Profile[] = ["anon", "fast"];
export type Device = { id:string; name:string; key:string; revoked:boolean; certSha256?:string };
export type Persona = { profile:Profile; id:string; fingerprint:string; name:string; callsign:string; revision:number; devices:Device[]; mailName?:string; showcase?:Showcase };
export type AirEndpoint = {device:string; address:string; certificate:string};
export const AIR_ROUTE = "altnet-fast-air-route-v1+jws";
export type VerifiedInvite = Persona & {token:string; air?:AirEndpoint};
export type Roster = {v:1; profile:Profile; root:string; writer:string; revision:number; prev:string | null; kind:"create"|"edit"|"recover"; name:string; callsign:string; devices:Device[]};
export type History = {chain:string[]; roster:Roster; persona:VerifiedInvite; presentation?:string};
const ROSTER = "altnet-device-roster+jws";
const CONTACT = "alt://contact/v1/";
const MAX_REVISIONS = 256;
const MAX_DEVICES = 64;

export function card(chain: string[],presentation?:string) { return envelope(CONTACT,presentation?[...chain,presentation]:chain); }
export function validateLabels(name: string, callsign: string) {
  boundedText(name, 64, "Имя"); boundedText(callsign, 32, "Позывной");
}
export async function device(x: string, name: string, cert?: string): Promise<Device> {
  boundedText(name, 64, "Название устройства");
  return {id:await fingerprint(x), name, key:x, revoked:false, ...(cert ? {certSha256:hexFingerprint(cert)} : {})};
}
async function checkDevices(rows: unknown, profile:Profile): Promise<void> {
  requireValue(Array.isArray(rows) && rows.length > 0 && rows.length <= MAX_DEVICES, "Недопустимая ведомость устройств.");
  const ids = new Set(), certs = new Set();
  for (const d of rows) {
    requireValue(record(d));
    const cert = Object.hasOwn(d, "certSha256");
    fields(d, cert ? ["id","name","key","revoked","certSha256"] : ["id","name","key","revoked"]);
    boundedText(d.name,64,"Название устройства"); binaryString(d.key,32);
    requireValue(await fingerprint(d.key) === d.id && !ids.has(d.id) && typeof d.revoked === "boolean");
    ids.add(d.id);
    if (cert) {
      requireValue(profile==="fast" && typeof d.certSha256==="string" && /^[a-f0-9]{64}$/.test(d.certSha256));
      if (!d.revoked) { requireValue(!certs.has(d.certSha256), "Этот сертификат уже привязан к устройству."); certs.add(d.certSha256); }
    }
  }
  requireValue(rows.some(d=>!d.revoked), "В ведомости должно оставаться действующее устройство.");
}
function transition(prev:Roster, next:Roster) {
  requireValue(next.profile===prev.profile && next.root===prev.root && next.kind!=="create");
  requireValue(next.kind==="recover" ? next.writer!==prev.writer : next.writer===prev.writer);
  const rows=new Map(next.devices.map(d=>[d.id,d]));
  for (const old of prev.devices) {
    const d=rows.get(old.id);
    requireValue(d && d.key===old.key && (!old.revoked || d.revoked), "Удаление истории и возврат отозванного устройства запрещены.");
    if (next.kind==="recover") requireValue(d.revoked, "Восстановление должно отзывать все прежние устройства.");
  }
  if (next.kind==="recover") requireValue(next.devices.filter(d=>!d.revoked).length===1);
}
async function verifyRow(token:string, previous:Roster|undefined, prevHash:string|null):Promise<Roster> {
  const data=readUnverified(token);
  fields(data,["v","profile","root","writer","revision","prev","kind","name","callsign","devices"]);
  requireValue(data.v===1 && (data.profile==="fast"||data.profile==="anon") && data.revision===(previous?.revision??0)+1 && data.prev===prevHash);
  requireValue(data.kind==="edit"||data.kind==="recover"||data.kind==="create");
  binaryString(data.root,32); binaryString(data.writer,32); requireValue(data.root !== data.writer);
  const signer=previous ? data.kind==="recover" ? previous.root : previous.writer : data.root;
  await verify(ROSTER,token,signer);
  requireValue(typeof data.name==="string" && typeof data.callsign==="string"); validateLabels(data.name,data.callsign);
  await checkDevices(data.devices,data.profile);
  const row=data as Roster;
  requireValue(row.devices.every(d=>d.key!==row.root && d.key!==row.writer));
  if (previous) transition(previous,row);
  else requireValue(row.kind==="create" && row.devices.length===1 && !row.devices[0].revoked);
  return row;
}
export async function history(token:string, expected?:Profile):Promise<History> {
  const packed=unpack(CONTACT,token);
  let chain=packed, attachment:string|undefined;
  if (record(packed)) {
    fields(packed,["chain","air"]);
    requireValue(typeof packed.air==="string" && packed.air.length<=4096);
    chain=packed.chain; attachment=packed.air;
  }
  requireValue(Array.isArray(chain) && chain.length>0 && chain.length<=MAX_REVISIONS+1 && chain.every(t=>typeof t==="string"));
  const presentation:string|undefined=[SHOWCASE_PREFIX,MAIL_PREFIX].some(prefix=>chain[chain.length-1].startsWith(prefix))?chain.pop():undefined;
  requireValue(chain.length>0 && chain.length<=MAX_REVISIONS);
  let roster:Roster|undefined, prevHash:string|null=null;
  for (const t of chain) { roster=await verifyRow(t,roster,prevHash); prevHash=await digest(t); }
  requireValue(roster && (!expected || roster.profile===expected), "Приглашение относится к другому профилю.");
  const id=await fingerprint(roster.root);
  let air:AirEndpoint|undefined;
  if (attachment!==undefined) {
    requireValue(roster.profile==="fast");
    const d=readUnverified(attachment);
    fields(d,["device","address","certificate","card"]);
    const signer=roster.devices.find(v=>v.id===d.device && !v.revoked);
    requireValue(signer && d.card===prevHash && typeof d.address==="string" && /^2[0-9a-f]{2}:[0-9a-f:]{1,36}$/i.test(d.address)
      && typeof d.certificate==="string" && /^[A-Za-z0-9+/]{160,2000}={0,2}$/.test(d.certificate));
    requireValue(new URL("http://["+d.address+"]/").hostname==="["+d.address.toLowerCase()+"]");
    await verify(AIR_ROUTE,attachment,signer.key);
    air={device:signer.id,address:d.address,certificate:d.certificate};
  }
  const {mailName,view}=presentation?.startsWith(MAIL_PREFIX)
    ?await verifyMailClaim(presentation,{head:prevHash!,profile:roster.profile,owner:id},roster.writer)
    :{mailName:undefined,view:presentation?await verifyShowcase(presentation,prevHash!,roster.writer):undefined};
  return {chain,roster,...(presentation?{presentation}:{}),persona:{id,fingerprint:id,profile:roster.profile,name:roster.name,callsign:roster.callsign,revision:roster.revision,devices:roster.devices,token,...(air ? {air} : {}),...(mailName?{mailName}:{}),...(view?{showcase:view}:{})}};
}
export async function signedCard(chain:string[], row:Roster, authority:SecretKey,view?:Showcase,writer=authority,mailName?:string) {
  requireValue(chain.length < MAX_REVISIONS, "Достигнут предел истории этой версии формата.");
  const token=await sign(ROSTER,row,authority);
  if(view||mailName)requireValue(writer.x===row.writer);
  if(mailName)return card([...chain,token],await signMailClaim({
    head:await digest(token),profile:row.profile,owner:await fingerprint(row.root),
  },mailName,view,writer));
  return card([...chain,token],view?await signShowcase(view,await digest(token),writer):undefined);
}
export async function inspectInvitation(token:string, expectedProfile?:Profile) { return (await history(token,expectedProfile)).persona; }
export async function confirmInvitation(token:string, typedFingerprint:string, expectedProfile:Profile) {
  const checked=await inspectInvitation(token,expectedProfile);
  requireValue(checked.fingerprint===hexFingerprint(typedFingerprint),"Отпечаток собеседника не совпадает.");
  return checked;
}
export async function updateInvitation(trustedToken:string,newToken:string,expectedProfile:Profile) {
  const trusted=await history(trustedToken,expectedProfile);
  if (trustedToken===newToken) return trusted.persona;
  const fresh=await history(newToken,expectedProfile);
  requireValue(trusted.persona.id===fresh.persona.id,"Изменился корень доверия. Сверьте новый отпечаток отдельно.");
  requireValue(fresh.chain.length>=trusted.chain.length && trusted.chain.every((entry,i)=>entry===fresh.chain[i]),
    "Получена устаревшая или расходящаяся история устройств. Автоматическое обновление запрещено.");
  if(fresh.chain.length===trusted.chain.length && trusted.presentation)
    requireValue(fresh.presentation===trusted.presentation,"Оформление изменилось без новой версии карточки.");
  return fresh.persona;
}

