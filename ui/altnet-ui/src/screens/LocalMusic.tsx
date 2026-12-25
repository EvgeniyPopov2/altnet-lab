import {useEffect,useLayoutEffect,useRef,useState} from "react";
import {createPortal} from "react-dom";
import {ChevronDown,ChevronUp,FolderOpen,Pause,Play,SkipBack,SkipForward,X} from "lucide-react";
import {genres} from "../core/communities/waveList";
import {genreOf} from "../core/communities/subscriptions";
import {cleanMedia} from "../core/security/mediaCdr";

const mime:Record<string,string>={mp3:"audio/mpeg",wav:"audio/wav",ogg:"audio/ogg",opus:"audio/ogg",webm:"audio/webm"};
const limit=64*1024**2;
// Только очередь сеанса. Исходники и имена не попадают в карточку, историю или сетевой плеер.
export default function LocalMusic({slot,suspended}:{slot:HTMLDivElement|null;suspended:boolean}){
  const [road,continuous]=useState(false);
  const roadRef=useRef(false);
  const attempts=useRef(0);
  const [library,queue]=useState<File[]>([]);
  const [genre,choose]=useState("");
  const found=new Set(library.map(f=>genreOf(f.name)));
  const choices=Object.entries(genres).filter(([id])=>found.has(id));
  const files=genre?library.filter(f=>genreOf(f.name)===genre):library;
  const [index,select]=useState(0);
  const [message,tell]=useState("");
  const input=useRef<HTMLInputElement>(null),player=useRef<HTMLAudioElement>(null);
  const [skipped,skip]=useState(0);
  const [compact,fold]=useState(false),[paused,pause]=useState(true);
  const direction=useRef(1);
  function move(step:1|-1){
    direction.current=step;
    skip(0);attempts.current=0;
    select((index+step+files.length)%files.length);
  }
  useLayoutEffect(()=>{
    // Оставляем очередь на месте, но не возобновляем звук поверх фильма.
    if(suspended)player.current?.pause();
  },[suspended]);
  const track=files[index];
  useEffect(()=>{
    const el=player.current;
    if(!track||!el)return;
    el.disableRemotePlayback=true;
    const controller=new AbortController();
    const {signal}=controller;
    let url="";
    let failed=false;
    const unreadable=(reason:string)=>{
      if(signal.aborted||failed)return;
      failed=true;
      const next=index+direction.current;
      if(++attempts.current>=files.length||!roadRef.current&&(next<0||next>=files.length)){tell(reason);return;}
      skip(n=>n+1);
      select((next+files.length)%files.length);
    };
    const decoderError=()=>{
      if(url&&el.getAttribute("src")===url&&el.error)unreadable("Это устройство не поддерживает звук в таком формате.");
    };
    el.addEventListener("error",decoderError);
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
        if(!el.closest("[hidden]")){
          try{await el.play();}catch{if(!signal.aborted&&!failed)tell("Нажмите воспроизведение, чтобы начать.");}
        }
      }catch{unreadable("Не удалось подготовить запись. Выберите аудиофайл до 64 МиБ.");}
    };
    void prepare();
    return ()=>{
      controller.abort();
      el.removeEventListener("error",decoderError);
      el.pause();
      el.removeAttribute("src");
      el.load();
      if(url)URL.revokeObjectURL(url);
    };
  },[track,files.length,index]);
  function reset(){
    direction.current=1;attempts.current=0;select(0);skip(0);fold(false);pause(true);tell("");
  }
  const close=()=>{queue([]);choose("");reset();};
  return <>
    {slot&&createPortal(<div className="vh-row lm-select">
      <input type="file" ref={input} hidden multiple accept=".mp3,.ogg,.opus,.wav,.webm" data-local-music
        onChange={event=>{
          const next=Array.from(event.currentTarget.files??[]);
          event.currentTarget.value="";
          if(!next.length)return;
          if(next.length>100){tell("Выберите до 100 треков за один раз.");return;}
          reset();choose("");queue(next);
        }}/>
      <button className="vh-action" onClick={()=>input.current?.click()}><FolderOpen size={16}/>С устройства</button>
      <label className="aw-road"><input type="checkbox" checked={road} onChange={e=>{roadRef.current=e.target.checked;continuous(e.target.checked);}}/>В дороге · повтор очереди</label>
      {!!choices.length&&<label className="aw-road">Жанр с устройства
        <select value={genre} onChange={e=>{reset();choose(e.target.value);}}>
          <option value="">Все записи</option>
          {choices.map(([id,label])=><option key={id} value={id}>{label}</option>)}
        </select>
      </label>}
      <small>Без сети и публикации · MP3, Ogg, WAV, WebM · до 64 МиБ на запись</small>
      {!!library.length&&<small>Жанр берём из имени файла, например «#рок Восход.mp3».</small>}
      {!track&&message&&<small role="status">{message}</small>}
    </div>,slot)}
    {track&&createPortal(<aside className="lm-deck" hidden={suspended} aria-label="Музыка с устройства">
      <div><bdi>{index+1} / {files.length} · {track.name}</bdi>
        {compact&&<button aria-label={paused?"Продолжить музыку":"Приостановить музыку"} onClick={()=>{
          const el=player.current;
          if(!el?.hasAttribute("src")){fold(false);return;}
          if(!el.paused)el.pause();
          else void el.play().catch(()=>fold(false));
        }}>{paused?<Play size={16}/>:<Pause size={16}/>}</button>}
        {!compact&&files.length>1&&<>
          <button aria-label="Предыдущий трек" disabled={!road&&!index} onClick={()=>move(-1)}><SkipBack size={16}/></button>
          <button aria-label="Следующий трек" disabled={!road&&index+1>=files.length} onClick={()=>move(1)}><SkipForward size={16}/></button>
        </>}
        <button aria-label={compact?"Развернуть плеер":"Свернуть плеер"} aria-expanded={!compact} onClick={()=>fold(!compact)}>
          {compact?<ChevronUp size={18}/>:<ChevronDown size={18}/>}
        </button>
        <button aria-label="Закрыть локальный плеер" onClick={close}><X size={18}/></button>
      </div>
      {skipped>0&&!compact&&<p role="status">Пропущено недоступных записей · {skipped}</p>}
      {message&&<p role="status">{message}</p>}
      <audio hidden={compact} controls controlsList="nodownload noremoteplayback" ref={player}
        onPlaying={()=>{pause(false);tell("");}} onPause={()=>pause(true)}
        loop={road&&files.length===1}
        onEnded={()=>{if(road||index+1<files.length)move(1);}}/>
    </aside>,document.querySelector(".altnet-shell")??document.body)}
  </>;
}
