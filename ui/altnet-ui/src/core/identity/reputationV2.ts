/**
 * Experimental causal core, not yet connected to storage, exchange or UI.
 * Callers must persist the complete verified graph before acknowledging events;
 * this module cannot detect a rollback or a head deliberately omitted by a peer.
 */
import {binaryString,digest,envelope,fields,random,readUnverified,record,requireValue,unpack,verify} from "./accountCrypto";
import {card as rosterCard,history,type History,type Profile} from "./accountRoster";
import {reputationId,type ReputationKind,type ReputationMark} from "./reputation";

const PREFIX="alt://reputation/v2/";
const CARD_PREFIX="alt://contact/v1/";
export const REPUTATION_V2_TYPE="altnet-reputation-v2+jws";
const hex=/^[a-f0-9]{64}$/;
const MAX_EVENTS=256, MAX_EVENT_LENGTH=60000, MAX_TOTAL=2*1024*1024, MAX_PARENTS=16;

export type ReputationV2Event={v:2;profile:Profile;issuer:string;device:string;card:string;
  kind:ReputationKind;id:string;mark:ReputationMark|null;parents:string[];nonce:string};
export type ReputationV2Subject={kind:ReputationKind;id:string};
type Checked={event:ReputationV2Event;hash:string};
export type ReputationV2Result={state:"empty"|"incomplete"|"conflict"|"active"|"revoked";
  heads:string[];missing:string[];mark:ReputationMark|null};

function validate(value:unknown):asserts value is ReputationV2Event {
  fields(value,["v","profile","issuer","device","card","kind","id","mark","parents","nonce"]);
  const p=value as ReputationV2Event;
  requireValue(p.v===2 && (p.profile==="fast" || p.profile==="anon"));
  requireValue(hex.test(p.issuer) && hex.test(p.device) && hex.test(p.card));
  requireValue(p.kind==="person" || p.kind==="content");
  requireValue(typeof p.id==="string" && reputationId(p.kind,p.id)===p.id && (p.kind!=="person" || p.id!==p.issuer));
  requireValue(p.mark===null || p.mark==="trusted" || p.mark==="caution" || p.mark==="blocked");
  requireValue(Array.isArray(p.parents) && p.parents.length<=MAX_PARENTS &&
    p.parents.every((id,i)=>typeof id==="string" && hex.test(id) && (i===0 || p.parents[i-1]<id)));
  binaryString(p.nonce,32);
}

export async function makeReputationV2Event(source:string,device:string,subject:ReputationV2Subject,
  mark:ReputationMark|null,parents:readonly string[],signer:(event:ReputationV2Event)=>Promise<string>) {
  requireValue(Array.isArray(unpack(CARD_PREFIX,source)));
  const owner=await history(source);
  const card=rosterCard(owner.chain);
  requireValue(owner.roster.devices.some(d=>d.id===device && !d.revoked));
  const event:ReputationV2Event={v:2,profile:owner.roster.profile,issuer:owner.persona.id,device,
    card:await digest(card),kind:subject.kind,id:subject.id,mark,parents:[...parents],nonce:random()};
  validate(event);
  const signature=await signer(event);
  const token=envelope(PREFIX,{card,signature});
  requireValue(token.length<=MAX_EVENT_LENGTH);
  return token;
}

