import {createRoot} from "react-dom/client";
import {QueueContext} from "../../src/components/downloadContext";
import MovieLibrary from "../../src/components/MovieLibrary";
import {DownloadQueue} from "../../src/core/sites/downloadQueue";
import {filmIndex} from "../../src/core/sites/ipfsSitePackage";
import "../../src/index.css";

export function mount(studio=false){
  type Job={root:string;title:string;present:number;count:number;done:number;total:number;paused:boolean};
  type Request={op:string;key:string;value:unknown;cid:string;profile:string;volume?:string};
  const lab=window as Window & {
    noSpaceReport?:boolean;waitForIndex?:boolean;noRoom?:boolean;failStore?:boolean;
    cached?:string;dequeued?:string;opened?:string;parts:string[];
    records:object;store:Map<string,ArrayBuffer>;queue:DownloadQueue;
    release?:()=>void;resume:()=>Promise<void>;
  };
  const store=new Map<string,ArrayBuffer>();
  const queue=new DownloadQueue("anon");
  const snapshot={profile:"anon",ticket:17,paused:true,limit:0,items:[] as Job[]};
  lab.records={linuxSites:true,async batch(bucket:string,[{op,key,value,cid,profile,volume}]:Request[]){
    if(bucket==="tor-replica-settings"&&op==="status"){
      if(lab.noSpaceReport)throw Error("Unavailable");
      return [{additional:1024**3}];
    }
    if(bucket==="site-transport"){
      if(op==="cancel"){
        lab.release?.();
        lab.release=undefined;
        return [true];
      }
      if(profile!=="anon"||!store.has(cid))throw Error("Unknown CID");
      if(lab.waitForIndex)await new Promise<void>(resolve=>{lab.release=resolve;});
      return [store.get(volume??cid)!.slice(0)];
    }
    if(bucket==="altnet-ipfs-site-cache"&&op==="put"&&value instanceof ArrayBuffer){
      await filmIndex(new Uint8Array(value),key.split(":").at(-1));
      lab.cached=key;
      return [true];
    }
    if(bucket!=="media-storage")throw Error("Unexpected bucket");
    if(op==="queue")return [snapshot];
    if(op==="pending")return [[]];
    if(op==="cancel")return [true];
    if(op==="dequeue"&&snapshot.items[0]&&value&&typeof value==="object"&&"ticket" in value&&value.ticket===snapshot.ticket){
      lab.dequeued=key;
      return [{missing:[],index:store.get(key)!.slice(0)}];
    }
    if(op==="plan"||op==="enqueue"){
      if(!value||typeof value!=="object"||!("index" in value)||!(value.index instanceof ArrayBuffer))throw Error("Missing index");
      const info=await filmIndex(new Uint8Array(value.index),key);
      const parts=[...new Set(info.tracks.flatMap(t=>t.parts.map(c=>c.toString())))];
      if(op==="enqueue"){
        if(!("ticket" in value)||value.ticket!==snapshot.ticket||snapshot.items.length||lab.noRoom)throw Error("Queue rejected");
        snapshot.items.push({root:key,title:"Эфир",present:0,count:parts.length,done:0,total:info.tracks[0].size,paused:true});
        return [snapshot];
      }
      lab.parts=parts;
      return [{missing:parts.filter(p=>!store.has(p))}];
    }
    if(op==="store"&&value instanceof ArrayBuffer){
      if(lab.failStore)return [false];
      if(key===lab.dequeued)snapshot.items=[];
      store.set(key,value.slice(0));return [true];
    }
    throw Error("Unexpected action "+op);
  }};
  lab.store=store;lab.queue=queue;
  lab.resume=async()=>{
    snapshot.paused=false;
    snapshot.items.forEach(item=>{item.paused=false;});
    await queue.reload();
  };
  if(studio)return;
  queue.start();
  const host=document.createElement("main");
  document.body.appendChild(host);
  createRoot(host).render(<QueueContext.Provider value={queue}>
    <MovieLibrary profile="anon" available={1024**3} refresh={()=>{}} onPublished={plan=>{lab.opened=plan.root;}}/>
  </QueueContext.Provider>);
}
