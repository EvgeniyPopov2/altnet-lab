import {useEffect,useRef,useState} from "react";
import {Captions,Pause,Play} from "lucide-react";
import {transcribe,CdrError} from "../../core/security/cdr";
import {accountService} from "../../core/identity/accountService";
import {clock,type MediaKind} from "../../core/identity/messageMedia";

export function MotionImage({url,alt,play}:{url:string;alt:string;play:boolean}){
  const canvas=useRef<HTMLCanvasElement>(null);
  useEffect(()=>{
    if(play)return;
    const image=new Image();
    image.onload=()=>{
      const el=canvas.current;
      if(!el)return;
      el.width=image.naturalWidth;el.height=image.naturalHeight;
      el.getContext("2d")?.drawImage(image,0,0);
      el.dataset.ready="true";
    };
    image.src=url;
    return ()=>{image.onload=null;image.removeAttribute("src");};
  },[url,play]);
  return play?<img src={url} alt={alt}/>:<canvas role="img" aria-label={alt} ref={canvas}/>;
}

function MotionPlayer({url,sticker}:{url:string;sticker:boolean}){
  const [play,set]=useState(false);
  return <button type="button" className="dm-loop" data-sticker={sticker} aria-pressed={play} onClick={()=>set(x=>!x)}>
    <MotionImage url={url} alt={sticker?"Анимированный стикер":"GIF"} play={play}/>
    {play?<Pause size={15}/>:<Play size={15}/>} {play?"Остановить":"Оживить"}
  </button>;
}

function Transcript({file}:{file:File}){
  const [text,set]=useState<string>(),[error,warn]=useState(""),[busy,wait]=useState(false);
  const scope=useRef<AbortController|null>(null);
  useEffect(()=>{
    const ctl=new AbortController();scope.current=ctl;
    const session=accountService.uploadSignal();
    session.addEventListener("abort",()=>{ctl.abort();set(undefined);wait(false);},{once:true,signal:ctl.signal});
    return ()=>ctl.abort();
  },[file]);
  async function listen(){
    const job=scope.current;
    if(!job||job.signal.aborted||busy)return;
    wait(true);warn("");
    try{
      const words=await transcribe(file);
      if(!job.signal.aborted)set(words||"Речь не удалось различить.");
    }catch(e){
      if(!job.signal.aborted)warn(e instanceof CdrError?e.message:"Не удалось разобрать речь на устройстве.");
    }finally{if(!job.signal.aborted)wait(false);}
  }
  return <div className="dm-words">
    <button type="button" disabled={busy} onClick={()=>text?set(undefined):void listen()}>
      <Captions size={17}/>{busy?"Распознаём на устройстве…":text?"Скрыть и забыть":"В текст · RU"}
    </button>
    {text&&<div role="status"><small>Черновая расшифровка · только у вас</small><p dir="auto">{text}</p></div>}
    {error&&<small role="alert">{error}</small>}
  </div>;
}

export default function MessagePlayer({kind,url,file}:{kind:MediaKind;url:string;file:File}){
  const box=useRef<HTMLDivElement>(null);
  const [t,tick]=useState(0),[duration,length]=useState(0),[playing,start]=useState(false),[rate,speed]=useState(1),[error,fail]=useState(false);
  if(kind==="gif"||kind==="animated")return <MotionPlayer url={url} sticker={kind==="animated"}/>;
  function player(){return box.current?.querySelector<HTMLMediaElement>("video,audio");}
  function toggle(){
    const media=player();
    if(media?.paused)void media.play().catch(()=>fail(true));else media?.pause();
  }
  const attrs={src:url,preload:"metadata",onError:()=>fail(true),onPlay:()=>start(true),onPause:()=>start(false),
    onTimeUpdate:()=>tick(player()?.currentTime??0),onDurationChange:()=>length(player()?.duration??0)};
  return <div className="dm-player" ref={box}>
    {kind==="circle"?<video {...attrs} onClick={toggle} playsInline disablePictureInPicture/>:<audio {...attrs}/>}
    <div className="dm-transport">
      <button type="button" onClick={toggle} aria-label={playing?"Пауза":"Воспроизвести"}>
        {playing?<Pause size={16}/>:<Play size={16}/>}
      </button>
      <input type="range" min={0} step={0.05} aria-label="Перемотка" disabled={!Number.isFinite(duration)||duration<=0}
        max={Number.isFinite(duration)&&duration>0?duration:60} value={t} onChange={e=>{
          const el=player();if(el)el.currentTime=e.currentTarget.valueAsNumber;
        }}/>
      <small>{clock(t||duration)}</small>
      <button type="button" title="Скорость воспроизведения" onClick={()=>{
        const el=player();if(el){el.playbackRate=rate>=2?1:rate+.5;speed(el.playbackRate);}
      }}>{rate}×</button>
    </div>
    {error&&<small role="alert">Запись не воспроизводится в этом клиенте.</small>}
    {kind==="voice"&&<Transcript file={file}/>}
  </div>;
}
