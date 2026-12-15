/**
 * Экспериментальный корневой checkpoint. Не подключён к интерфейсу или сети.
 * Одной подписью нельзя доказать время создания старого события или то, что
 * получатель видел все ветви. Переданный acceptedIds должен происходить из
 * уже проверенного, защищённого локального журнала ровно по одному автору и
 * объекту, а previous и trustedHeads — из того же снимка CAS. Нельзя
 * предоставлять их из сети или фильтровать известные события.
 */
import {binaryString,digest,envelope,fields,readUnverified,requireValue,unpack,verify} from "./accountCrypto";
import {history,type Profile} from "./accountRoster";
import {reputationId,type ReputationMark} from "./reputation";
import {inspectReputationV2HistoricalEvent,type ReputationV2Subject} from "./reputationV2";

const PREFIX="alt://reputation-checkpoint/v1/",CARD="alt://contact/v1/";
export const REPUTATION_CHECKPOINT_TYPE="altnet-reputation-root-checkpoint-v1+jws";
const hex=/^[a-f0-9]{64}$/;
export type RootCheckpoint={v:1;profile:Profile;issuer:string;card:string;kind:"person"|"content";id:string;
  mark:ReputationMark|null;parents:string[];previous:string|null};
function validate(value:unknown):asserts value is RootCheckpoint {
  fields(value,["v","profile","issuer","card","kind","id","mark","parents","previous"]);
  const c=value as RootCheckpoint;
  requireValue(c.v===1 && (c.profile==="fast"||c.profile==="anon") && hex.test(c.issuer) && hex.test(c.card));
  requireValue((c.kind==="person"||c.kind==="content") && typeof c.id==="string" && reputationId(c.kind,c.id)===c.id);
  requireValue(c.kind!=="person"||c.id!==c.issuer);
  requireValue(c.mark===null||c.mark==="trusted"||c.mark==="caution"||c.mark==="blocked");
  requireValue(Array.isArray(c.parents) && c.parents.length<=16 && c.parents.every((p,i)=>hex.test(p) && (i===0||c.parents[i-1]<p)));
  requireValue(c.previous===null || hex.test(c.previous));
}
export async function makeRootCheckpoint(card:string,subject:ReputationV2Subject,mark:ReputationMark|null,
  parents:readonly string[],previous:string|null,signer:(claims:RootCheckpoint)=>Promise<string>) {
  requireValue(Array.isArray(unpack(CARD,card)));
  const owner=await history(card),claims:RootCheckpoint={v:1,profile:owner.roster.profile,issuer:owner.persona.id,
    card:await digest(card),kind:subject.kind,id:subject.id,mark,parents:[...parents],previous};
  validate(claims);
  const signature=await signer(claims),token=envelope(PREFIX,{card,signature});
  requireValue(token.length<=60000);
  return token;
}

/** Fail-closed: local accepted IDs and previous checkpoint must be from trusted storage. */
export async function verifyRootCheckpoint(token:string,profile:Profile,currentCard:string,
  acceptedDocuments:readonly string[],acceptedIds:ReadonlySet<string>,previous:string|null,trustedHeads:readonly string[]) {
  requireValue(typeof token==="string" && token.length<=60000 && Array.isArray(acceptedDocuments) && acceptedDocuments.length>0 && acceptedDocuments.length<=256);
  requireValue(Array.isArray(trustedHeads) && trustedHeads.length>0 && trustedHeads.length<=16 &&
    trustedHeads.every((p,i)=>hex.test(p) && (i===0||trustedHeads[i-1]<p)));
  const wrapper=unpack(PREFIX,token);fields(wrapper,["card","signature"]);
  requireValue(typeof wrapper.card==="string" && typeof wrapper.signature==="string" && token===envelope(PREFIX,{card:wrapper.card,signature:wrapper.signature}));
  requireValue(Array.isArray(unpack(CARD,wrapper.card)));
  const claimed=readUnverified(wrapper.signature);validate(claimed);
  const signedCard=await history(wrapper.card,profile),current=await history(currentCard,profile);
  requireValue(signedCard.persona.id===claimed.issuer && current.persona.id===claimed.issuer &&
    current.chain.length>=signedCard.chain.length && signedCard.chain.every((v,i)=>v===current.chain[i]) &&
    claimed.card===await digest(wrapper.card));
  binaryString(current.roster.root,32);
  const claims=await verify(REPUTATION_CHECKPOINT_TYPE,wrapper.signature,current.roster.root);validate(claims);
  requireValue(claims.profile===profile && claims.issuer===current.persona.id && claims.previous===previous);
  const nodes=new Map<string,string[]>();
  for(const document of acceptedDocuments) {
    const id=await digest(document);requireValue(acceptedIds.has(id) && !nodes.has(id));
    const {event}=await inspectReputationV2HistoricalEvent(document,profile,currentCard);
    requireValue(event.issuer===claims.issuer && event.kind===claims.kind && event.id===claims.id);
    nodes.set(id,event.parents);
  }
  requireValue(nodes.size===acceptedIds.size && [...acceptedIds].every(id=>nodes.has(id)),
    "Checkpoint не содержит все сохранённые события объекта.");
  const referenced=new Set<string>(),visiting=new Set<string>(),done=new Set<string>();
  const visit=(id:string)=>{
    if(done.has(id))return;requireValue(!visiting.has(id) && nodes.has(id),"История неполная или содержит цикл.");
    visiting.add(id);
    for(const parent of nodes.get(id)!) {referenced.add(parent);visit(parent);}
    visiting.delete(id);done.add(id);
  };
  for(const id of nodes.keys())visit(id);
  const heads=[...nodes.keys()].filter(id=>!referenced.has(id)).sort();
  requireValue(JSON.stringify(heads)===JSON.stringify(trustedHeads) && JSON.stringify(heads)===JSON.stringify(claims.parents),
    "Checkpoint не охватывает сохранённые ветви.");
  return {id:await digest(token),claims};
}
