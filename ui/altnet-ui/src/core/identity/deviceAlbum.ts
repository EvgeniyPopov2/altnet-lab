import {base64url} from "jose";
import {communityData,type AccountSession} from "./account";
import {binaryString,digest,fields,requireValue} from "./accountCrypto";
import type {Profile} from "./accountRoster";
import type {Space,SpaceStore} from "./deviceSpace";
import {archiveIndex,chunk,type Stored,type Part} from "./storyArchive";
import {checkSeries,type Draft} from "./storySeries";
import {prepareMessage,storyPicture} from "../security/cdr";

// Only the origin writes an entry. Pins and deletions follow its catalogue revision.
// Part zero describes the reel, the remaining parts contain only file bytes.
const block=32768,cap=32*1048576;
const invalid="Не удалось проверить архив историй.";
import {checkCover,type Cover} from "./storySeries";
type Item={cover?:Cover;id:string;time:number;status:string;count:number;bytes:number;pinned:boolean;parts:number};
type Request={id:string;part:number};
type Album={n:number;skipped?:number;items:Item[];have:Record<string,number>};
export type AlbumState={albumSync?:boolean;albums?:Record<string,Album>};
export type AlbumPeer={seen:number;need?:Request};
export type AlbumPage=AlbumPeer&{n?:number;items?:Item[];piece?:Request&{body:string}};
const pending=new WeakMap<Space,Request&{by:string;body:string}>();
const files=(d:Stored)=>[...d.slides.map(x=>x.asset),d.track].filter((x):x is Part=>!!x);
const pieces=(size:number)=>Math.ceil(size/block);
const length=(d:Stored)=>1+files(d).reduce((n,f)=>n+pieces(f.bytes),0);
const on=(s:Space)=>s.enabled&&s.media&&s.albumSync&&!s.paused;
const int=(n:number,max=2**48)=>Number.isSafeInteger(n)&&n>=0&&n<=max;
function next(c?:Album){
  if(!c)return;
  const item=c.items.find(i=>c.have[i.id]<i.parts);
  if(item)return {id:item.id,part:c.have[item.id]};
}
function validate(items:Item[]){
  requireValue(Array.isArray(items)&&items.length<=40);
  const seen=new Set<string>();
  let total=0;
  for(const a of items){
    if("cover" in a)checkCover(a.cover!);
    fields(a,[...("cover" in a?["cover"]:[]),"id","time","status","count","bytes","pinned","parts"]);
    binaryString(a.id,32);
    requireValue(!seen.has(a.id)&&int(a.time)&&int(a.count,8)&&a.count>0&&typeof a.pinned==="boolean"&&
      typeof a.status==="string"&&a.status.length<=64&&!/[\p{Cc}\u202a-\u202e\u2066-\u2069]/u.test(a.status)&&
      int(a.bytes,cap)&&int(a.parts,pieces(a.bytes)+1+a.count)&&a.parts>=pieces(a.bytes)+1);
    seen.add(a.id);total+=a.bytes;
  }
  requireValue(total<=cap,invalid);
}
function header(body:string,item:Item,profile:Profile){
  requireValue(body.length<=24576);
  const d:Stored=JSON.parse(body);
  fields(d,["slides","melody","volume",...("track" in d?["track"]:[])]);
  requireValue(Array.isArray(d.slides)&&d.slides.length===item.count);
  let size=0,start=0;
  function verify(p:Part,music=false){
    fields(p,["start","type","bytes"]);
    requireValue(p.start===start&&int(p.bytes,10*1048576)&&p.bytes>0&&
      (music?p.type==="audio/ogg":p.type==="image/png"||profile==="fast"&&p.type==="video/webm"));
    start+=Math.ceil(p.bytes/chunk);size+=p.bytes;
    return start.toString(16).padStart(64,"0");
  }
  const slides=d.slides.map(row=>{
    if(!("asset" in row))return row as Omit<typeof row,"asset">;
    const {asset,...rest}=row;
    return {...rest,asset:{id:verify(asset!),kind:asset!.type==="image/png"?"png" as const:"circle" as const}};
  });
  checkSeries({slides,volume:d.volume,melody:d.melody,...("track" in d?{track:{id:verify(d.track!,true),kind:"voice" as const}}:{})});
  requireValue(size===item.bytes&&length(d)===item.parts);
  return d;
}
export function acceptAlbum(s:Space,by:string,page:AlbumPage,profile:Profile):AlbumPeer{
  fields(page,["seen",...["need","n","items","piece"].filter(k=>k in page)]);
  requireValue(int(page.seen));
  if("need" in page){
    fields(page.need,["id","part"]);binaryString(page.need!.id,32);
    requireValue(page.seen>0&&int(page.need!.part,1033));
  }
  const peer={seen:page.seen,need:page.need};
  const old=s.albums?.[by],n=page.n!;
  if(!("n" in page)){
    requireValue(!("items" in page)&&!("piece" in page));
    return peer;
  }
  requireValue(int(n)&&n>0&&("items" in page)!==("piece" in page));
  if("items" in page){
    const items=page.items!;
    validate(items);
    if(old&&(old.n>n||old.n===n&&!old.skipped))return peer;
    const used=Object.entries(s.albums??{}).filter(([id])=>id!==by).flatMap(([,a])=>a.items).reduce((v,a)=>v+a.bytes,0);
    // Capacity pressure must not prevent ordinary messages or deletions from syncing.
    let available=2*cap-used;
    const have:Record<string,number>={};
    const kept=items.filter(a=>{
      if(a.bytes>available)return false;
      available-=a.bytes;
      const prev=old?.items.find(i=>i.id===a.id);
      if(prev)requireValue(prev.bytes===a.bytes&&prev.count===a.count&&prev.time===a.time&&prev.parts===a.parts);
      have[a.id]=prev?old!.have[a.id]:0;
      return true;
    });
    (s.albums??={})[by]={n,items:kept,have,skipped:items.length-kept.length};
  }else{
    fields(page.piece,["id","part","body"]);
    const {id,part,body}=page.piece!,req=next(old);
    if(!old||n!==old.n||!req||id!==req.id||part!==req.part)return peer;
    const item=old.items.find(x=>x.id===id)!;
    requireValue(!pending.has(s)&&typeof body==="string");
    if(!part)header(body,item,profile);
    else requireValue(body.length>0&&body.length<=Math.ceil(block*4/3)&&/^[A-Za-z0-9_-]+$/.test(body));
    pending.set(s,{id,part,body,by});old.have[id]++;
  }
  return peer;
}
export function albumView(s:Space,active?:(by:string)=>boolean){
  const remoteStories=on(s)?Object.entries(s.albums??{}).flatMap(([by,c])=>
    (!active||active(by))&&s.peers[by]?.album?c.items.map(a=>({...a,by,ready:c.have[a.id]===a.parts,received:c.have[a.id]})):[]):[];
  const skippedStories=on(s)?Object.entries(s.albums??{}).reduce((n,[id,c])=>n+((!active||active(id))?c.skipped??0:0),0):0;
  return {albumSync:!!s.albumSync,remoteStories,skippedStories};
}
export function albumStorage(session:AccountSession,profile:Profile,store:SpaceStore|undefined,guard:()=>void,key:string,s:Space){
  const active=(by:string)=>session.personas[profile].devices.some(d=>d.id===by&&!d.revoked&&by!==session.deviceIds[profile]);
  const before=structuredClone(s.albums??{});
  let checkIndex=guard;
  const slot=async(by:string,id:string,n:number)=>"altnet.device-part.v1."+await digest(["album",key,by,id,n].join("|"));
  return {
    check(){checkIndex();},
    async version(){
      if(!store||!on(s))return;
      const {index,check}=await archiveIndex(session,profile,store,guard);
      check();
      return index.revision??1;
    },
    prune(){
      for(const by of Object.keys(s.albums??{})){
        if(!(s.enabled&&s.media&&s.albumSync&&active(by)&&s.peers[by]?.album))delete s.albums![by];
      }
      for(const [by,p] of Object.entries(s.peers))if(!s.albumSync||!active(by))delete p.album;
    },
    async outgoing(by:string,budget:number):Promise<AlbumPage|undefined>{
      if(!store||!on(s)||!active(by))return;
      const incoming=s.albums?.[by],p=s.peers[by]?.album;
      const used=Object.values(s.albums??{}).flatMap(a=>a.items).reduce((v,a)=>v+a.bytes,0);
      const retry=incoming?.skipped&&used<=cap;
      const reply:AlbumPage={seen:retry?0:incoming?.n??0,need:retry?undefined:next(incoming)};
      if(!p||budget<300)return reply;
      const {index,open,check,key:source}=await archiveIndex(session,profile,store,guard);
      checkIndex=check;
      const n=index.revision??1;
      function fit(v:AlbumPage){return new TextEncoder().encode(JSON.stringify(v)).length<=budget?v:reply;}
      if(p.seen!==n){
        const items=index.items.map(({time,id,status,bytes,draft,pinned,cover})=>({...(cover?{cover}:{}),id,time,status,bytes,pinned:!!pinned,count:draft.slides.length,parts:length(draft)}));
        validate(items);
        return fit({...reply,n,items});
      }
      if(!p.need)return reply;
      const {id,part}=p.need;
      const draft=index.items.find(x=>x.id===id)?.draft;
      if(!draft||part>=length(draft))return reply;
      let body=JSON.stringify(draft);
      if(part){
        let at=part-1;
        for(const file of files(draft)){
          if(at>=pieces(file.bytes)){at-=pieces(file.bytes);continue;}
          const offset=at*block,pos=offset%chunk;
          const name=source+"."+id+"."+(file.start+Math.floor(offset/chunk));
          const raw=store.getItem(name);requireValue(raw);
          const clear=await open(raw);check();requireValue(clear.startsWith(name+"|"));
          const bytes=base64url.decode(clear.slice(name.length+1));
          try{body=base64url.encode(bytes.subarray(pos,pos+block));}finally{bytes.fill(0);}
          break;
        }
      }
      return fit({...reply,n,piece:{id,part,body}});
    },
    async flush(){
      const job=pending.get(s);
      if(!job||!s.albums?.[job.by])return;
      const k=await slot(job.by,job.id,job.part);
      const value=await communityData(session,profile,"write",k+"|"+job.body,"device-part");
      guard();requireValue(store);store.setItem(k,value);pending.delete(s);
    },
    async clean(){
      for(const [by,c] of Object.entries(before))for(const [id,count] of Object.entries(c.have)){
        for(let n=s.albums?.[by]?.have[id]??0;n<count;n++){
          const k=await slot(by,id,n);guard();store?.removeItem?.(k);
        }
      }
    },
    async open(by:string,id:string){
      const item=albumView(s,active).remoteStories.find(x=>x.by===by&&x.id===id&&x.ready);
      requireValue(item,invalid);
      let part=0;
      async function read(){
        const k=await slot(by,id,part++);guard();
        const raw=store?.getItem(k);requireValue(raw,invalid);
        const clear=await communityData(session,profile,"read",raw,"device-part");
        guard();requireValue(clear.startsWith(k+"|"));
        return clear.slice(k.length+1);
      }
      const d=header(await read(),item,profile);
      async function clean(p:Part){
        const bytes=new Uint8Array(p.bytes);
        try{
          for(let offset=0;offset<p.bytes;offset+=block){
            const data=await read();binaryString(data,Math.min(block,p.bytes-offset));
            bytes.set(base64url.decode(data),offset);
          }
          const f=new File([bytes],"story",{type:p.type,lastModified:0});
          return p.type==="image/png"?storyPicture(f):prepareMessage(f,p.type==="audio/ogg"?"voice":"circle");
        }finally{bytes.fill(0);}
      }
      const result:Draft={melody:d.melody,volume:d.volume,slides:[]};
      for(const {asset,...row} of d.slides)result.slides.push({...row,...(asset?{asset:await clean(asset)}:{})});
      if(d.track)result.track=await clean(d.track);
      guard();return result;
    }
  };
}
