import {checkTracks,filmVolume,MAX_FILM,VOLUME,volumeBlocks,type FilmTrack} from "./film";
import {createSitePackage,filmIndex,parseSiteRoot} from "./ipfsSitePackage";
import {workspaceRecords} from "../nativeWorkspaceRecords";
import {isRecord} from "../records";
import type {PrivacyProfile} from "../policy/types";

export type MoviePlan={
  root:string; title:string; tracks:FilmTrack[]; car:Uint8Array; remote?:boolean;
  parts:Map<string,()=>Promise<Uint8Array>>;
};
type Progress=(done:number,total:number)=>void;

export async function makeMovie(title:string, files:File[], progress:Progress, signal:AbortSignal):Promise<MoviePlan>{
  title=title.trim();
  const total=files.reduce((n,f)=>n+f.size,0);
  if (!title || title.length>120 || !files.length || files.length>3 || !total || total>MAX_FILM)
    throw Error("Укажите название и до трёх файлов общим размером до 1 ГиБ.");
  const parts:MoviePlan["parts"]=new Map();
  const tracks:FilmTrack[]=[];
  let done=0,mime="";
  const {videoReader}=await import("./videoReader");
  for (const f of [...files].sort((a,b)=>a.size-b.size)){
    signal.throwIfAborted();
    if(!f.size || !/\.(webm|mp4)$/i.test(f.name))throw Error("Выберите WebM или MP4.");
    const container=/\.webm$/i.test(f.name)?"webm":"mp4";
    const reader=await videoReader({size:f.size,container,read:async(a,b)=>{
      signal.throwIfAborted();
      return new Uint8Array(await f.slice(a,b).arrayBuffer());
    }}).catch(()=>null);
    if(!reader) throw Error("Не удалось прочитать видео. Проверьте дорожки и длительность.");
    const track:FilmTrack={size:f.size,height:reader.height,duration:reader.duration,container,chunks:[],parts:[]};
    try{
      if(mime && mime!==reader.mime)throw Error("Для переключения нужны одинаковые контейнер и кодеки видео и звука.");
      if(typeof MediaSource!=="undefined" && !MediaSource.isTypeSupported(reader.mime))throw Error("Этот формат не поддерживается плеером.");
      mime=reader.mime;
      await reader.part(0);
    }finally{reader.dispose();}
    for(let i=0;i<Math.ceil(f.size/VOLUME);i++){
      signal.throwIfAborted();
      const {chunks,cid}=await filmVolume(f,i);
      track.chunks.push(...chunks);
      track.parts.push(cid);
      parts.set(cid.toString(),async()=>{
        const piece=await filmVolume(f,i);
        if(!piece.cid.equals(cid))throw Error("Выбранный файл изменился.");
        return piece.car();
      });
      done+=Math.min(f.size-i*VOLUME,VOLUME);
      progress(done,total);
    }
    tracks.push(track);
  }
  try{checkTracks(tracks);}catch{throw Error("Версии должны совпадать по длительности и отличаться разрешением и размером.");}
  const safe=title.replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;");
  const html='<!doctype html><meta charset="utf-8"><title>'+safe+
    '</title><style>body{color-scheme:light dark;margin:0;background:#14191f;color:#f2f7fb;font:16px system-ui}main{max-width:1120px;margin:auto;padding:clamp(12px,4vw,48px)}h1{font-size:clamp(20px,4vw,32px);overflow-wrap:anywhere}video{display:block;width:100%;max-height:75vh;background:#080b0f;border-radius:12px}small{color:#abe2f7;letter-spacing:.14em}button{padding:10px 18px;margin:12px 0;background:#bceb7f;border:0;border-radius:9px;color:#18201f;font:inherit}@media(prefers-color-scheme:light){body{background:#f4f6f7;color:#18222c}small{color:#135f73}}</style>'+
    '<main><small>ALTNET / ВИДЕО</small><h1>'+safe+'</h1><video controls playsinline preload="none" src="alt-film:0:"></video></main>';
  const index=await createSitePackage(title,[{path:"index.html",title,html}],new Map([["index.html",tracks]]));
  return {...index,title,tracks,parts};
}

