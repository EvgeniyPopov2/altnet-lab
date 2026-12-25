import {useEffect,useRef,useState} from "react";
import {createPortal} from "react-dom";
import {FolderOpen,SkipBack,SkipForward,X} from "lucide-react";
import {cleanMedia} from "../core/security/mediaCdr";

const mime:Record<string,string>={mp3:"audio/mpeg",wav:"audio/wav",ogg:"audio/ogg",opus:"audio/ogg",webm:"audio/webm"};
const limit=64*1024**2;
// Только очередь сеанса. Исходники и имена не попадают в карточку, историю или сетевой плеер.
export default function LocalMusic({slot}:{slot:HTMLDivElement|null}){
  const [files,queue]=useState<File[]>([]);
  const [index,select]=useState(0);
  const [message,tell]=useState("");
  const input=useRef<HTMLInputElement>(null),player=useRef<HTMLAudioElement>(null);
  const track=files[index];
  useEffect(()=>{
    const el=player.current;
    if(!track||!el)return;
    el.disableRemotePlayback=true;
    const controller=new AbortController();
    const {signal}=controller;
    let url="";
    const prepare=async()=>{
      try{
        const type=mime[track.name.split(".").pop()?.toLowerCase()??""];
        if(!type||!track.size||track.size>limit)throw Error();
        tell("Проверяем аудиодорожку…");
        const clean=await cleanMedia(track,type,signal,limit);
        if(signal.aborted)return;
        url=URL.createObjectURL(clean);
        el.src=url;
        tell("");
        try{await el.play();}catch{if(!signal.aborted)tell("Нажмите воспроизведение, чтобы начать.");}
      }catch{if(!signal.aborted)tell("Не удалось подготовить запись. Выберите аудиофайл до 64 МиБ.");}
    };
    void prepare();
    return ()=>{
      controller.abort();
      el.pause();
      el.removeAttribute("src");
      el.load();
      if(url)URL.revokeObjectURL(url);
    };
  },[track]);
  const close=()=>{queue([]);select(0);tell("");};
  return <>
    {slot&&createPortal(<div className="vh-row lm-select">
      <input type="file" ref={input} hidden multiple accept=".mp3,.ogg,.opus,.wav,.webm" data-local-music
        onChange={event=>{
          const next=Array.from(event.currentTarget.files??[]);
          event.currentTarget.value="";
          if(!next.length)return;
          if(next.length>100){tell("Выберите до 100 треков за один раз.");return;}
          select(0);queue(next);
        }}/>
      <button className="vh-action" onClick={()=>input.current?.click()}><FolderOpen size={16}/>С устройства</button>
      <small>Без сети и публикации · MP3, Ogg, WAV, WebM · до 64 МиБ на запись</small>
      {!track&&message&&<small role="status">{message}</small>}
    </div>,slot)}
    {track&&createPortal(<aside className="lm-deck" aria-label="Музыка с устройства">
      <div><bdi>{index+1} / {files.length} · {track.name}</bdi>
        {files.length>1&&<>
          <button aria-label="Предыдущий трек" disabled={!index} onClick={()=>select(index-1)}><SkipBack size={16}/></button>
          <button aria-label="Следующий трек" disabled={index+1>=files.length} onClick={()=>select(index+1)}><SkipForward size={16}/></button>
        </>}
        <button aria-label="Закрыть локальный плеер" onClick={close}><X size={18}/></button>
      </div>
      {message&&<p role="status">{message}</p>}
      <audio controls controlsList="nodownload noremoteplayback" ref={player}
        onError={e=>{if(e.currentTarget.hasAttribute("src"))tell("Это устройство не поддерживает звук в таком формате.");}}
        onEnded={()=>{if(index+1<files.length)select(index+1);}}/>
    </aside>,document.querySelector(".altnet-shell")??document.body)}
  </>;
}
