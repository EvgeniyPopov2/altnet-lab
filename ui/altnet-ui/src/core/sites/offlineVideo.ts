import {base64url} from "multiformats/bases/base64";
import {bytes,requireValue} from "../identity/accountCrypto";
import {filmIndex,parseSiteRoot} from "./ipfsSitePackage";
import {MAX_FILM,VOLUME,volumeBlocks} from "./film";
import {fetchMovie,watchPlan,type MovieTransfer} from "./movieLibrary";
import {batch,importKey,indexKey,keyFor,writer,type Op,type Vault} from "./offlineMusic";
import {movieTitle} from "./movieShelf";

// Отдельный шифрованный индекс для видео. Та же защита доступа к устройству,
// что у музыки. Записываем один том и соответствующий ему прогресс атомарно.
export const videoLimit=2*1024**3;
const overhead=3*1024**2;
const quota="Мало места для видео. Удалите ненужные офлайн-копии или освободите место на устройстве.";
export type VideoCopy={cid:string;title:string;kind:"film"|"short";size:number;reserve:number;parts:number;done:number;height:number;duration:number};
type Entry=VideoCopy&{secret:string};
async function index(v:Vault):Promise<Entry[]>{
  requireValue(v.section==="video");
  const [raw]=await batch(v,[{op:"read",key:indexKey(v)}]);
  if(raw==null)return [];
  requireValue(typeof raw==="string");
  const rows:Entry[]=JSON.parse(await v.cipher("read",raw));
  requireValue(Array.isArray(rows)&&rows.length<=256&&new Set(rows.map(r=>r.cid)).size===rows.length);
  for(const r of rows){
    requireValue(parseSiteRoot(r.cid).toString()===r.cid&&movieTitle(r.title)===r.title&&
      (r.kind==="film"||r.kind==="short")&&Number.isFinite(r.duration)&&r.duration>=2&&r.duration<=86400&&
      Number.isInteger(r.height)&&r.height>=1&&r.height<=8640&&Number.isSafeInteger(r.size)&&r.size>0&&
      Number.isSafeInteger(r.reserve)&&r.size<=r.reserve&&r.reserve<=MAX_FILM+overhead&&
      Number.isInteger(r.parts)&&r.parts>=1&&r.parts<=130&&Number.isInteger(r.done)&&r.done>=0&&r.done<=r.parts&&
      typeof r.secret==="string"&&base64url.decode(r.secret).length===32);
  }
  return rows;
}
async function commit(v:Vault,rows:Entry[],data:Op[],signal?:AbortSignal){
  requireValue(rows.length<=256&&rows.reduce((n,r)=>n+r.reserve,0)<=videoLimit,quota);
  const value=await v.cipher("write",JSON.stringify(rows));
  signal?.throwIfAborted();
  await batch(v,[...data,{op:"put",key:indexKey(v),value}]);
}
export async function savedVideos(v:Vault):Promise<VideoCopy[]>{
  return (await index(v)).map(({cid,title,kind,size,reserve,done,parts,height,duration})=>
    ({cid,title,kind,size,reserve,done,parts,height,duration}));
}
export async function removeVideo(v:Vault,cid:string){
  return writer(v,async()=>{
    const rows=await index(v),item=rows.find(r=>r.cid===cid);
    if(!item)return;
    // Не более 12 операций в транзакции нативного хранилища. При сбое
    // недописанная запись видна в списке и её можно удалить повторно.
    while(item.done>0){
      const ops:Op[]=[];
      while(item.done>0&&ops.length<11)ops.push({op:"delete",key:await keyFor(v,cid,item.done--)});
      await commit(v,rows,ops);
    }
    await commit(v,rows.filter(r=>r!==item),[{op:"delete",key:await keyFor(v,cid,0)}]);
  });
}
async function decrypt(v:Vault,cid:string,i:number,key:CryptoKey,signal:AbortSignal){
  signal.throwIfAborted();
  const id=await keyFor(v,cid,i);
  const [raw]=await batch(v,[{op:"read",key:id}]);
  requireValue(raw instanceof ArrayBuffer&&raw.byteLength>28&&raw.byteLength<VOLUME+1024**2);
  const result=await crypto.subtle.decrypt({name:"AES-GCM",iv:new Uint8Array(raw,0,12),additionalData:bytes(id)},key,raw.slice(12));
  v.check();signal.throwIfAborted();
  return new Uint8Array(result);
}
export async function saveVideo(v:Vault,cid:string,signal:AbortSignal,transfer:MovieTransfer,freeMiB:()=>number|null){
  const check=()=>{v.check();signal.throwIfAborted();};
  const item=(await index(v)).find(row=>row.cid===cid);
  if(item&&item.done===item.parts)return;
  await transfer.before(0);
  const plan=await fetchMovie(cid,v.profile,signal,{...transfer,video:true},false);
  check();
  const track=plan.tracks.at(-1)!;
  requireValue(plan.root===cid&&track.height>0,"Вместо видео получена аудиозапись.");
  const parts=[...plan.parts.values()];
  const reserve=plan.tracks.reduce((n,r)=>n+r.size,0)+overhead;
  // network_store reports remaining headroom in whole MiB, after its own reserve.
  const room=freeMiB();
  requireValue(room===null||room>=64+Math.ceil((reserve-(item?.size??0))/1024**2),quota);
  const secret=item?.secret??base64url.encode(crypto.getRandomValues(new Uint8Array(32)));
  const dataKey=await importKey(base64url.decode(secret));
  if(item){
    requireValue(item.parts===parts.length);
    await filmIndex(await decrypt(v,cid,0,dataKey,signal),cid);
  }
  for(let i=item?item.done+1:0;i<=parts.length;i++){
    check();
    const part=i===0?plan.car:await parts[i-1]();
    check();
    const key=await keyFor(v,cid,i);
    const iv=crypto.getRandomValues(new Uint8Array(12));
    const cipher=await crypto.subtle.encrypt({name:"AES-GCM",iv,additionalData:bytes(key)},dataKey,part.slice());
    const body=new Uint8Array(12+cipher.byteLength);
    body.set(iv);body.set(new Uint8Array(cipher),12);
    await writer(v,async()=>{
      const rows=await index(v),current=rows.find(row=>row.cid===cid);
      check();
      // Удаление или другая загрузка между чтениями не могут воскресить старую запись.
      requireValue(!i?!current:current?.secret===secret&&current.done===i-1);
      const size=(current?.size??0)+body.length;
      requireValue(size<=reserve);
      const next:Entry={cid,title:movieTitle(plan.title),kind:track.duration<=90?"short":"film",
        duration:track.duration,height:track.height,secret,parts:parts.length,done:i,size,reserve:i===parts.length?size:reserve};
      await commit(v,[next,...rows.filter(row=>row.cid!==cid)],[{key,op:"add",value:body.buffer}],signal);
    });
    transfer.verified(i/parts.length);
  }
}
export async function playOfflineVideo(v:Vault,cid:string,signal:AbortSignal){
  const item=(await index(v)).find(r=>r.cid===cid);
  requireValue(item&&item.done===item.parts);
  const key=await importKey(base64url.decode(item.secret));
  const read=(i:number)=>decrypt(v,cid,i,key,signal);
  const car=await read(0);
  const {tracks,title}=await filmIndex(car,cid);
  const volumes=[...new Set(tracks.flatMap(t=>t.parts.map(c=>c.toString())))];
  requireValue(tracks[0].height>0&&volumes.length===item.parts);
  let held:{volume:string;data:Uint8Array}|undefined;
  return watchPlan({root:cid,tracks,title,car},signal,async(select,{volume})=>{
    const i=volumes.indexOf(volume);
    requireValue(i>=0);v.check();signal.throwIfAborted();
    if(held?.volume!==volume){
      const data=await read(i+1);
      await volumeBlocks(data,volume,select);
      held={volume,data};
    }
    return held.data;
  });
}