export async function fetchMovie(address:string,profile:PrivacyProfile,signal?:AbortSignal):Promise<MoviePlan>{
  const root=parseSiteRoot(address.trim().replace(/^ipfs:\/\//,"").replace(/\/$/,"")).toString();
  const api=workspaceRecords();
  if(!api)throw Error("Откройте приложение AltNet.");
  signal?.throwIfAborted();
  const movieLink=profile==="anon" && signal ? Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("") : undefined;
  const cancel=()=>{
    if(movieLink)void api.batch("site-transport",[{op:"cancel",key:movieLink}]).catch(()=>{});
  };
  signal?.addEventListener("abort",cancel,{once:true});
  let raw:unknown;
  try {
    [raw]=await api.batch("site-transport",[{cid:root,profile,movieLink}]);
    signal?.throwIfAborted();
  } catch {
    signal?.throwIfAborted();
    throw Error("Не удалось получить оглавление. Проверьте ссылку и доступность хранителей в выбранном профиле.");
  } finally {
    signal?.removeEventListener("abort",cancel);
  }
  if(!(raw instanceof ArrayBuffer))throw Error("Индекс недоступен.");
  return fromIndex(root,profile,raw);
}

async function fromIndex(root:string,profile:PrivacyProfile,raw:ArrayBuffer):Promise<MoviePlan>{
  const api=workspaceRecords();
  if(!api)throw Error("Медиатека недоступна.");
  const car=new Uint8Array(raw);
  const {tracks,title,proof}=await filmIndex(car,root);
  const parts:MoviePlan["parts"]=new Map();
  for(const t of tracks)for(const link of t.parts){
    const volume=link.toString();
    parts.set(volume,async()=>{
      const [data]=await api.batch("site-transport",[{cid:root,profile,volume,proof}]);
      if(!(data instanceof ArrayBuffer))throw Error("Часть недоступна.");
      const bytes=new Uint8Array(data);
      await volumeBlocks(bytes,volume);
      return bytes;
    });
  }
  return {root,car,title,tracks,parts,remote:true};
}

export type PendingMovie={root:string;remote:boolean;present:number;total:number;damaged?:boolean};
export async function pendingMovies():Promise<PendingMovie[]>{
  const [list]=await workspaceRecords()?.batch("media-storage",[{op:"pending",key:""}])??[];
  if(!Array.isArray(list))throw Error("Не удалось открыть список загрузок.");
  return list.map(row=>{
    if(!isRecord(row)||typeof row.root!=="string")throw Error("Повреждён список.");
    const root=parseSiteRoot(row.root).toString();
    if(row.damaged===true)return {root,damaged:true,remote:false,total:0,present:0};
    const {remote,total,present}=row;
    if(typeof remote!=="boolean"||typeof total!=="number"||typeof present!=="number"||
      !Number.isInteger(total)||total<1||total>130||!Number.isInteger(present)||present<0||present>total)
      throw Error("Повреждён список.");
    return {root,remote,total,present};
  });
}
export async function forgetMovie(root:string){
  const [ok]=await workspaceRecords()?.batch("media-storage",[{op:"forget",key:root}])??[];
  if(ok!==true)throw Error("Не удалось убрать запись.");
}

export class MovieWriteError extends Error {}

// Оглавление публикуется последним. До чтения источника сверяем наличие
// и содержимое томов в нативном хранилище выбранного владельца.
export async function storeMovie(input:MoviePlan|string,progress:Progress,signal:AbortSignal,profile:PrivacyProfile){
  const api=workspaceRecords();
  if(!api)throw Error("Нужен открытый профиль AltNet.");
  const root=typeof input==="string"?input:input.root;
  signal.throwIfAborted();
  let cancellation:Promise<unknown>|undefined;
  const cancel=()=>{cancellation??=api.batch("media-storage",[{op:"cancel",key:root}]).catch(()=>{});};
  signal.addEventListener("abort",cancel,{once:true});
  try{
    const [row]=await api.batch("media-storage",[typeof input==="string"?
      {op:"resume",key:root}:
      {op:"plan",key:root,value:{index:input.car.slice().buffer,remote:!!input.remote}}]);
    signal.throwIfAborted();
    if(!isRecord(row)||!Array.isArray(row.missing))throw Error("Не удалось проверить сохранённые тома.");
    const plan=typeof input==="string"?
      (row.index instanceof ArrayBuffer?await fromIndex(root,profile,row.index):null):input;
    if(!plan)throw Error("Оглавление недоступно.");
    const {car,parts}=plan;
    const missing=row.missing;
    if(new Set(missing).size!==missing.length||missing.some(k=>typeof k!=="string"||!parts.has(k)))
      throw Error("Изменился состав публикации.");
    const skipped=parts.size-missing.length;
    let n=skipped;
    progress(n,parts.size+1);
    for(const key of [...missing,root]){
      signal.throwIfAborted();
      const bytes=key===root?car:await parts.get(key)!().catch(()=>{
        signal.throwIfAborted();
        throw new MovieWriteError(plan.remote?
          "Не удалось получить проверенную часть видео. Когда хранитель будет доступен, нажмите «Продолжить».":
          "Не удалось прочитать часть записи. Выберите тот же файл ещё раз.");
      });
      signal.throwIfAborted();
      const [saved]=await api.batch("media-storage",[{op:"store",key,value:bytes.slice().buffer}]).catch(()=>[]);
      signal.throwIfAborted();
      if(saved!==true)throw new MovieWriteError(key===root?
        "Не удалось закрепить оглавление. Проверьте сохранённые части и свободное место.":
        "Не удалось сохранить часть. Проверьте выделенное место и доступ к хранилищу.");
      progress(++n,parts.size+1);
    }
    return {plan,skipped};
  }finally{
    signal.removeEventListener("abort",cancel);
    cancel();
    await cancellation;
  }
}
