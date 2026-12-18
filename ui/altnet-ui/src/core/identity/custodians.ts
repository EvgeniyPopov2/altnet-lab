import {accountService,type Profile} from "./accountService";
import {workspaceRecords} from "../nativeWorkspaceRecords";
import {OutageHistory} from "./placement";
import type {Peer} from "../communities/rooms";
import type {ContactDevice} from "./fileTransfer";

export type StoragePolicy={autonomous?:boolean;delegates?:string[];keeper?:{candidates?:number;queued?:number;replenished?:number;copying?:number;preventive?:number;waiting?:number;covered?:number;autonomous?:boolean;active?:number;stored?:number;total?:number;until?:number;scope:string;paired:boolean;ready?:number;checked?:number};permanent?:boolean;background?:number;incoming?:number;outgoing?:number;exhausted?:boolean;pending?:string[];quota:number;mode:number;paused:boolean;enabled:boolean;used:number;done:number;count:number;free:number;fragments:number;reserve:number};
export async function storagePolicy(profile:Profile,action:"settings"|"usage"|"purge"="usage",settings?:Pick<StoragePolicy,"quota"|"mode"|"paused"|"permanent"|"background"|"autonomous"|"delegates">|{delegates:string[]}){
  const me=accountService.getSnapshot().profiles?.[profile];
  if(!me)throw Error();
  const [data]=await workspaceRecords()!.batch("contact-attachments",[{op:"attachment",key:action,
    value:{profile,issuer:me.id,device:me.deviceId,...settings}}]);
  if(!(data instanceof ArrayBuffer))throw Error();
  return JSON.parse(new TextDecoder().decode(data)) as StoragePolicy;
}
export function trusted(profile:Profile,p:Peer){
  const snap=accountService.getSnapshot();
  return !!snap.reputation?.[profile].some(m=>m.kind==="person"&&m.id===p.id&&m.mark==="trusted")&&
    !!snap.profiles?.[profile].contacts.find(c=>c.id===p.id)?.devices.some(d=>d.id===p.device&&!d.revoked);
}

// Стабильная выборка для данной пары, разная для разных отправок.
// Ограничиваем число запросов независимо от общего размера сети.
export function sample<T extends Peer>(candidates:T[],seed:string,limit=6){
  function score(key:string){
    let h=2166136261;
    for(const c of seed+key)h=Math.imul(h^c.charCodeAt(0),16777619);
    return h>>>0;
  }
  return [...candidates].sort((a,b)=>score(a.device)-score(b.device)).slice(0,limit);
}
export type Candidate=ContactDevice&{pool?:boolean;refill?:boolean;rateKiB?:number;spare3?:number;spare6?:number;network?:number;machine?:number;host?:string;pin?:string;six?:boolean;capacity:number;latency:number;stability?:number;permanent?:boolean;resilient?:boolean;autonomous?:boolean};
export function choose(candidates:Candidate[],size:number,limit:2|4|6|8=2){
  const selected:Candidate[]=[];
  for(const p of [...candidates].sort((a,b)=>(b.stability??0)-(a.stability??0)||Number(!!b.permanent)-Number(!!a.permanent)||a.latency-b.latency||b.capacity-a.capacity)){
    if(!Number.isFinite(p.latency)||p.latency<0||!Number.isSafeInteger(p.capacity)||p.capacity<size||
       selected.some(c=>c.id===p.id||c.device===p.device))continue;
    selected.push(p);
    if(selected.length===limit)break;
  }
  return selected;
}

// История ограничена текущим открытым профилем. Она не попадает в карточки,
// рейтинг и журнал. За один интервал учитываем максимум один успешный ответ.
type Sample={seen:number;last:number;score:number;hasParts:boolean};
const sessions=new WeakMap<AbortSignal,Map<string,Sample>>();
const faults=new WeakMap<AbortSignal,Map<Profile,OutageHistory>>();
export function observation(signal:AbortSignal,profile:Profile){
  let history=sessions.get(signal);
  if(!history){
    const map=new Map<string,Sample>();
    history=map;
    if(!signal.aborted){
      sessions.set(signal,map);
      signal.addEventListener("abort",()=>map.clear(),{once:true});
    }
  }
  const profiles=faults.get(signal)??new Map<Profile,OutageHistory>();
  if(!signal.aborted&&!faults.has(signal)){
    faults.set(signal,profiles);
    signal.addEventListener("abort",()=>{for(const r of profiles.values())r.clear();profiles.clear();},{once:true});
  }
  if(!profiles.has(profile))profiles.set(profile,new OutageHistory());
  const key=(p:Peer)=>[profile,p.id,p.device].join("|");
  const current=(p:Peer)=>{
    const row=history.get(key(p));
    if(row&&performance.now()-row.last<15*60000)return row;
  };
  return {
    outages:profiles.get(profile)!,
    note(p:Peer,ok:boolean,hasParts?:boolean){
      if(signal.aborted)return;
      const row=current(p);
      const now=performance.now();
      const elapsed=!row||now-row.seen>=30000;
      const score=ok?Math.min(3,(row?.score??0)+Number(elapsed)):Math.max(-3,(row?.score??0)-2);
      history.delete(key(p));
      history.set(key(p),{last:now,seen:elapsed?now:row!.seen,score,hasParts:hasParts??row?.hasParts??false});
      if(history.size>512)history.delete(history.keys().next().value!);
    },
    score(p:Peer){return current(p)?.score??0;},
    lookup<T extends Peer>(pool:T[],seed:string){
      const known=pool.filter(p=>current(p)?.hasParts).sort((a,b)=>(current(b)?.last??0)-(current(a)?.last??0)).slice(0,6);
      return [...known,...sample(pool.filter(p=>!known.includes(p)),seed,12-known.length)];
    }
  };
}

// Сначала даём шанс разным владельцам. Второе устройство — запасной вариант.
export function distinctSample<T extends Peer>(pool:T[],seed:string,limit:number){
  const first=new Map<string,T>(),rest:T[]=[];
  for(const p of sample(pool,seed,pool.length)){
    if(first.has(p.id))rest.push(p);
    else first.set(p.id,p);
  }
  return [...first.values(),...rest].slice(0,limit);
}

// Пригодность к роли резерва подтверждает сам узел. Первичные участники
// должны понимать расширенный список, даже если они сами не дежурят.
export function teamWithReserve(candidates:Candidate[],size:number){
  const ranked=choose(candidates.filter(p=>p.resilient),size,8);
  const standby=ranked.filter(p=>p.permanent).sort((a,b)=>Number(!!b.autonomous)-Number(!!a.autonomous))
    .slice(0,Math.max(1,ranked.length-6));
  if(!standby.length||ranked.length<7)return [];
  const first=ranked.filter(p=>!standby.includes(p)).slice(0,6);
  return [...first,...standby];
}

export function smallTeam(candidates:Candidate[],size:number){
  const ranked=choose(candidates,size,4);
  if(ranked.length!==4)return ranked;
  const standby=ranked.find(p=>p.autonomous&&p.permanent);
  return standby?[...ranked.filter(p=>p!==standby),standby]:ranked;
}
