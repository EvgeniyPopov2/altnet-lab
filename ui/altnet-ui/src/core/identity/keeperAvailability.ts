import type {Peer} from "../communities/rooms";
import {workspaceRecords} from "../nativeWorkspaceRecords";
import {accountService,type Profile} from "./accountService";
import {observation,sample,trusted} from "./custodians";

// Только подсказки для поиска. Нет содержимого, названий, IP или постоянного журнала.
// Срок короче обычного интервала повторного опроса малоактивных устройств.
export type IndexRow={id:string;header:string;lane?:number;lanes?:number};
type Entry={rows:IndexRow[];check:()=>void;at:number;latency:number};
type Health={entries:Map<string,Entry>;retry:Map<string,number>;jobs:Map<string,Promise<IndexRow[]>>;
  timer?:ReturnType<typeof setTimeout>;closed:boolean};
const sessions=new WeakMap<AbortSignal,Map<Profile,Health>>();
const foreground=new Map<Profile,number>();
const ttl=60000;
const key=(p:Peer)=>p.id+"|"+p.device;
function erase(state:Health){
  state.closed=true;
  clearTimeout(state.timer);
  state.entries.clear();
  state.retry.clear();
  state.jobs.clear();
}
export function clearKeeperAvailability(signal:AbortSignal,profile:Profile){
  const profiles=sessions.get(signal);
  const state=profiles?.get(profile);
  if(state)erase(state);
  profiles?.delete(profile);
}
function health(signal:AbortSignal,profile:Profile){
  signal.throwIfAborted();
  let profiles=sessions.get(signal);
  if(!profiles){
    const map=new Map<Profile,Health>();
    sessions.set(signal,map);
    signal.addEventListener("abort",()=>{map.forEach(erase);map.clear();},{once:true});
    profiles=map;
  }
  let state=profiles.get(profile);
  if(!state){
    state={entries:new Map(),retry:new Map(),jobs:new Map(),closed:false};
    profiles.set(profile,state);
  }
  return state;
}
export function prioritizeViewing(profile:Profile){
  foreground.set(profile,(foreground.get(profile)??0)+1);
  return ()=>{foreground.set(profile,Math.max(0,(foreground.get(profile)??0)-1));};
}

function expire(state:Health){
  clearTimeout(state.timer);
  const now=performance.now();
  let next=Infinity;
  for(const [id,e] of state.entries){
    if(now-e.at>=ttl||now<e.at)state.entries.delete(id);
    else next=Math.min(next,e.at+ttl);
  }
  if(Number.isFinite(next))state.timer=setTimeout(()=>expire(state),Math.ceil(next-now));
}

export function parseKeeperIndex(raw:unknown):IndexRow[]{
  if(!(raw instanceof ArrayBuffer)||raw.byteLength>192*1024+16)throw Error();
  const values=JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(raw));
  if(!Array.isArray(values)||values.length>32)throw Error();
  const rows:IndexRow[]=[];
  for(const row of values){
    if(!row||typeof row.id!=="string"||!/^[a-f0-9]{64}$/.test(row.id)||
       typeof row.header!=="string"||!row.header.length||row.header.length>4096)continue;
    const lanes=row.lanes??3,lane=row.lane;
    if(lane!==undefined&&(![3,6].includes(lanes)||!Number.isInteger(lane)||lane<0||lane>=lanes))continue;
    rows.push({id:row.id,header:row.header,lane,lanes:lane===undefined?undefined:lanes});
  }
  if(values.length&&!rows.length)throw Error();
  return rows;
}

export function keeperAvailability(signal:AbortSignal,profile:Profile){
  const state=health(signal,profile);
  function fresh(p:Peer){
    const id=key(p),e=state.entries.get(id);
    if(!e)return;
    try{
      e.check();
      if(!state.closed&&trusted(profile,p)&&performance.now()-e.at<ttl&&performance.now()>=e.at)return e;
    }catch{/* Смена пары или блокировка. */}
    state.entries.delete(id);
  }
  return {
    fresh,
    busy:()=>state.jobs.size>0,
    pending:(p:Peer)=>state.jobs.get(key(p)),
    forget(p:Peer){state.entries.delete(key(p));},
    rank<T extends Peer>(peers:T[]){
      const now=performance.now();
      const rank=(p:Peer)=>{
        const e=fresh(p);
        if(e?.rows.length)return e.latency;
        if((state.retry.get(key(p))??0)>now)return Infinity;
        return e?2e7:1e7;
      };
      return peers.map(p=>({p,n:rank(p)})).sort((a,b)=>a.n-b.n).map(v=>v.p);
    }
  };
}

// Один короткий раунд в свободной очереди. Запрос не содержит ID ролика или автора.
export async function refreshKeeperAvailability(profile:Profile,peers:Peer[],stop:AbortSignal,allowed:()=>boolean){
  const api=workspaceRecords();
  const idle=()=>!stop.aborted&&!foreground.get(profile)&&allowed();
  if(!api?.linuxSites||!idle())return 0;
  const contacts=peers.filter(p=>trusted(profile,p));
  if(!contacts.length)return 0;
  const first=accountService.fileContact(profile,contacts[0].id,contacts[0].device);
  const session=first.signal,state=health(session,profile);
  if(state.jobs.size)return 0;
  const valid=()=>!state.closed&&!session.aborted&&idle();
  const now=performance.now();
  for(const [id,until] of state.retry)if(until<=now)state.retry.delete(id);
  const known=keeperAvailability(session,profile);
  const candidates=sample(contacts,String(Math.floor(now/60000)),contacts.length)
    .filter(p=>!state.retry.has(key(p))&&!known.fresh(p));
  const jobs:Promise<IndexRow[]>[]=[];
  const owners=new Set<string>();
  for(const peer of candidates){
    if(!valid()||jobs.length>=(profile==="fast"?2:1))break;
    const id=key(peer);
    if(owners.has(peer.id)||state.jobs.has(id))continue;
    owners.add(peer.id);
    const task=(async()=>{
      const auth=accountService.fileContact(profile,peer.id,peer.device);
      if(auth.signal!==session||auth.owner!==first.owner||!trusted(profile,peer)||!valid())throw Error();
      const [raw]=await api.batch("contact-attachments",[{op:"attachment",key:"index",
        value:{profile,issuer:peer.id,device:peer.device}}]);
      auth.check();
      if(state.closed||session.aborted||stop.aborted||!trusted(profile,peer))throw Error();
      const rows=parseKeeperIndex(raw);
      const at=performance.now();
      observation(session,profile).note(peer,true,!!rows.length);
      state.entries.set(id,{rows,at,latency:at-now,check:auth.check});
      if(state.entries.size>12)state.entries.delete(state.entries.keys().next().value!);
      expire(state);
      return rows;
    })().catch(error=>{
      if(valid()&&trusted(profile,peer)){
        state.retry.set(id,performance.now()+90000);
        if(state.retry.size>128)state.retry.delete(state.retry.keys().next().value!);
      }
      throw error;
    }).finally(()=>{state.jobs.delete(id);});
    state.jobs.set(id,task);
    jobs.push(task);
  }
  await Promise.allSettled(jobs);
  return jobs.length;
}
