import {musicRetries,waitForMusic} from "./musicRecovery";
import {BLOCK,checkTracks,filmVolume,MAX_FILM,VOLUME,volumeBlocks,mergeVolumes,type FilmTrack} from "./film";
import {createSitePackage,filmIndex,parseSiteRoot} from "./ipfsSitePackage";
import {workspaceRecords} from "../nativeWorkspaceRecords";
import {isRecord} from "../records";
import type {PrivacyProfile} from "../policy/types";

export type MoviePlan={
  root:string; title:string; tracks:FilmTrack[]; car:Uint8Array; remote?:boolean;
  parts:Map<string,()=>Promise<Uint8Array>>;
};
type Progress=(done:number,total:number)=>void;

export async function makeMovie(title:string, files:File[], progress:Progress, signal:AbortSignal,
  onValidated?:(file:File,duration:number)=>void):Promise<MoviePlan>{
  title=title.trim();
  let total=files.reduce((n,f)=>n+f.size,0);
  if (!title || title.length>120 || !files.length || files.length>3 || !total || total>MAX_FILM)
    throw Error("Укажите название и до трёх файлов общим размером до 1 ГиБ.");
  const {cleanMedia,movieType}=await import("../security/mediaCdr");
  const cleaned:File[]=[];
  let bytes=0;
  // До первого CID готовим весь набор, включая варианты ручного качества.
  for(const file of files){
    const clean=await cleanMedia(file,movieType(file),signal,MAX_FILM-bytes);
    cleaned.push(clean);bytes+=clean.size;
  }
  const parts:MoviePlan["parts"]=new Map();
  const tracks:FilmTrack[]=[];
  let done=0,mime="",hint="";
  const {videoReader}=await import("./videoReader");
  total=bytes;
  for (const f of cleaned.sort((a,b)=>a.size-b.size)){
    signal.throwIfAborted();
    if(!f.size || !/\.(webm|mp4)$/i.test(f.name))throw Error("Выберите WebM или MP4.");
    const container=/\.webm$/i.test(f.name)?"webm":"mp4";
    let lastByte=0;
    const reader=await videoReader({size:f.size,container,read:async(a,b)=>{
      signal.throwIfAborted();
      lastByte=Math.max(lastByte,b);
      return new Uint8Array(await f.slice(a,b).arrayBuffer());
    }}).catch(()=>null);
    if(!reader) throw Error("Не удалось прочитать видео. Проверьте дорожки и длительность.");
    const track:FilmTrack={size:f.size,height:reader.height,duration:reader.duration,container,chunks:[],parts:[]};
    try{
      if(mime && mime!==reader.mime)throw Error("Для переключения нужны одинаковые контейнер и кодеки видео и звука.");
      if(typeof MediaSource!=="undefined" && !MediaSource.isTypeSupported(reader.mime))throw Error("Этот формат не поддерживается плеером.");
      mime=reader.mime;
      // Повторяем старт встроенного плеера на локальной младшей дорожке.
      // Если индекс в конце, оставляем прежнее чтение начала вместе с хвостом.
      const first=await reader.part(0);
      if(!tracks.length && container==="webm" && lastByte<=2*BLOCK) {
        if(first.end<3.9 && first.end<first.duration-0.02)await reader.part(first.end+0.001);
        if(lastByte<=2*BLOCK)hint=' data-alt-head="'+(lastByte<=BLOCK?1:2)+'"';
      }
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
    '<main><small>ALTNET / '+(tracks[0].height?"ВИДЕО":"МУЗЫКА")+'</small><h1>'+safe+'</h1><video controls playsinline preload="none" src="alt-film:0:"'+hint+'></video></main>';
  const index=await createSitePackage(title,[{path:"index.html",title,html}],new Map([["index.html",tracks]]));
  signal.throwIfAborted();
  if(onValidated&&tracks[0].height){
    const preferred=tracks.findIndex(t=>t.height>=360&&t.height<=720);
    const i=preferred<0?0:preferred;
    onValidated(cleaned[i],tracks[i].duration);
  }
  return {...index,title,tracks,parts};
}

export async function fetchMovie(address:string,profile:PrivacyProfile,signal?:AbortSignal,transfer?:MovieTransfer,interactive=true,musicPlayback=false):Promise<MoviePlan>{
  const root=parseSiteRoot(address.trim().replace(/^ipfs:\/\//,"").replace(/\/$/,"")).toString();
  const api=workspaceRecords();
  if(!api)throw Error("Откройте приложение AltNet.");
  signal?.throwIfAborted();
  const musicStream=transfer?.musicStream;
  if(musicStream && !musicStream.signal.aborted && musicStream.profile===profile && musicStream.root===root && transfer.ticket===undefined){
    // Даже для уже открытого трека заново проверяем индекс по запрошенному CID.
    return fromIndex(root,profile,musicStream.index.slice().buffer,transfer);
  }
  // Обновление объявлений требует непосредственного нажатия. При докачке и
  // предзагрузке читаем только из уже разрешённых источников текущего профиля.
  const movieLink=profile==="anon" && signal && interactive && !transfer ? Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("") : undefined;
  const cancel=()=>{
    if(movieLink)void api.batch("site-transport",[{op:"cancel",key:movieLink}]).catch(()=>{});
  };
  signal?.addEventListener("abort",cancel,{once:true});
  let raw:unknown;
  try {
    for(let attempt=0;;attempt++){
      try{
        // Только начальное нажатие даёт право запросить обновление объявлений.
        [raw]=await api.batch("site-transport",[{cid:root,profile,movieLink:attempt?undefined:movieLink,
          ...(!attempt&&profile==="fast"&&interactive&&!transfer?{mediaIndex:true}:{})}]);
        break;
      }catch{
        signal?.throwIfAborted();
        if(!transfer && musicPlayback && signal && attempt<4){
          await waitForMusic(attempt,signal);
          continue;
        }
        if(!(transfer?.music||transfer?.video) || attempt>=musicRetries)throw Error("Не удалось получить оглавление. Проверьте ссылку и доступность хранителей в выбранном профиле.");
        await transfer.retryBlock(attempt);
        await transfer.before(0);
      }
    }
    signal?.throwIfAborted();
  } finally {
    signal?.removeEventListener("abort",cancel);
  }
  if(!(raw instanceof ArrayBuffer))throw Error("Индекс недоступен.");
  return fromIndex(root,profile,raw,transfer);
}

/** По нажатию зрителя. HTML публикации не передаётся плееру раздела «Видео». */
export async function watchMovie(address:string,profile:PrivacyProfile,signal:AbortSignal,interactive=true,musicPlayback=false){
  const plan=await fetchMovie(address,profile,signal,undefined,interactive,musicPlayback);
  // Удерживаем только последний ответ плеера (до двух блоков), включая
  // запрос в полёте. При закрытии трека ссылку на ответ сразу отпускаем.
  let recent:{volume:string;ids:string[];pending:Promise<ArrayBuffer>}|undefined;
  const audio=plan.tracks.length===1 && plan.tracks[0].height===0;
  if(audio)signal.addEventListener("abort",()=>{recent=undefined;},{once:true});
  const musicStream:MusicStream|undefined=audio?{
    root:plan.root,profile,signal,index:plan.car,
    block(volume,id){
      if(!signal.aborted && recent?.volume===volume && recent.ids.includes(id))return recent.pending;
    }
  }:undefined;
  return watchPlan(plan,signal,async(select,media)=>{
    const api=workspaceRecords();
    if(!api)throw Error();
    signal.throwIfAborted();
    const pending=api.batch("site-transport",[{cid:plan.root,profile,select,...media}]).then(([part])=>{
      if(!(part instanceof ArrayBuffer))throw Error();
      return part;
    });
    if(musicStream)recent={volume:media.volume,ids:select,pending};
    try{return new Uint8Array(await pending);}
    catch(error){
      if(recent?.pending===pending)recent=undefined;
      throw error;
    }
  },{musicStream});
}

export type MusicStream={
  root:string;profile:PrivacyProfile;signal:AbortSignal;index:Uint8Array;
  block:(volume:string,id:string)=>Promise<ArrayBuffer>|undefined;
};

export async function watchPlan(plan:Pick<MoviePlan,"root"|"title"|"tracks"|"car">,signal:AbortSignal,
  volume:(select:string[],part:import("./film").PartRequest)=>Promise<Uint8Array>,network?:{musicStream?:MusicStream}){
  const musicStream=network?.musicStream;
  const {openSitePage}=await import("./ipfsSitePackage");
  const {loadMedia}=await openSitePage(plan.root,"index.html",async(select,media)=>{
    signal.throwIfAborted();
    if(!media)return plan.car;
    if(!Array.isArray(select))throw Error();
    const bytes=await volume(select,media);
    signal.throwIfAborted();
    return bytes;
  },network ? signal : undefined);
  signal.throwIfAborted();
  if(!loadMedia?.film || loadMedia.film.id!==0)throw Error();
  return {cid:plan.root,title:plan.title,loadMedia,musicStream,duration:plan.tracks[0].duration,levels:plan.tracks.map(t=>t.height)};
}

export type MovieTransfer={
  music?:boolean;
  video?:boolean;
  musicStream?:MusicStream;
  ticket?:number;
  limited:()=>boolean;
  before:(bytes:number)=>Promise<void>;
  retryBlock:(attempt:number)=>Promise<void>;
  received:(bytes:number,position:number)=>void;
  verified:(bytes:number)=>void;
};

async function fromIndex(root:string,profile:PrivacyProfile,raw:ArrayBuffer,transfer?:MovieTransfer):Promise<MoviePlan>{
  const api=workspaceRecords();
  if(!api)throw Error("Медиатека недоступна.");
  const car=new Uint8Array(raw);
  const {tracks,title,proof}=await filmIndex(car,root);
  const parts:MoviePlan["parts"]=new Map();
  for(const t of tracks)for(const [n,link] of t.parts.entries()){
    const volume=link.toString(), size=Math.min(VOLUME,t.size-n*VOLUME);
    const read=async(select?:string[])=>{
      const source=transfer?.musicStream;
      if(select?.length===1 && transfer?.ticket===undefined && source?.root===root &&
          source.profile===profile && !source.signal.aborted){
        const cached=source.block(volume,select[0]);
        if(cached)return cached;
      }
      const [data]=await api.batch("site-transport",[{cid:root,profile,volume,proof,
        ...(select?{select}:{}),...(transfer?.ticket!==undefined?{queueTicket:transfer.ticket}:{})}]);
      if(!(data instanceof ArrayBuffer))throw Error("Часть недоступна.");
      return data;
    };
    parts.set(volume,async()=>{
      if(!transfer || !transfer.limited()){
        if(transfer)await transfer.before(size);
        const bytes=new Uint8Array(await read());
        const {blocks}=await volumeBlocks(bytes,volume);
        transfer?.received([...blocks.values()].reduce((s,b)=>s+b.bytes.length,0),size);
        return bytes;
      }
      // При лимите запрашиваем только следующий блок. Повторяющиеся блоки
      // учитываем в объёме файла, но не оплачиваем трафиком дважды.
      const offset=n*VOLUME/BLOCK;
      const ids=t.chunks.slice(offset,offset+Math.ceil(size/BLOCK)).map(c=>c.toString());
      const unique=new Map<string,number>();
      ids.forEach((id,i)=>unique.set(id,Math.min(BLOCK,size-i*BLOCK)));
      const replies:ArrayBuffer[]=[];
      const got=new Set<string>();
      for(const [id,length] of unique){
        if(got.has(id))continue;
        // Короткий обрыв в конце тома не должен стоить ещё 31 оплаченного блока.
        // Верификация вне цикла. Повреждённые ответы не повторяем здесь.
        let data:ArrayBuffer;
        for(let attempt=0;;attempt++){
          await transfer.before(length);
          try{data=await read([id]);break;}
          catch(error){
            if(attempt>=(transfer.music||transfer.video?musicRetries:2))throw error;
            await transfer.retryBlock(attempt);
          }
        }
        const {blocks}=await volumeBlocks(new Uint8Array(data),volume,[id]);
        replies.push(data);
        let useful=0;
        for(const [key,block] of blocks)if(!got.has(key)){
          got.add(key);useful+=block.bytes.length;
        }
        transfer.received(useful,ids.reduce((sum,k)=>sum+(got.has(k)?unique.get(k)!:0),0));
      }
      const bytes=new Uint8Array(await mergeVolumes(replies,volume,[...unique.keys()]));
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
export async function storeMovie(input:MoviePlan|string,progress:Progress,signal:AbortSignal,profile:PrivacyProfile,transfer?:MovieTransfer){
  const api=workspaceRecords();
  if(!api)throw Error("Нужен открытый профиль AltNet.");
  const root=typeof input==="string"?input:input.root;
  signal.throwIfAborted();
  let cancellation:Promise<unknown>|undefined;
  const cancel=()=>{cancellation??=api.batch("media-storage",[{op:"cancel",key:root}]).catch(()=>{});};
  signal.addEventListener("abort",cancel,{once:true});
  try{
    const [row]=await api.batch("media-storage",[typeof input==="string"?
      (transfer?{op:"dequeue",key:root,value:{ticket:transfer.ticket}}:{op:"resume",key:root}):
      {op:"plan",key:root,value:{index:input.car.slice().buffer,remote:!!input.remote}}]);
    signal.throwIfAborted();
    if(!isRecord(row)||!Array.isArray(row.missing))throw Error("Не удалось проверить сохранённые тома.");
    const plan=typeof input==="string"?
      (row.index instanceof ArrayBuffer?await fromIndex(root,profile,row.index,transfer):null):input;
    if(!plan)throw Error("Оглавление недоступно.");
    const {car,parts}=plan;
    const missing=row.missing;
    if(new Set(missing).size!==missing.length||missing.some(k=>typeof k!=="string"||!parts.has(k)))
      throw Error("Изменился состав публикации.");
    const skipped=parts.size-missing.length;
    const sizes=new Map<string,number>();
    if(transfer)for(const t of plan.tracks)t.parts.forEach((v,i)=>sizes.set(v.toString(),Math.min(VOLUME,t.size-i*VOLUME)));
    let verified=0;
    for(const [id,size] of sizes)if(!missing.includes(id))verified+=size;
    transfer?.verified(verified);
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
      verified+=sizes.get(key)??0;
      transfer?.verified(verified);
      progress(++n,parts.size+1);
    }
    return {plan,skipped};
  }finally{
    signal.removeEventListener("abort",cancel);
    cancel();
    await cancellation;
  }
}
