import {useEffect,useRef,useState} from "react";
import {useDownloads} from "../components/downloadContext";
import {accountService,type Profile} from "../core/identity/accountService";
import type {MusicStream} from "../core/sites/movieLibrary";
import {musicRetries,waitForMusic} from "../core/sites/musicRecovery";
import {TrafficGate,type DownloadQueue} from "../core/sites/downloadQueue";
import {effectiveLimit,resourcePause} from "../core/sites/networkPlan";
import {removeMusic,savedMusic,saveMusic,type SavedSong} from "../core/sites/offlineMusic";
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
  const ref=useRef<AbortController|null>(null);
  const {queue}=useDownloads();
  useEffect(()=>{
    let live=true;
    const sync=()=>void accountService.offlineMusic(profile,owner).then(savedMusic).then(r=>{if(live)list(r);})
      .catch(()=>{if(live)tell("Офлайн-коллекция недоступна. Проверьте версию и хранилище клиента.");});
    sync();
    addEventListener("altnet:offline-music",sync);
    return ()=>{live=false;ref.current?.abort();removeEventListener("altnet:offline-music",sync);};
  },[profile,owner]);
  const has=(cid:string)=>rows.some(r=>r.cid===cid);
  async function update(items:QueueClip[],remove=false){
    if(ref.current)return;
    const controller=ref.current=new AbortController();
    const signal=controller.signal;
    let count=0;
    set("Подготовка…");tell("");
    try{
      const vault=await accountService.offlineMusic(profile,owner);
      const files=items.filter(c=>c.kind==="music"&&(remove||!has(c.cid)));
      for(const c of files){
        signal.throwIfAborted();
        if(remove)await removeMusic(vault,c.cid);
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
          await saveMusic(vault,c.cid,signal,{
            music:true,musicStream,limited:()=>true,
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
          },cover(c.cid));
        }
        count++;
        dispatchEvent(new Event("altnet:offline-music"));
      }
      tell(remove?"Копия удалена с устройства.":"Доступно без сети · "+count);
    }catch(error){
      const reason=error instanceof Error?error.message:"";
      tell((signal.aborted?"Загрузка отменена.":reason==="blocked"?"Трек недоступен или заблокирован.":reason==="pause"?"Проверьте сеть и ограничения загрузок в сетевом центре. Повторите после звонка или паузы.":
        reason==="Для скачивания нужен аудиотрек до 64 МиБ."||reason==="В офлайн-коллекции недостаточно места."?reason:
        "Не удалось обновить коллекцию. Проверьте доступность трека и свободное место.")+(count?" Готово · "+count:""));
    }finally{set("");ref.current=null;}
  }
  return {rows,has,update,busy,note,cancel:()=>ref.current?.abort()};
}
