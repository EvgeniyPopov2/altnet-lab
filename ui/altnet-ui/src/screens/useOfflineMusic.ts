import {useEffect,useRef,useState} from "react";
import {useDownloads} from "../components/downloadContext";
import {accountService,type Profile} from "../core/identity/accountService";
import type {MusicStream} from "../core/sites/movieLibrary";
import {musicRetries,waitForMusic} from "../core/sites/musicRecovery";
import {TrafficGate,type DownloadQueue} from "../core/sites/downloadQueue";
import {effectiveLimit,resourcePause} from "../core/sites/networkPlan";
import {removeMusic,savedMusic,saveMusic,type SavedSong} from "../core/sites/offlineMusic";
import {removeVideo,savedVideos,saveVideo,type VideoCopy} from "../core/sites/offlineVideo";
import type {QueueClip} from "../core/communities/travel";

function allowed(q:DownloadQueue,signal:AbortSignal){
  signal.throwIfAborted();
  const s=q.snapshot();
  if(s.active||s.busy||s.call||s.outside||s.paused||s.budget?.blocked||
    !s.resources||resourcePause(s.resources)||s.resources.budget?.blocked)throw Error("pause");
}
export const size=(n:number)=>n<1024**2?Math.ceil(n/1024)+" КиБ":Number((n/1024**2).toFixed(1)).toLocaleString("ru")+" МиБ";

export function useOfflineMusic(profile:Profile,owner:string,cover:(cid:string)=>string|undefined,eligible:(c:QueueClip)=>boolean,musicStream?:MusicStream){
  const [rows,list]=useState<SavedSong[]>([]),[busy,set]=useState(""),[note,tell]=useState("");
  const [activeCopy,focus]=useState("");
  const [videos,listVideos]=useState<VideoCopy[]>([]);
  const ref=useRef<AbortController|null>(null);
  const {queue}=useDownloads();
  useEffect(()=>{
    let live=true;
    let revision=0;
    const sync=()=>{
      const ticket=++revision;
      const warn=()=>{if(live&&revision===ticket)tell("Офлайн-коллекция недоступна. Проверьте версию и хранилище клиента.");};
      void accountService.offlineMusic(profile,owner).then(savedMusic).then(r=>{if(live&&revision===ticket)list(r);},warn);
      void accountService.offlineMusic(profile,owner,"video").then(savedVideos).then(r=>{if(live&&revision===ticket)listVideos(r);},warn);
    };
    sync();
    addEventListener("altnet:offline-music",sync);
    return ()=>{live=false;ref.current?.abort();removeEventListener("altnet:offline-music",sync);};
  },[profile,owner]);
  const hasVideo=(cid:string)=>videos.some(r=>r.cid===cid&&r.done===r.parts);
  const has=(cid:string)=>rows.some(r=>r.cid===cid)||hasVideo(cid);
  async function update(items:QueueClip[],remove=false){
    if(ref.current)return;
    const controller=ref.current=new AbortController();
    const signal=controller.signal;
    let count=0;
    focus(items.map(c=>c.cid).join(","));
    set("Подготовка…");tell("");
    try{
      const files=items.filter(c=>remove||!has(c.cid));
      for(const c of files){
        signal.throwIfAborted();
        const audio=c.kind==="music";
        const vault=await accountService.offlineMusic(profile,owner,audio?"music":"video");
        if(remove)await (audio?removeMusic:removeVideo)(vault,c.cid);
        else{
          if(!queue||queue.profile!==profile||!eligible(c))throw Error("blocked");
          const rate=()=>effectiveLimit(queue.snapshot().limit,queue.snapshot().resources);
          const gate=new TrafficGate(rate);
          const label="Скачиваем "+(count+1)+" из "+files.length;
          let progress=label;
          let lastSample=-Infinity;
          const ready=async()=>{
            for(let attempt=0;;attempt++){
              signal.throwIfAborted();
              vault.check();
              if(!eligible(c))throw Error("blocked");
              const s=queue.snapshot();
              if(s.call||s.outside||s.paused||s.budget?.blocked||s.resources?.budget?.blocked)throw Error("pause");
              if(navigator.onLine && s.online){
                const refresh=performance.now()-lastSample>=3000;
                if(!refresh || await queue.sample(false)){
                  if(refresh)lastSample=performance.now();
                  vault.check();
                  if(!eligible(c))throw Error("blocked");
                  allowed(queue,signal);
                  set(progress);
                  return;
                }
              }
              if(attempt>=musicRetries)throw Error("pause");
              set(label+" · Ждём сеть");
              await waitForMusic(attempt,signal);
            }
          };
          set(label);
          const transfer:import("../core/sites/movieLibrary").MovieTransfer={
            ...(audio?{music:true,musicStream}:{video:true}),limited:()=>true,
            before:async bytes=>{
              await ready();
              if(bytes){await gate.charge(bytes,signal);await ready();}
            },
            retryBlock:async attempt=>{
              lastSample=-Infinity;
              set(label+" · Связь прервалась, продолжим автоматически");
              await waitForMusic(attempt,signal);
            },
            verified:f=>set(progress=label+" · "+Math.round(f*100)+"%"),
            received:(_bytes,total)=>set(progress=label+" · "+size(total))
          };
          if(audio)await saveMusic(vault,c.cid,signal,transfer,cover(c.cid));
          else await saveVideo(vault,c.cid,signal,transfer,()=>queue.snapshot().resources?.free??null);
        }
        // Обновление от события асинхронно. До подтверждения из индекса нельзя
        // освобождать кнопку и показывать успешную загрузку или удаление.
        dispatchEvent(new Event("altnet:offline-music"));
        if(audio){
          const next=await savedMusic(vault);
          signal.throwIfAborted();
          list(next);
          if(next.some(r=>r.cid===c.cid)===remove)throw Error("index");
        }else{
          const next=await savedVideos(vault);
          signal.throwIfAborted();
          listVideos(next);
          const row=next.find(r=>r.cid===c.cid);
          if(remove?!!row:!row||row.done!==row.parts)throw Error("index");
        }
        count++;
      }
      tell(remove?"Копия удалена с устройства.":"Доступно без сети · "+count);
    }catch(error){
      const reason=error instanceof Error?error.message:"";
      dispatchEvent(new Event("altnet:offline-music"));
      tell((signal.aborted?"Загрузка остановлена.":reason==="blocked"?"Запись недоступна или заблокирована.":reason==="pause"?"Проверьте сеть и ограничения загрузок в сетевом центре. Повторите после звонка или паузы.":
        reason==="Для скачивания нужен аудиотрек до 64 МиБ."||reason==="В офлайн-коллекции недостаточно места."?reason:
        reason.startsWith("Мало места для видео.")?"Недостаточно места для видео. Освободите место на устройстве или удалите ненужные копии.":
        "Не удалось обновить коллекцию. Проверьте доступность записи и свободное место.")+(count?" Готово · "+count:""));
    }finally{set("");ref.current=null;}
  }
  return {rows,videos,activeCopy,hasVideo,has,update,busy,note,cancel:()=>ref.current?.abort()};
}