async function inspectEvent(token:string,profile:Profile,verifiedCard:string,
  readHistory:(card:string,profile:Profile)=>Promise<History>,allowRevoked=false):Promise<Checked> {
  requireValue(typeof token==="string" && token.length<=MAX_EVENT_LENGTH);
  const wrapper=unpack(PREFIX,token);
  fields(wrapper,["card","signature"]);
  requireValue(typeof wrapper.card==="string" && typeof wrapper.signature==="string");
  // Event IDs hash the entire envelope. Accept exactly the encoding produced
  // by the signer so intermediaries cannot repackage one signature as a fork.
  requireValue(token===envelope(PREFIX,{card:wrapper.card,signature:wrapper.signature}),"Неканоническая оболочка оценки.");
  requireValue(Array.isArray(unpack(CARD_PREFIX,wrapper.card)));
  const original=await readHistory(wrapper.card,profile), candidate=readUnverified(wrapper.signature);
  validate(candidate);
  requireValue(candidate.profile===profile && candidate.issuer===original.persona.id && candidate.card===await digest(wrapper.card));
  const device=original.roster.devices.find(d=>d.id===candidate.device && !d.revoked);
  requireValue(device);
  const event=await verify(REPUTATION_V2_TYPE,wrapper.signature,device.key);
  validate(event);
  const current=await readHistory(verifiedCard,profile);
  requireValue(current.persona.id===event.issuer && current.chain.length>=original.chain.length &&
    original.chain.every((v,i)=>v===current.chain[i]));
  requireValue(current.roster.devices.some(d=>d.id===event.device && d.key===device.key && (allowRevoked || !d.revoked)));
  return {event,hash:await digest(token)};
}
export async function inspectReputationV2Event(token:string,profile:Profile,verifiedCard:string):Promise<Checked> {
  return inspectEvent(token,profile,verifiedCard,history);
}
/** Prove migration was signed by this historical key; never use to count a vote. */
export async function inspectReputationV2HistoricalEvent(token:string,profile:Profile,verifiedCard:string):Promise<Checked> {
  return inspectEvent(token,profile,verifiedCard,history,true);
}

/** Evaluate only a fully retained graph for one verified author and one subject. */
export async function evaluateReputationV2(profile:Profile,verifiedCard:string,subject:ReputationV2Subject,
  documents:readonly string[],signal?:AbortSignal):Promise<ReputationV2Result> {
  signal?.throwIfAborted();
  requireValue(Array.isArray(documents) && documents.length<=MAX_EVENTS);
  requireValue(subject.kind==="person" || subject.kind==="content");
  const subjectId=reputationId(subject.kind,subject.id);
  const nodes=new Map<string,ReputationV2Event>();
  const cache=new Map<string,Promise<History>>();
  let cardWork=0;
  const readHistory=(card:string,requested:Profile)=>{
    let result=cache.get(card);
    if(!result) {
      const packed=unpack(CARD_PREFIX,card);
      const chain=Array.isArray(packed)?packed:record(packed)?packed.chain:undefined;
      requireValue(Array.isArray(chain) && chain.length>0);
      cardWork+=chain.length;
      requireValue(cardWork<=512,"Слишком большая суммарная история карточек.");
      result=history(card,requested);cache.set(card,result);
    }
    return result;
  };
  let total=0;
  for(const token of new Set(documents)) {
    signal?.throwIfAborted();
    requireValue(typeof token==="string" && token.length<=MAX_EVENT_LENGTH);
    total+=token.length; requireValue(total<=MAX_TOTAL);
    const {event,hash}=await inspectEvent(token,profile,verifiedCard,readHistory);
    signal?.throwIfAborted();
    requireValue(event.kind===subject.kind && event.id===subjectId);
    nodes.set(hash,event);
  }
  if(!nodes.size) return {state:"empty",heads:[],missing:[],mark:null};
  const referenced=new Set<string>(),missing=new Set<string>();
  for(const [hash,event] of nodes) for(const parent of event.parents) {
    requireValue(parent!==hash);
    referenced.add(parent);
    if(!nodes.has(parent))missing.add(parent);
  }
  const heads=[...nodes.keys()].filter(hash=>!referenced.has(hash)).sort();
  if(missing.size) return {state:"incomplete",heads,missing:[...missing].sort(),mark:null};
  // Every finite acyclic graph has a head. Verify acyclicity explicitly so a
  // malformed graph can never be interpreted as a completed withdrawal.
  const done=new Set<string>(),visiting=new Set<string>();
  function visit(hash:string) {
    if(done.has(hash))return;
    requireValue(!visiting.has(hash),"Цикл истории оценки.");
    visiting.add(hash);
    for(const parent of nodes.get(hash)!.parents)visit(parent);
    visiting.delete(hash);done.add(hash);
  }
  for(const hash of nodes.keys())visit(hash);
  if(heads.length!==1)return {state:"conflict",heads,missing:[],mark:null};
  const mark=nodes.get(heads[0])!.mark;
  return {state:mark===null?"revoked":"active",heads,missing:[],mark};
}
