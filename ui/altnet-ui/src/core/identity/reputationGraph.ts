import {digest,envelope,fields,requireValue,unpack} from "./accountCrypto";
import {evaluateReputationV2,inspectReputationV2Event,type ReputationV2Subject} from "./reputationV2";
import type {Profile} from "./accountRoster";

export const GRAPH_PREFIX="alt://reputation-graph/v2/";
const EVENT_PREFIX="alt://reputation/v2/";
const LIMIT=60000;
export type ReputationEvents=Record<Profile,string[]>;
export async function validateReputationEvents(value:unknown):Promise<ReputationEvents> {
  requireValue(!!value && typeof value==="object" && !Array.isArray(value) && Object.keys(value).sort().join(",")==="anon,fast");
  const result={} as ReputationEvents;
  for(const profile of ["anon","fast"] as const) {
    const records=(value as Record<string,unknown>)[profile];
    requireValue(Array.isArray(records) && records.length<=512,"Превышен размер истории оценок.");
    let bytes=0; const seen=new Set<string>(); result[profile]=[];
    for(const token of records) {
      requireValue(typeof token==="string" && token.startsWith(EVENT_PREFIX) && token.length<=LIMIT);
      bytes+=token.length;requireValue(bytes<=2*1024*1024);
      const id=await digest(token);requireValue(!seen.has(id));seen.add(id);result[profile].push(token);
    }
  }
  return result;
}
/** Graph bundles do not grant authority: every contained event is reverified. */
export function reputationGraphBundle(events:readonly string[]) {
  requireValue(Array.isArray(events) && events.length>0 && events.length<=256);
  const token=envelope(GRAPH_PREFIX,{events:[...events]});
  requireValue(token.length<=LIMIT,"История оценки слишком велика для отправки.");
  return token;
}
export async function inspectReputationGraph(token:string,profile:Profile,card:string) {
  requireValue(typeof token==="string" && token.length<=LIMIT);
  const box=unpack(GRAPH_PREFIX,token); fields(box,["events"]);
  requireValue(Array.isArray(box.events) && box.events.length>0 && box.events.length<=256 &&
    box.events.every((x:unknown)=>typeof x==="string" && x.startsWith(EVENT_PREFIX)));
  requireValue(new Set(box.events).size===box.events.length);
  requireValue(token===envelope(GRAPH_PREFIX,{events:box.events}));
  const first=await inspectReputationV2Event(box.events[0],profile,card);
  const subject:ReputationV2Subject={kind:first.event.kind,id:first.event.id};
  const result=await evaluateReputationV2(profile,card,subject,box.events);
  // Missing parents are not accepted: otherwise acknowledgment could discard
  // the only copy of a partial history.
  requireValue(result.state!=="incomplete" && result.state!=="empty","Неполная история оценки.");
  return {issuer:first.event.issuer,subject,result,events:box.events as string[]};
}
