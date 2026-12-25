import {base64url} from "multiformats/bases/base64";
import type {accountService} from "../identity/accountService";
import {album} from "../communities/album";
import {bytes,digest,requireValue} from "../identity/accountCrypto";
import {workspaceRecords} from "../nativeWorkspaceRecords";
import {filmIndex,parseSiteRoot} from "./ipfsSitePackage";
import {volumeBlocks} from "./film";
import {fetchMovie,watchPlan,type MovieTransfer} from "./movieLibrary";
import {movieTitle,type Clip} from "./movieShelf";

export type Vault=Awaited<ReturnType<typeof accountService.offlineMusic>>;
export type SavedSong=Clip & {cover?:string;size:number;kind:"music"};
type Entry=SavedSong & {parts:number;secret:string};
export type Op={key:string;op:"add"|"put"|"read"|"delete";value?:string|ArrayBuffer};
const database="altnet-offline-audio";
export const songLimit=64*1024**2,libraryLimit=256*1024**2;
let local:Promise<IDBDatabase>|undefined;
// Installed clients store records under the persistent application principal.
// The browser development build uses its own origin, never an internet tab.
export async function batch(v:Vault,ops:Op[]):Promise<unknown[]>{
  v.check();
  const native=workspaceRecords();
  if(native){
    const results=await native.batch(database,ops);
    v.check();
    return results;
  }
  if(location.protocol==="resource:")throw Error();
  local??=new Promise<IDBDatabase>((resolve,reject)=>{
    const req=indexedDB.open(database,1);
    req.onupgradeneeded=()=>req.result.createObjectStore("music");
    req.onsuccess=()=>resolve(req.result);
    req.onerror=()=>{local=undefined;reject(Error());};
  });
  const db=await local;
  v.check();
  return new Promise((resolve,reject)=>{
    const tx=db.transaction("music",ops.every(o=>o.op==="read")?"readonly":"readwrite");
    const store=tx.objectStore("music"),results:unknown[]=[];
    const abort=()=>{try{tx.abort();}catch{/* Already committed. */}};
    v.signal.addEventListener("abort",abort,{once:true});
    tx.onabort=()=>{v.signal.removeEventListener("abort",abort);reject(Error());};
    tx.oncomplete=()=>{
      v.signal.removeEventListener("abort",abort);
      try{v.check();resolve(results);}catch{reject(Error());}
    };
    try{
      ops.forEach(({op,key,value},i)=>{
        if(op==="read"){
          const r=store.get(key);
          r.onsuccess=()=>{results[i]=r.result;};
        }else if(op==="delete")store.delete(key);
        else store[op](value,key);
      });
    }catch{abort();}
  });
}
export const keyFor=async(v:Vault,cid:string,i:number)=>v.profile+":"+await digest(v.scope+"|"+cid+"|"+i);
export const indexKey=(v:Vault)=>v.profile+":"+v.scope;
async function index(v:Vault):Promise<Entry[]>{
  requireValue(v.section==="music");
  const [raw]=await batch(v,[{op:"read",key:indexKey(v)}]);
  if(raw===undefined||raw===null)return [];
  requireValue(typeof raw==="string");
  const rows:Entry[]=JSON.parse(await v.cipher("read",raw));
  requireValue(Array.isArray(rows)&&rows.length<=512&&new Set(rows.map(r=>r.cid)).size===rows.length);
  for(const row of rows)requireValue(row.kind==="music"&&parseSiteRoot(row.cid).toString()===row.cid&&
    row.title===movieTitle(row.title)&&Number.isSafeInteger(row.size)&&row.size>0&&row.size<=songLimit+2*1024**2&&
    Number.isInteger(row.parts)&&row.parts>=1&&row.parts<=8&&base64url.decode(row.secret).length===32);
  return rows;
}
async function commit(v:Vault,rows:Entry[],data:Op[]){
  requireValue(rows.length<=512&&rows.reduce((n,r)=>n+r.size,0)<=libraryLimit);
  const value=await v.cipher("write",JSON.stringify(rows));
  await batch(v,[...data,{op:"put",key:indexKey(v),value}]);
}
export async function savedMusic(v:Vault):Promise<SavedSong[]>{
  return (await index(v)).map(({cid,size,title,kind,cover})=>({cid,size,title,kind,...album({cover})}));
}
let serial=Promise.resolve();
export function writer(v:Vault,fn:()=>Promise<void>){
  const job=serial.then(async()=>{if(navigator.locks)await navigator.locks.request(database+":"+v.scope,fn);else await fn();});
  serial=job.catch(()=>{});
  return job;
}
export async function removeMusic(v:Vault,cid:string){
  return writer(v,async()=>{
    const rows=await index(v),old=rows.find(r=>r.cid===cid);
    if(!old)return;
    const ops=await Promise.all(Array.from({length:old.parts+1},async(_,i):Promise<Op>=>({op:"delete",key:await keyFor(v,cid,i)})));
    await commit(v,rows.filter(r=>r.cid!==cid),ops);
  });
}
export async function importKey(raw:Uint8Array){
  try{return await crypto.subtle.importKey("raw",raw.slice(),"AES-GCM",false,["encrypt","decrypt"]);}
  finally{raw.fill(0);}
}
export async function saveMusic(v:Vault,cid:string,signal:AbortSignal,transfer:MovieTransfer,cover?:string){
  const check=()=>{signal.throwIfAborted();v.check();};
  check();
  const rows=await index(v);
  if(rows.some(r=>r.cid===cid))return;
  check();
  await transfer.before(0);
  const plan=await fetchMovie(cid,v.profile,signal,transfer);
  check();
  const [track]=plan.tracks;
  requireValue(plan.root===cid&&plan.tracks.length===1&&track.height===0&&track.size<=songLimit,
    "Для скачивания нужен аудиотрек до 64 МиБ.");
  requireValue(rows.reduce((n,r)=>n+r.size,track.size+plan.car.length)<=libraryLimit,"В офлайн-коллекции недостаточно места.");
  const parts=[...plan.parts.values()];
  const raw=crypto.getRandomValues(new Uint8Array(32)),secret=base64url.encode(raw);
  const dataKey=await importKey(raw);
  const ops:Op[]=[];
  let size=0;
  for(let i=0;i<=parts.length;i++){
    check();
    const part=i===0?plan.car:await parts[i-1]();
    check();
    const key=await keyFor(v,cid,i);
    const iv=crypto.getRandomValues(new Uint8Array(12));
    const cipher=await crypto.subtle.encrypt({name:"AES-GCM",iv,additionalData:bytes(key)},dataKey,part.slice());
    const body=new Uint8Array(12+cipher.byteLength);
    body.set(iv);body.set(new Uint8Array(cipher),12);
    size+=body.byteLength;
    ops.push({key,op:"add",value:body.buffer});
    transfer.verified(i/parts.length);
  }
  // No incomplete file or key can survive cancellation or a failed transaction.
  await writer(v,async()=>{
    const latest=await index(v);
    check();
    if(latest.some(r=>r.cid===cid))return;
    await commit(v,[...latest,{kind:"music",cid,title:movieTitle(plan.title),size,secret,parts:parts.length,...album({cover})}],ops);
  });
}
export async function playOffline(v:Vault,cid:string,signal:AbortSignal){
  const item=(await index(v)).find(row=>row.cid===cid);
  requireValue(item);
  const dataKey=await importKey(base64url.decode(item.secret));
  const read=async(i:number)=>{
    signal.throwIfAborted();
    const key=await keyFor(v,cid,i);
    const [value]=await batch(v,[{op:"read",key}]);
    requireValue(value instanceof ArrayBuffer&&value.byteLength>28&&value.byteLength<10*1024**2);
    const buffer=await crypto.subtle.decrypt({name:"AES-GCM",iv:new Uint8Array(value,0,12),additionalData:bytes(key)},dataKey,value.slice(12));
    v.check();signal.throwIfAborted();
    return new Uint8Array(buffer);
  };
  const car=await read(0);
  const {tracks,title}=await filmIndex(car,cid);
  requireValue(tracks.length===1&&tracks[0].height===0&&tracks[0].size<=songLimit);
  const volumes=[...new Set(tracks[0].parts.map(c=>c.toString()))];
  requireValue(volumes.length===item.parts);
  let held:{volume:string;data:Uint8Array}|undefined;
  return watchPlan({root:cid,tracks,title,car},signal,async(select,{volume})=>{
    const i=volumes.indexOf(volume);
    requireValue(i>=0);v.check();
    if(held?.volume!==volume){
      const data=await read(i+1);
      await volumeBlocks(data,volume,select);
      held={volume,data};
    }
    return held.data;
  });
}
