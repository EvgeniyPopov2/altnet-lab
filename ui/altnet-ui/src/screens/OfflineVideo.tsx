import {workspaceRecords} from "../core/nativeWorkspaceRecords";
import {useState} from "react";
import {HardDrive,Play,Trash2} from "lucide-react";
import {videoLimit} from "../core/sites/offlineVideo";
import type {QueueClip} from "../core/communities/travel";
import {size,type useOfflineMusic} from "./useOfflineMusic";
import {DownloadMusic} from "./OfflineMusic";
import MovieCover from "./MovieCover";

type Library=ReturnType<typeof useOfflineMusic>;
export function OfflineVideo({library,query,play}:{library:Library;query:string;play:(items:QueueClip[],i:number)=>void}){
  const [ask,confirm]=useState("");
  const canDownload=!!workspaceRecords()?.linuxSites;
  const used=library.videos.reduce((sum,c)=>sum+c.size,0);
  const reserved=library.videos.reduce((sum,c)=>sum+c.reserve,0);
  const rows=library.videos.filter(c=>c.title.toLocaleLowerCase("ru").includes(query));
  return <section className="vc-off" aria-label="Офлайн-видео">
    <div className="vc-head">
      <HardDrive size={24}/><div><h2>Видео без интернета</h2>
      <p>Занято {size(used)} из 2 ГиБ{reserved>used?" · ещё "+size(reserved-used)+" под незавершённые загрузки":""}</p>
      <progress value={used} max={videoLimit} aria-label="Занято офлайн-видео"/>
      <p>Копии зашифрованы и доступны в этом профиле на этом устройстве. Раздача не включается.</p></div>
    </div>
    {library.note&&<p role="status">{library.note}</p>}
    {library.busy&&<button className="vh-action" onClick={library.cancel}>{library.busy} · Отменить</button>}
    {!rows.length&&<p>{query?"Ничего не найдено.":!canDownload?"Скачивание из сети доступно в приложении AltNet для Ubuntu.":"Откройте фильм или клип и нажмите «Скачать на устройство». Здесь можно продолжить прерванную загрузку."}</p>}
    <div className="vh-grid">{rows.map(c=>{
      const ready=c.done===c.parts;
      return <article key={c.cid} data-video-copy={ready?"ready":"partial"}>
        <button className="vh-open" disabled={!ready} onClick={()=>play([{cid:c.cid,title:c.title,kind:c.kind,offline:true}],0)}>
          <span className="vh-cover"><MovieCover cid={c.cid}/><span>{ready?<><Play size={15}/>Смотреть офлайн</>:<>Получено частей · {c.done} / {c.parts}</>}</span></span>
          <b dir="auto">{c.title}</b>
        </button>
        <small>{c.height}p · {size(c.size)} · {Math.ceil(c.duration/60)} мин</small>
        <div className="vh-row">
          {canDownload&&!ready&&!library.busy&&<DownloadMusic library={library} tracks={[c]}/>}
          <button className="vh-action" disabled={!!library.busy} onClick={()=>{
            if(ask!==c.cid)confirm(c.cid);
            else{confirm("");void library.update([c],true);}
          }}><Trash2 size={15}/>{ask===c.cid?"Подтвердить удаление":"Удалить копию"}</button>
          {ask===c.cid&&<button className="vh-action" onClick={()=>confirm("")}>Отмена</button>}
        </div>
      </article>;
    })}</div>
  </section>;
}
