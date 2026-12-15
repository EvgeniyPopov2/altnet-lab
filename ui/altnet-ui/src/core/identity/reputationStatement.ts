import {digest, envelope, fields, readUnverified, requireValue, unpack, verify} from "./accountCrypto";
import {card as rosterCard, history, type Profile} from "./accountRoster";
import {reputationId, type ReputationEntry, type ReputationKind, type ReputationMark} from "./reputation";

const PREFIX="alt://reputation/v1/";
const CARD_PREFIX="alt://contact/v1/";
const TYPE="altnet-reputation-v1+jws";

/** Canonicalize only the unsigned wrapper; the signed bytes remain unchanged.
 * This is a comparison key, never a substitute for signature validation. */
export function canonicalReputationStatement(token:string) {
  const wrapper=unpack(PREFIX,token);
  fields(wrapper,["card","signature"]);
  requireValue(typeof wrapper.card==="string" && typeof wrapper.signature==="string");
  return envelope(PREFIX,{card:wrapper.card,signature:wrapper.signature});
}
/** Also accepts old noncanonical records without rewriting their stored IDs. */
export function sameReputationDocument(left:string,right:string) {
  if(left===right)return true;
  if(!left.startsWith(PREFIX)||!right.startsWith(PREFIX))return false;
  try{return canonicalReputationStatement(left)===canonicalReputationStatement(right);}
  catch{return false;}
}

type Statement = {
  v:1; profile:Profile; issuer:string; device:string; card:string;
  kind:ReputationKind; id:string; mark:ReputationMark;
};

function validate(value:unknown): asserts value is Statement {
  fields(value,["v","profile","issuer","device","card","kind","id","mark"]);
  const row=value as Statement;
  requireValue(row.v===1 && (row.profile==="anon" || row.profile==="fast"));
  requireValue(/^[a-f0-9]{64}$/.test(row.issuer) && /^[a-f0-9]{64}$/.test(row.device) && /^[a-f0-9]{64}$/.test(row.card));
  requireValue(row.kind==="person" || row.kind==="content");
  requireValue(row.mark==="trusted" || row.mark==="caution" || row.mark==="blocked");
  requireValue(typeof row.id==="string" && reputationId(row.kind,row.id)===row.id);
  requireValue(row.kind!=="person" || row.id!==row.issuer,"Нельзя оценить собственный профиль.");
}

export async function makeReputationStatement(source:string, device:string, entry:ReputationEntry,
  signer:(payload:Statement)=>Promise<string>) {
  // Cards with live route attachments are deliberately excluded.
  requireValue(Array.isArray(unpack(CARD_PREFIX,source)),"Карточка с сетевым адресом не поддерживается.");
  const owner=await history(source);
  // Для проверки устройства нужна подписанная история без необязательной витрины.
  const card=rosterCard(owner.chain);
  requireValue(owner.roster.devices.some(d=>d.id===device && !d.revoked),"Устройство отозвано.");
  const payload:Statement={v:1,profile:owner.roster.profile,issuer:owner.persona.id,device,card:await digest(card),
    kind:entry.kind,id:entry.id,mark:entry.mark};
  validate(payload);
  const signature=await signer(payload);
  return envelope(PREFIX,{card,signature});
}

export async function inspectReputationStatement(token:string, expectedProfile?:Profile, verifiedContactCard?:string) {
  const wrapper=unpack(PREFIX,token);
  fields(wrapper,["card","signature"]);
  requireValue(typeof wrapper.card==="string" && typeof wrapper.signature==="string");
  requireValue(Array.isArray(unpack(CARD_PREFIX,wrapper.card)),"Карточка с сетевым адресом не поддерживается.");
  const owner=await history(wrapper.card,expectedProfile);
  const untrusted=readUnverified(wrapper.signature);
  validate(untrusted);
  requireValue(untrusted.profile===owner.roster.profile && untrusted.issuer===owner.persona.id &&
    untrusted.card===await digest(wrapper.card),"Оценка не соответствует подписанной карточке.");
  const device=owner.roster.devices.find(d=>d.id===untrusted.device && !d.revoked);
  requireValue(device,"На момент карточки устройство не было действующим.");
  const payload=await verify(TYPE,wrapper.signature,device.key);
  validate(payload);
  let authority:"historical-card"|"verified-contact-card"="historical-card";
  let checkedRevision=owner.roster.revision;
  if (verifiedContactCard!==undefined) {
    const current=await history(verifiedContactCard,payload.profile);
    requireValue(current.persona.id===payload.issuer && current.chain.length>=owner.chain.length &&
      owner.chain.every((row,index)=>row===current.chain[index]),"Карточка контакта устарела или история расходится.");
    requireValue(current.roster.devices.some(d=>d.id===payload.device && d.key===device.key && !d.revoked),
      "Устройство отозвано в проверенной карточке контакта.");
    authority="verified-contact-card";
    checkedRevision=current.roster.revision;
  }
  return {profile:payload.profile,issuer:payload.issuer,device:payload.device,
    kind:payload.kind,id:payload.id,mark:payload.mark,card:wrapper.card,authority,checkedRevision};
}

export {TYPE as REPUTATION_STATEMENT_TYPE};
