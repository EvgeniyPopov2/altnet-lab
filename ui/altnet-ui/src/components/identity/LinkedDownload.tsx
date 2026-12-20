import {useContext,useEffect,useRef,useState} from "react";
import {CloudDownload,Play,X} from "lucide-react";
import LocalSiteFrame from "../LocalSiteFrame";
import {QueueContext} from "../downloadContext";
import type {MediaLoader} from "../../core/sites/ipfsSitePackage";
import type {Profile} from "../../core/identity/accountService";
import {fileTransfer} from "../../core/identity/fileTransfer";
import {prioritizeViewing} from "../../core/identity/keeperAvailability";
import type {FileView} from "../../core/identity/deviceContent";
import "./contactFiles.css";

const player='<!doctype html><style>body{margin:0;background:#090e13;color:#eee;font:14px system-ui}video{width:100%;height:calc(100vh - 54px);display:block}button{position:absolute;z-index:2;left:50%;top:44%;transform:translate(-50%,-50%);white-space:nowrap}select{margin-left:10px!important}</style><video playsinline controls preload="none" src="alt-media:0:"></video>';

export default function LinkedDownload({profile,file}:{profile:Profile;file:FileView}){
  const task=useRef<AbortController|null>(null);
  const frame=useRef<HTMLIFrameElement>(null);
  const queue=useContext(QueueContext);
  const [movie,show]=useState<MediaLoader>();
  const [busy,wait]=useState(false),[status,say]=useState("");
  useEffect(()=>()=>{task.current?.abort();},[profile,file.id,file.by]);
  useEffect(()=>busy?prioritizeViewing(profile):undefined,[busy,profile]);
  const size=file.size>=1024**3?(file.size/1024**3).toFixed(2)+" ГиБ":(file.size/1024**2).toFixed(1)+" МиБ";
  const film=file.kind==="film";
  const stop=()=>{
    task.current?.abort();task.current=null;
    show(undefined);say("");wait(false);
  };
  async function start(play:boolean){
    if(task.current)return;
    const c=new AbortController();
    task.current=c;
    wait(true);say(play?"Готовим просмотр…":"Ищем доступные части…");
    const error="Не удалось проверить или получить данные. Проверьте соединение и доступ к хранителям.";
    try{
      const api=fileTransfer(profile,file.contact,file.device,c.signal,file.scope,undefined,true,()=>{
        const s=queue?.snapshot(),r=s?.resources;
        if(s?.call||s?.budget?.blocked||r?.hold||r?.full)return 0;
        return s?.active||s?.limit||r?.weak||r?.flags.some(x=>x!=="link")?1:2;
      });
      if(play){
        const media:MediaLoader=async()=>[];
        media.privateVideo=async()=>{
          try{
            const reader=await api.watch({by:file.by,id:file.id});
            return {...reader,async part(...args){
              try{
                const fragment=await reader.part(...args);
                if(!c.signal.aborted)say("Проверено · "+Math.ceil(fragment.end)+" с из "+Math.ceil(fragment.duration)+" с");
                return fragment;
              }catch(e){if(!c.signal.aborted)say(error);throw e;}
            }};
          }catch(e){if(!c.signal.aborted)say(error);throw e;}
        };
        show(()=>media);say("Нажмите воспроизведение. Каждая часть проходит проверку.");
        return;
      }
      const result=await api.saveLinked(file.by,file.id,(stage,part,total)=>{
        if(!c.signal.aborted)say(stage==="check"?"Проверяем файл…":"Получено "+Math.floor(100*part!/total!)+" %");
      });
      if(!c.signal.aborted)say("Сохранено в загрузках · "+result);
    }catch{if(!c.signal.aborted)say(error);}
    if(!c.signal.aborted){task.current=null;wait(false);}
  }
  return <section className="id-linked" data-linked-file="">
    {file.waiting?<small>{film?"Видео":file.kind.toUpperCase()} · {size} · Нет хранителей. На исходном устройстве выберите автодоставку при отправке.</small>:<>
    <div className="id-copy-download">
      <strong>{film?"Видео":file.kind.toUpperCase()} · {size}</strong>
      {!busy&&film&&<button type="button" onClick={()=>void start(true)}><Play size={14}/>Смотреть</button>}
      {!busy?<button type="button" onClick={()=>void start(false)}><CloudDownload size={15}/>Сохранить</button>:
        <button type="button" onClick={stop}><X size={14}/>{movie?"Закрыть просмотр":"Отмена"}</button>}
    </div>
    {movie&&<div className="cf-screen"><LocalSiteFrame frameRef={frame} title="Просмотр из хранилища" fragment="" paths={[]}
      assetCount={1} loadMedia={movie} className="cf-movie" html={player}/></div>}
    <small role="status">{status||"По запросу · до "+new Date(file.expires).toLocaleString("ru-RU",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"})}</small></>}
  </section>;
}
