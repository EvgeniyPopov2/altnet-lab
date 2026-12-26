import {useEffect,useRef,useState} from "react";
import {Expand,Film,VolumeX,X} from "lucide-react";
import LocalSiteFrame from "../components/LocalSiteFrame";
import {stageHtml} from "../core/sites/stage";
import {loadPoster,previewWindow} from "../core/communities/filmStudio";
import type {VideoRow} from "../core/communities/videoCatalogue";
import type {watchMovie} from "../core/sites/movieLibrary";
import type {Profile} from "../core/identity/accountService";

type Stream=Awaited<ReturnType<typeof watchMovie>>;
export type FilmAccess={
  active:boolean;profile:Profile;
  allowed:(row:VideoRow,poster?:string)=>boolean;
  stream:(cid:string,signal:AbortSignal)=>Promise<Stream>;
};
type View={kind:"poster"|"excerpt";file?:Blob;stream?:Stream;error?:boolean};

export function FilmExtras({access,row,ready}:{access:FilmAccess;row:VideoRow;ready:boolean}){
  const [view,set]=useState<View>();
  const current=useRef<AbortController|null>(null);
  const poster=row.edition?.video.poster;
  const dialog=useRef<HTMLDialogElement>(null);
  const visible=!!view;
  function close(){current.current?.abort();current.current=null;set(undefined);}
  useEffect(()=>()=>current.current?.abort(),[]);
  useEffect(()=>{
    if(!visible)return;
    const element=dialog.current!;
    element.showModal();
    const hide=()=>{if(document.hidden)close();};
    document.addEventListener("visibilitychange",hide);
    const timeout=setTimeout(close,90000);
    return ()=>{clearTimeout(timeout);element.close();document.removeEventListener("visibilitychange",hide);};
  },[visible]);
  async function show(kind:View["kind"]){
    if(current.current||!access.active||document.hidden||!access.allowed(row,kind==="poster"?poster:undefined))return;
    const controller=current.current=new AbortController(),signal=controller.signal;
    set({kind});
    try{
      if(kind==="poster"&&poster){
        const file=await loadPoster(poster,access.profile,signal);
        if(!signal.aborted)set({kind,file});
      }else if(kind==="excerpt"&&ready){
        const stream=await access.stream(row.clip.cid,signal);
        if(stream.cid!==row.clip.cid||!stream.levels.some(h=>h>0)||!(stream.duration>0))throw Error();
        if(!signal.aborted)set({kind,stream});
      }else throw Error();
    }catch{if(!signal.aborted)set({kind,error:true});}
  }
  const image=view?.kind==="poster";
  return <>
    {poster&&access.allowed(row,poster)&&<button type="button" className="vh-action" data-full-poster onClick={()=>void show("poster")}><Expand size={15}/>Постер</button>}
    {ready&&access.allowed(row)&&<button type="button" className="vh-action" data-excerpt onClick={()=>void show("excerpt")}><Film size={16}/>Видеопревью</button>}
    {view&&<dialog className="cf-screen" ref={dialog} onCancel={close} aria-label={image?"Постер":"Видеопревью"} onClick={e=>{if(e.target===e.currentTarget)close();}}>
      <div className="cf-screen-title"><div><small>{image?"ПОСТЕР":"ВИДЕОПРЕВЬЮ"}</small><strong dir="auto">{row.edition?.video.title??row.label}</strong></div>
        <button type="button" aria-label="Закрыть просмотр" onClick={close}><X size={21}/></button></div>
      {view.error?<p role="alert">Материал недоступен. Проверьте соединение и повторите позже.</p>:
        view.file?<FullImage file={view.file}/>:
        view.stream?<Excerpt stream={view.stream} second={row.edition?.video.excerpt} close={close}
          fail={()=>{current.current?.abort();set({kind:"excerpt",error:true});}}/>:
        <p role="status">{image?"Проверяем постер…":"Готовим фрагмент…"} </p>}
    </dialog>}
  </>;
}

function FullImage({file}:{file:Blob}){
  const [url,set]=useState("");
  useEffect(()=>{
    const src=URL.createObjectURL(file);set(src);return ()=>URL.revokeObjectURL(src);
  },[file]);
  const [zoom,toggle]=useState(false);
  return <div className="cf-image"><button type="button" aria-label="Исходный размер" aria-pressed={zoom} onClick={()=>toggle(!zoom)}>
    {url&&<img src={url} alt="Полный постер"/>}</button></div>;
}

// Плеер получает только проверенные блоки. Позиция и звук основного просмотра не меняются.
function Excerpt({stream,second,close,fail}:{stream:Stream;second?:number;close:()=>void;fail:()=>void}){
  const frame=useRef<HTMLIFrameElement>(null);
  const {start,end}=previewWindow(stream.duration,second);
  const [at,position]=useState(start);
  useEffect(()=>{
    const onMessage=(e:MessageEvent)=>{
      if(!e.source||e.source!==frame.current?.contentWindow||e.origin!=="null"||e.data?.id!==0)return;
      if(e.data.type==="altnet.wave-unavailable"){fail();return;}
      if(e.data.type!=="altnet.stage-state")return;
      const {at,paused,muted,volume}=e.data;
      if(!paused&&(muted!==true||volume!==0)){fail();return;}
      if(!Number.isFinite(at)||at<start-.2)return;
      if(at>=end-.06)close();else position(Math.max(start,at));
    };
    window.addEventListener("message",onMessage);
    return ()=>window.removeEventListener("message",onMessage);
  },[start,end,fail,close]);
  function ready(){
    if(frame.current)frame.current.tabIndex=-1;
    const send=(op:string,fields:object)=>frame.current?.contentWindow?.postMessage({type:"altnet.stage-control",op,...fields},"*");
    send("volume",{volume:0});send("compact",{compact:true});
  }
  return <div className="cf-excerpt" data-excerpt-start={start} data-excerpt-at={at}>
    <LocalSiteFrame html={stageHtml} paths={["index.html"]} fragment="" assetCount={1} loadMedia={stream.loadMedia}
      title="Фрагмент фильма" className="cf-excerpt-frame" frameRef={frame} autoplay onEnded={close}
      movie={{start,duration:stream.duration,ready,progress:time=>{if(time>=end)close();}}}/>
    <div><VolumeX size={15}/>Без звука<progress aria-label="Просмотр фрагмента" value={at-start} max={end-start}/>
      {Math.ceil(end-at)} с</div>
  </div>;
}
