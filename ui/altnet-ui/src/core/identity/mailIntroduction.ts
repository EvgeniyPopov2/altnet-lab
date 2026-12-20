import {binaryString,digest,fields,readUnverified,requireValue,sign,verify,type SecretKey} from "./accountCrypto";
import {card,history,type Profile} from "./accountRoster";
import {checkChain,type MailChain} from "./mailChain";
import {validMailName} from "./mailClaim";

export type MailPeer={id:string;device:string};
export type Challenge={profile:Profile;nonce:string;until:number;name:string;via:MailPeer;requester:MailPeer;chain?:MailChain};
export type Introduction=Challenge&{kind:"ask"|"answer";device:string;card:string};
const CHAIN_TYPE="altnet-mail-introduction-v2+jws";
const TYPE="altnet-mail-introduction-v1+jws";
export const FIND_WINDOW=12*3600*1000;
export const FIND_LIMIT=48*1024;
export const samePeer=(a:MailPeer,b:MailPeer)=>a.id===b.id&&a.device===b.device;
export function checkPeer(p:unknown):asserts p is MailPeer{
  fields(p,["id","device"]);
  for(const key of [p.id,p.device])requireValue(typeof key==="string"&&/^[a-f0-9]{64}$/.test(key));
}
export function checkChallenge(q:Challenge,profile:Profile){
  if(q.chain!==undefined)checkChain(q.chain);
  checkPeer(q.via);checkPeer(q.requester);binaryString(q.nonce,24);
  requireValue(q.profile===profile&&(profile==="anon"||profile==="fast")&&validMailName(q.name)&&
    q.via.id!==q.requester.id&&Number.isSafeInteger(q.until)&&q.until>Date.now()&&q.until<=Date.now()+FIND_WINDOW+60000);
}
export function matchesChallenge(a:Challenge,b:Challenge){
  return a.profile===b.profile&&a.nonce===b.nonce&&a.name===b.name&&a.until===b.until&&
    samePeer(a.requester,b.requester)&&samePeer(a.via,b.via)&&
    a.chain?.entry===b.chain?.entry&&a.chain?.limit===b.chain?.limit&&a.chain?.x===b.chain?.x&&a.chain?.y===b.chain?.y;
}
export async function makeIntroduction(kind:Introduction["kind"],q:Challenge,token:string,device:string,key:SecretKey){
  fields(q,["profile","nonce","until","name","via","requester",...(q.chain?["chain"]:[])]);
  checkChallenge(q,q.profile);
  const own=await history(token,q.profile);
  const self={id:own.persona.id,device};
  requireValue(own.roster.devices.some(d=>!d.revoked&&d.id===device&&d.key===key.x));
  requireValue(self.id!==q.via.id&&(kind==="ask"?samePeer(self,q.requester):
    kind==="answer"&&self.id!==q.requester.id&&own.persona.mailName===q.name));
  const wire=q.chain?{profile:q.profile,nonce:q.nonce,until:q.until,name:q.name,requester:q.requester,chain:q.chain}:q;
  const proof=await sign(q.chain?CHAIN_TYPE:TYPE,{...wire,kind,device,card:card(own.chain,kind==="answer"?own.presentation:undefined)},key);
  requireValue(proof.length<=FIND_LIMIT,"Карточка слишком велика для поиска. Передайте её лично.");
  return proof;
}
export async function inspectIntroduction(proof:string,profile:Profile,via?:MailPeer){
  requireValue(typeof proof==="string"&&proof.length<=FIND_LIMIT);
  const raw=readUnverified(proof);
  fields(raw,["kind","profile","nonce","until","name",via?"chain":"via","requester","device","card"]);
  const q=(via?{...raw,via}:raw) as Introduction;
  if(via)checkChain(q.chain);
  checkChallenge(q,profile);
  const {persona,chain,presentation}=await history(q.card,profile);
  requireValue(q.card===card(chain,presentation)&&!persona.air&&persona.id!==q.via.id);
  const sender={id:persona.id,device:q.device};
  requireValue(q.kind==="ask"?samePeer(sender,q.requester)&&!presentation:
    q.kind==="answer"&&persona.id!==q.requester.id&&persona.mailName===q.name);
  const signer=persona.devices.find(d=>d.id===q.device&&!d.revoked);
  requireValue(signer);
  await verify(via?CHAIN_TYPE:TYPE,proof,signer.key);
  return {q,persona,sender,head:await digest(chain[chain.length-1])};
}
