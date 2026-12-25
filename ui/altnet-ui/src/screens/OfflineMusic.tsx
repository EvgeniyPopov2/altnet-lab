import {useState} from "react";
import {Download,HardDrive,Play,Trash2} from "lucide-react";
import {workspaceRecords} from "../core/nativeWorkspaceRecords";
import {libraryLimit} from "../core/sites/offlineMusic";
import type {QueueClip} from "../core/communities/travel";
import {size,type useOfflineMusic} from "./useOfflineMusic";
import AlbumArt from "./AlbumArt";

type Library=ReturnType<typeof useOfflineMusic>;
export function DownloadMusic({library,tracks}:{library:Library;tracks:QueueClip[]}){
  const all=tracks.every(t=>library.has(t.cid));
  const current=tracks.map(t=>t.cid).join(",")===library.activeCopy;
  const partial=tracks.length===1&&!all&&library.videos.some(v=>v.cid===tracks[0].cid);
  return <div className="aw-download">
    {library.busy&&current?<button className="vh-action" onClick={library.cancel}>{library.busy} · Отменить</button>:
      <button className="vh-action" disabled={all||!!library.busy} onClick={()=>void library.update(tracks)}>
        {all?<HardDrive size={15}/>:<Download size={15}/>}{all?"Доступно офлайн":partial?"Продолжить загрузку":tracks.length===1?"Скачать на устройство":"Скачать подборку"}</button>}
    {current&&library.note&&<small role="status">{library.note}</small>}
  </div>;
}

export function OfflineMusic({library,query,play,cover}:{library:Library;query:string;play:(items:QueueClip[],i:number)=>void;cover:(cid:string)=>string|undefined}){
  const [ask,confirm]=useState("");
  const items=library.rows.filter(t=>t.title.toLowerCase().includes(query)).map(t=>({...t,offline:true}));
  const used=library.rows.reduce((n,r)=>n+r.size,0);
  if(!workspaceRecords()?.linuxSites&&!items.length)return <section className="aw-authors">
    <article><h3><HardDrive size={18}/>Без интернета</h3>
      <p>Загрузка из сети доступна в клиенте Ubuntu. Здесь можно слушать свои записи через «Музыка» → «С устройства».</p>
    </article>
  </section>;
  return <section className="aw-authors" aria-label="Офлайн-коллекция">
    <article>
      <h3><HardDrive size={18}/>Без интернета</h3>
      <p>{size(used)} из {size(libraryLimit)} · только на этом устройстве</p>
      <progress value={used} max={libraryLimit} aria-label="Занято офлайн-музыкой"/>
      {!!items.length&&<div className="aw-row"><button className="vh-action vh-primary" onClick={()=>play(items,0)}><Play size={16}/>Слушать офлайн</button></div>}
      {!items.length&&<p>{query?"Ничего не найдено.":"Откройте трек в плеере и нажмите «Скачать на устройство». В плейлисте можно скачать сразу все треки."}</p>}
      {library.note&&<p role="status">{library.note}</p>}
      {library.busy&&<button className="vh-action" onClick={library.cancel}>{library.busy} · Отменить</button>}
    </article>
    <div className="aw-offlist">{items.map((t,i)=><div key={t.cid} className="aw-offrow">
      <button className="vh-action" onClick={()=>play(items,i)}><AlbumArt cid={t.cid} cover={cover(t.cid)}/><bdi>{t.title}</bdi><small>{size(t.size)}</small></button>
      <button className="vh-action" aria-label={ask===t.cid?"Подтвердить удаление копии":"Удалить копию "+t.title} disabled={!!library.busy} onClick={()=>{
        if(ask!==t.cid)confirm(t.cid);
        else{confirm("");void library.update([t],true);}
      }}>{ask===t.cid?"Удалить?":<Trash2 size={16}/>}</button>
      {ask===t.cid&&<button className="vh-action" onClick={()=>confirm("")}>Отмена</button>}
    </div>)}</div>
    <p>Треки до 64 МиБ хранятся зашифрованными в этом профиле без раздачи.</p>
  </section>;
}
