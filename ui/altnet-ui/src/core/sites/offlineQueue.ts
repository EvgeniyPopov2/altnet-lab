import {CarWriter} from "@ipld/car";
import {CID} from "multiformats/cid";
import {sha256} from "multiformats/hashes/sha2";
import {workspaceRecords} from "../nativeWorkspaceRecords";
import {checkedBlocks, SITE_CHUNK_BYTES, SITE_MAX_CAR_BYTES} from "./ipfsSitePackage";
import {cacheVerifiedSite} from "./ipfsSiteCache";
import type {PrivacyProfile} from "../policy/types";
import type {MovieTransfer} from "./movieLibrary";

const bucket="altnet-ipfs-site-cache";
function prefix(stage:string){
  if(!/^[a-f0-9]{32}$/.test(stage))throw Error();
  return "partial:"+stage+":";
}

export async function clearPartial(stage:string){
  const key=prefix(stage);
  await workspaceRecords()!.batch(bucket,Array.from({length:1025},(_,i)=>({op:"delete",key:key+i})));
}

// Временные блоки живут отдельно от публичных реплик и от готового CAR.
// Одноразовый идентификатор выдаёт журнал разблокированного владельца.
export async function offlineCopy(root:string,stage:string,profile:PrivacyProfile,signal:AbortSignal,
  transfer:MovieTransfer,progress:(present:number,count:number,done:number,total:number,title:string)=>void){
  const key=prefix(stage),api=workspaceRecords()!;
  const read=async(i:number)=>{
    signal.throwIfAborted();
    const [value]=await api.batch(bucket,[{op:"read",key:key+i}]);
    return value instanceof ArrayBuffer ? new Uint8Array(value) : undefined;
  };
  const write=async(i:number,value:Uint8Array)=>{
    signal.throwIfAborted();
    await api.batch(bucket,[{op:"put",key:key+i,value:value.slice().buffer}]);
  };
  const fetch=async(select:"start"|string[],size:number)=>{
    await transfer.before(size);
    const [bytes]=await api.batch("site-transport",[{cid:root,profile,select,offlineTicket:transfer.ticket}]);
    signal.throwIfAborted();
    if(!(bytes instanceof ArrayBuffer))throw Error();
    const car=new Uint8Array(bytes);
    const result=await checkedBlocks(car,root);
    signal.throwIfAborted();
    transfer.received([...result.blocks.values()].reduce((s,b)=>s+b.length,0),0);
    if(select==="start")await write(0,car);
    return result;
  };
  const saved=await read(0);
  const local=saved?await checkedBlocks(saved,root).catch(()=>null):null;
  const {blocks,sizes,manifest,proof}=local??await fetch("start",SITE_CHUNK_BYTES);
  const entries=[...sizes.entries()];
  const total=entries.reduce((sum,[,n])=>sum+n,0);
  let done=0,skipped=0;
  const missing:string[]=[];
  const ordinal=new Map<string,number>();
  for(const [index,[id,size]] of entries.entries()){
    ordinal.set(id,index+1);
    if(blocks.has(id)){
      done+=size;
      if(local)skipped++;
      continue;
    }
    const block=await read(index+1);
    if(block?.length===size && CID.createV1(0x55,await sha256.digest(block)).toString()===id){
      blocks.set(id,block);
      done+=size;
      skipped++;
    }else missing.push(id);
  }
  const report=()=>{
    transfer.verified(done);
    progress(blocks.size,entries.length,done,total,manifest.title);
  };
  report();
  while(missing.length){
    const select=missing.splice(0,transfer.limited()?1:8).filter(id=>!blocks.has(id));
    if(!select.length)continue;
    const result=await fetch(select,select.reduce((sum,id)=>sum+sizes.get(id)!,0));
    if(select.some(id=>!result.blocks.has(id)))throw Error();
    for(const [id,b] of result.blocks){
      if(blocks.has(id))continue;
      await write(ordinal.get(id)!,b);
      blocks.set(id,b);
      done+=b.length;
    }
    report();
  }
  signal.throwIfAborted();
  const cid=CID.parse(root);
  const {writer,out}=CarWriter.create([cid]);
  const joined=(async()=>{
    const pieces:Uint8Array[]=[];
    let size=0;
    for await(const part of out){pieces.push(part);size+=part.length;}
    if(size>SITE_MAX_CAR_BYTES)throw Error();
    const data=new Uint8Array(size);
    let at=0;
    for(const part of pieces){data.set(part,at);at+=part.length;}
    return data;
  })();
  await writer.put({cid,bytes:new Uint8Array(proof)});
  for(const [id,bytes] of blocks)await writer.put({cid:CID.parse(id),bytes});
  await writer.close();
  await cacheVerifiedSite(await joined,root,profile,signal);
  signal.throwIfAborted();
  await api.batch("media-storage",[{op:"site-done",key:root,value:{ticket:transfer.ticket,stage}}]);
  await clearPartial(stage).catch(()=>{});
  return skipped;
}
