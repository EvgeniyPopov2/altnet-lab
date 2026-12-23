import {base64url} from "jose";
import {communityData,type AccountSession} from "./account";
import {digest,random,requireValue} from "./accountCrypto";
import type {Profile} from "./accountRoster";
import type {SpaceStore} from "./deviceSpace";
import {checkedStory} from "../security/cdr";
import {checkDesign,type Draft,type Reel} from "./storySeries";

export type Part={start:number;type:string;bytes:number};
export type Stored=Reel<Part,Part>;
import {checkCover,type Cover} from "./storySeries";
type RecordInfo={cover?:Cover;pinned?:boolean;id:string;time:number;status:string;bytes:number;draft:Stored};
export type ArchiveChange={op:"add";cover?:Cover;draft:Draft;status:string}|{op:"read"|"remove";id:string}|{op:"pin";id:string;pinned:boolean;cover?:Cover};
export type ArchiveView={items:{cover?:Cover;pinned?:boolean;id:string;time:number;status:string;count:number;bytes:number}[];opened?:Draft};
export const chunk=512*1024,capacity=32*1024*1024;
export async function archiveIndex(session:AccountSession,profile:Profile,store:SpaceStore,guard:()=>void,music=false){
  const key=(music?"altnet.songs.v1.":"altnet.stories.v1.")+await digest(profile+"|"+session.personas[profile].id+"|"+session.deviceIds[profile]);
  guard();
  const raw=store.getItem(key);
  const open=(s:string)=>communityData(session,profile,"read",s,"story-archive");
  const index:{key:string;items:RecordInfo[];revision?:number}=raw===null?{key,items:[]}:JSON.parse(await open(raw));
  requireValue(index.key===key&&index.items.length<=40);
  function check(){guard();requireValue(store.getItem(key)===raw);}
  check();
  return {index,open,check,key};
}
// Отдельная область ключей. Нет получателей, идентификаторов сети и ссылок на временные вложения.
export async function storyArchive(session:AccountSession,profile:Profile,store:SpaceStore,guard:()=>void,change?:ArchiveChange,music=false):Promise<ArchiveView>{
  const {index,open,check,key}=await archiveIndex(session,profile,store,guard,music);
  const seal=(s:string)=>communityData(session,profile,"write",s,"story-archive");
  if(change&&change.op!=="read")index.revision=(index.revision??1)+1;
  let opened:Draft|undefined;
  if(change?.op==="add"){
    const {status,draft}=change,id=random(),slots:string[]=[];
    if(change.cover){requireValue(!music);checkCover(change.cover);}
    if(music)requireValue(draft.track?.type==="audio/ogg"&&draft.slides.length===1&&!draft.slides[0].asset&&!!status.trim());
    const prior=index.items.reduce((v,r)=>v+r.bytes,0);
    requireValue(index.items.length<40&&draft.slides.length>=1&&draft.slides.length<=8&&status.length<=64);
    let bytes=0;
    async function put(file:File):Promise<Part>{
      requireValue(checkedStory(file)&&file.size>0&&file.size<=10*1024*1024);
      bytes+=file.size;
      requireValue(bytes+prior<=capacity,"Архив заполнен.");
      const start=slots.length;
      for(let pos=0;pos<file.size;pos+=chunk){
        const name=key+"."+id+"."+slots.length;
        const data=new Uint8Array(await file.slice(pos,pos+chunk).arrayBuffer());
        try{
          const body=await seal(name+"|"+base64url.encode(data));
          check();requireValue(store.getItem(name)===null);
          store.setItem(name,body);slots.push(name);
        }finally{data.fill(0);}
      }
      return {start,type:file.type,bytes:file.size};
    }
    try{
      const copy:Stored={melody:draft.melody,volume:draft.volume,slides:[]};
      for(const {asset,...row} of draft.slides){
        checkDesign(row);
        copy.slides.push({...row,...(asset?{asset:await put(asset)}:{})});
      }
      if(draft.track)copy.track=await put(draft.track);
      index.items.unshift({...(change.cover?{cover:change.cover}:{}),time:Date.now(),id,bytes,status,draft:copy});
      const next=await seal(JSON.stringify(index));
      check();store.setItem(key,next);
    }catch(error){for(const name of slots)store.removeItem?.(name);throw error;}
  }else if(change){
    const row=index.items.find(x=>x.id===change.id);
    requireValue(row);
    const {draft,id}=row;
    const slot=(p:Part,n:number)=>key+"."+id+"."+(p.start+n);
    if(change.op==="pin"){
      if(change.cover){requireValue(!music&&change.pinned);checkCover(change.cover);row.cover=change.cover;}
      row.pinned=change.pinned;
      const next=await seal(JSON.stringify(index));
      check();store.setItem(key,next);
    }else if(change.op==="remove"){
      requireValue(store.removeItem);
      index.items=index.items.filter(x=>x!==row);
      const next=await seal(JSON.stringify(index));
      check();store.setItem(key,next);
      for(const p of [draft.track,...draft.slides.map(x=>x.asset)])if(p)
        for(let i=0;i<Math.ceil(p.bytes/chunk);i++)store.removeItem(slot(p,i));
    }else{
      async function file(p:Part){
        const blocks:Uint8Array<ArrayBuffer>[]=[];
        try{
          for(let n=0;n<Math.ceil(p.bytes/chunk);n++){
            const name=slot(p,n),body=store.getItem(name);
            requireValue(body);
            const value=await open(body);
            check();requireValue(value.startsWith(name+"|"));
            blocks.push(Uint8Array.from(base64url.decode(value.slice(name.length+1))));
          }
          const f=new File(blocks,"story",{type:p.type,lastModified:0});
          requireValue(f.size===p.bytes&&["image/png","audio/ogg",...(profile==="fast"?["video/webm"]:[])].includes(f.type));
          return f;
        }finally{blocks.forEach(b=>b.fill(0));}
      }
      opened={melody:draft.melody,volume:draft.volume,slides:[]};
      for(const {asset,...s} of draft.slides)opened.slides.push({...s,...(asset?{asset:await file(asset)}:{})});
      if(draft.track)opened.track=await file(draft.track);
    }
  }
  guard();
  return {opened,items:index.items.map(({time,id,status,draft,bytes,pinned,cover})=>({time,id,bytes,cover,pinned,status:status||draft.slides[0].text.slice(0,60)||"Моя серия",count:draft.slides.length})).sort((a,b)=>Number(!!b.pinned)-Number(!!a.pinned))};
}
