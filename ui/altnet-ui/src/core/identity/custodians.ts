import {accountService,type Profile} from "./accountService";
import {workspaceRecords} from "../nativeWorkspaceRecords";
import type {Peer} from "../communities/rooms";
import type {ContactDevice} from "./fileTransfer";

export type StoragePolicy={quota:number;mode:number;paused:boolean;enabled:boolean;used:number;done:number;count:number;free:number;fragments:number;reserve:number};
export async function storagePolicy(profile:Profile,action:"settings"|"usage"|"purge"="usage",settings?:Pick<StoragePolicy,"quota"|"mode"|"paused">){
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
export type Candidate=ContactDevice&{capacity:number;latency:number};
export function choose(candidates:Candidate[],size:number,limit:2|4=2){
  const selected:Candidate[]=[];
  for(const p of [...candidates].sort((a,b)=>a.latency-b.latency||b.capacity-a.capacity)){
    if(!Number.isFinite(p.latency)||p.latency<0||!Number.isSafeInteger(p.capacity)||p.capacity<size||
       selected.some(c=>c.id===p.id||c.device===p.device))continue;
    selected.push(p);
    if(selected.length===limit)break;
  }
  return selected;
}
