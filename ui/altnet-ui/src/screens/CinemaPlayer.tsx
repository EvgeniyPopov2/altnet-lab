import {createPortal} from "react-dom";
import {useEffect,useRef,useState,type ReactNode} from "react";
import {ChevronDown,ChevronLeft,ChevronRight,Clapperboard,GripHorizontal,Maximize,Minimize,Maximize2,Music2,Pause,Play,Repeat,RotateCcw,Volume2,VolumeX,X} from "lucide-react";
import type {Communities} from "../core/communities/useCommunities";
import {hosted} from "../core/communities/rooms";
import {currentCinema,useMediaEvent} from "./cinemaSession";
import {lease,position,type Screening,type Watching} from "../core/communities/cinema";
import {accountService} from "../core/identity/accountService";
import type {watchMovie} from "../core/sites/movieLibrary";
import AlbumArt from "./AlbumArt";
import {stageHtml} from "../core/sites/stage";
import LocalSiteFrame from "../components/LocalSiteFrame";
import CinemaAudience from "./CinemaAudience";
import type {WatchRequest} from "../core/communities/cinema";
import "./cinema.css";

export type Playing=Awaited<ReturnType<typeof watchMovie>>&{start:number;kind:"film"|"music"|"short";room?:Watching};
type Sample={at:number;rate:number;paused:boolean;muted:boolean;volume:number;waiting:boolean;reason:string};
type Sound={muted:boolean;volume:number};
type Props={
  fade?:number;cover?:string;sound:Sound;onSound:(value:Sound)=>void;
  reel?:boolean;radio?:boolean;wave?:boolean;onPulse?:(remaining:number)=>void;onFault?:()=>void;
  nextShow:(r:WatchRequest)=>void;film:Playing;hub?:Communities;visible:boolean;children:ReactNode;stop:(reason?:string)=>void;
  progress:(s:number)=>void;ended:()=>void;mini:boolean;fold:(v:boolean)=>void;
  next?:()=>void;prev?:()=>void;repeat:boolean;toggle:()=>void;count?:string;upNext?:string;
};
function time(t:number){
  const n=Math.max(0,Math.floor(t));
  return [Math.floor(n/3600)||null,Math.floor(n/60)%60,n%60].filter(v=>v!==null)
    .map((v,i)=>String(v).padStart(i?2:1,"0")).join(":");
}

export default function CinemaPlayer({film,fade,cover,reel,radio,sound,onSound,wave,onPulse,onFault,nextShow,hub,visible,children,stop,progress,ended,mini,fold,next,prev,repeat,toggle,count,upNext}:Props){
  const frame=useRef<HTMLIFrameElement>(null),box=useRef<HTMLElement>(null);
  const swipe=useRef<{x:number;y:number}>(null);
  const lastStep=useRef(0);
  const step=useMediaEvent((direction:number)=>{
    const at=Date.now();
    if(at-lastStep.current<240)return;
    const play=direction>0?next:prev;
    if(play){lastStep.current=at;play();}
  });
  const [full,expand]=useState(false);
  const [overlay,mount]=useState<HTMLDivElement|null>(null);
  const [offset,place]=useState<{left:number;top:number}>();
  const drag=useRef<{x:number;y:number}>(null);
  const [sample,update]=useState<Sample>({at:film.start,paused:true,...sound,rate:1,waiting:false,reason:""});
  const [local,detach]=useState(false),[warning,warn]=useState(false);
  const [ready,setReady]=useState(false);
  const {room,duration}=film;
  const guest=room?.guest;
  const cinema=room&&currentCinema(hub,room);
  const label=hub?.rows.find(r=>r.id===room?.server)?.name;
  const profile=hub?.profile,id=hub?.owner?.id;
  const close=useMediaEvent((reason:string)=>stop(reason));
  const minimize=useMediaEvent(()=>{expand(false);fold(true);});
  const send=(op:string,options:Record<string,unknown>={})=>frame.current?.contentWindow?.postMessage({type:"altnet.stage-control",op,...options},"*");
  const sync=(s:Screening)=>send("sync",{at:position(s,duration),running:s.running,rate:s.rate});
  const togglePlay=useMediaEvent(()=>{
    if(guest)detach(true);
    send(sample.paused?"play":"pause");
  });
  const follow=useMediaEvent(()=>{if(guest&&!local&&cinema?.session===guest.session&&ready)sync(cinema);});
  useEffect(()=>{
    if(!visible)minimize();
  },[visible,minimize]);
  useEffect(()=>{
    const reset=()=>place(undefined);
    const keyboard=(e:KeyboardEvent)=>{
      if(mini||e.defaultPrevented)return;
      if(reel&&!room&&!full&&!e.repeat&&!(e.target instanceof HTMLInputElement)&&["ArrowUp","ArrowDown"].includes(e.key)){
        e.preventDefault();step(e.key==="ArrowDown"?1:-1);return;
      }
      if(e.key==="Escape"){if(full)expand(false);else minimize();}
      if(e.code==="Space"&&!e.repeat&&e.target===document.body){e.preventDefault();togglePlay();}
    };
    window.addEventListener("resize",reset);
    window.addEventListener("keydown",keyboard);
    if(ready)send("compact",{compact:mini});
    return ()=>{window.removeEventListener("resize",reset);window.removeEventListener("keydown",keyboard);};
  },[mini,ready,full,minimize,togglePlay,reel,room,step]);
  useEffect(()=>{
    if(guest&&ready)send("follow",{follow:!local});
  },[guest,ready,local]);
  useEffect(()=>{
    if(!room)return;
    const valid=cinema&&cinema.session===room.session;
    // Только что начатый показ может ещё ждать обновления локального снимка ленты.
    const publishing=!guest&&(hub?.channels.state&&hosted(hub.channels.state,room.tag).seq<room.session);
    const ms=valid?Math.max(0,cinema.stamp+lease-Date.now()):publishing?3500:0;
    const t=window.setTimeout(()=>close("Показ завершён или потеряна связь с ведущим."),ms);
    return ()=>window.clearTimeout(t);
  },[cinema,room,guest,hub?.channels.state,close]);
  useEffect(()=>{
    if(!guest||!cinema||!ready||local)return;
    follow();
    const t=window.setInterval(follow,4500);
    return ()=>window.clearInterval(t);
  },[cinema,guest,ready,local,follow]);
  const publish=useMediaEvent(async()=>{
    if(!profile||!id||!room||guest||!ready||!cinema||room.session!==cinema.session)return;
    const {at,paused,waiting,rate}=sample;
    try{
      await accountService.rooms(profile,id,{op:"edit",tag:room.tag,edit:{op:"clock",session:room.session,
        clock:{ms:Math.round(at*1000),rate,running:!paused&&!waiting}}});
      warn(false);
    }catch{warn(true);}
  });
  const signal=useRef<number|undefined>(undefined);
  useEffect(()=>{
    if(!room||guest)return;
    const interval=window.setInterval(()=>void publish(),18000);
    return ()=>{window.clearInterval(interval);window.clearTimeout(signal.current);};
  },[room,guest,publish]);
  useEffect(()=>{
    function read(event:MessageEvent){
      if(!event.source||event.source!==frame.current?.contentWindow||event.origin!=="null"||
         event.data?.id!==0)return;
      if(event.data.type==="altnet.wave-unavailable"){onFault?.();return;}
      if(event.data.type==="altnet.stage-toggle"){togglePlay();return;}
      if(event.data.type!=="altnet.stage-state")return;
      const {at,paused,muted,volume,waiting,reason,rate}=event.data;
      if(!Number.isFinite(volume)||volume<0||volume>1)return;
      if(!Number.isFinite(at)||at<0||at>duration+.3||![.5,.75,1,1.25,1.5,2].includes(rate)||
        [paused,muted,waiting].some(v=>typeof v!=="boolean")||typeof reason!=="string")return;
      if(reason==="volumechange"||reason==="sound")onSound({volume,muted});
      if(!paused&&!waiting&&at>0&&reason==="timeupdate")onPulse?.(duration-at);
      update({at,paused,muted,volume,waiting,reason,rate});
      if(room&&!guest&&["seeked","pause","playing","waiting","ratechange","ended"].includes(reason)){
        window.clearTimeout(signal.current);
        signal.current=window.setTimeout(()=>void publish(),250);
      }
    }
    window.addEventListener("message",read);
    return ()=>window.removeEventListener("message",read);
  },[duration,room,guest,publish,togglePlay,onPulse,onFault,onSound]);
  const audio=film.kind==="music";
  useEffect(()=>{
    if(audio&&ready)send("fade",{seconds:fade??0});
  },[audio,ready,fade]);
  const controls=(op:string,at?:number)=>{
    if(guest)detach(true);
    send(op,{at});
  };
  const vertical=reel&&!mini&&!room&&!full;
  return createPortal(<div className={"an-theatre"+(vertical?" ds-reel":"")+(mini?" an-mini":"")+(audio?" an-song":"")+(full&&!mini?" an-wide":"")} data-media-mode={mini?"mini":"expanded"}
    onClick={e=>{if(e.target===e.currentTarget&&!mini)minimize();}}>
    <article aria-label="Плеер AltNet" ref={box} className="vh-page cinema-deck" data-video-player={film.cid}
      style={mini&&offset?{...offset,bottom:"auto",right:"auto"}:undefined}>
      <header className="deck-title">
        <span className="deck-grip" aria-hidden="true" onPointerDown={e=>{
          if(!mini||!box.current)return;
          const rect=box.current.getBoundingClientRect();
          drag.current={x:e.clientX-rect.x,y:e.clientY-rect.y};e.currentTarget.setPointerCapture(e.pointerId);
        }} onPointerMove={e=>{
          if(!drag.current||!mini||!box.current||!e.currentTarget.hasPointerCapture(e.pointerId))return;
          const rect=box.current.getBoundingClientRect();
          place({left:Math.max(4,Math.min(innerWidth-rect.width-4,e.clientX-drag.current.x)),
            top:Math.max(4,Math.min(innerHeight-rect.height-4,e.clientY-drag.current.y))});
        }} onLostPointerCapture={()=>drag.current=null}>{mini?<GripHorizontal/>:audio&&cover?<AlbumArt cid={film.cid} cover={cover}/>:audio?<Music2/>:<Clapperboard/>}</span>
        <div><small>{room?(guest?"Вместе · ":"Ведущий · ")+label:radio?"ALT / РАДИО":wave?"ALT / WAVE":audio?"ALT / SOUND":vertical?"ALT / КЛИПЫ":"ALT / КИНО"}</small>
          <strong dir="auto" title={film.title}>{film.title}</strong></div>
        <button aria-label={mini?"Развернуть плеер":"Свернуть плеер"} onClick={()=>mini?fold(false):minimize()}>{mini?<Maximize2/>:<ChevronDown/>}</button>
        <button data-video-close aria-label={room&&!guest?"Завершить показ":"Закрыть плеер"} onClick={()=>stop()}><X/></button>
      </header>
      <div className={room?"cinema-stage":"cinema-standalone"}>
      <LocalSiteFrame html={stageHtml} paths={["index.html"]} fragment="" assetCount={1} loadMedia={film.loadMedia}
        title={film.title} frameRef={frame} className="vh-frame" autoplay onEnded={ended}
        movie={{start:film.start,duration,progress,ready:()=>{
          // Сообщения доставляются по порядку, между установкой позиции и стартом.
          if(audio&&fade)send("fade",{seconds:fade});
          if(sound.volume!==1)send("volume",{volume:sound.volume});
          if(sound.muted!==(sound.volume===0))send("mute");
          setReady(true);
        }}}/>
      {vertical&&<button type="button" className="ds-gesture" aria-label="Клип · пауза или воспроизведение" title="Листайте вверх и вниз или нажимайте стрелки"
        onPointerDown={e=>{swipe.current={x:e.clientX,y:e.clientY};e.currentTarget.setPointerCapture(e.pointerId);}}
        onPointerCancel={()=>{swipe.current=null;}}
        onPointerUp={e=>{
          const start=swipe.current;swipe.current=null;
          if(!start)return;
          const dy=start.y-e.clientY,dx=start.x-e.clientX;
          if(Math.abs(dy)>=42&&Math.abs(dy)>Math.abs(dx))step(dy);
          else if(Math.abs(dy)+Math.abs(dx)<12)togglePlay();
        }}
        onClick={e=>{if(!e.detail)togglePlay();}}
        onWheel={e=>{if(!e.ctrlKey&&Math.abs(e.deltaY)>22)step(e.deltaY);}}/>}
      {room&&<div ref={mount} className="hall-sparks" aria-hidden="true"/>}
      </div>
      <div className="deck-meter">
        <span>{time(sample.at)}</span><input type="range" min={0} max={Math.max(.05,duration-.05)} step={.05} value={Math.min(sample.at,duration-.05)}
          aria-label="Позиция воспроизведения" onChange={e=>controls("seek",Number(e.target.value))}/><span>{time(duration)}</span>
      </div>
      <div className="deck-buttons">
        {count&&<button aria-label="Назад" disabled={!prev} onClick={prev}><ChevronLeft/></button>}
        <button className="deck-main" aria-label={sample.paused?"Воспроизвести":"Пауза"} onClick={togglePlay}>
          {sample.paused?<Play fill="currentColor"/>:<Pause fill="currentColor"/>}</button>
        {count&&<button aria-label="Дальше" disabled={!next} onClick={next}><ChevronRight/></button>}
        {count&&!wave&&!radio&&<button aria-label="Повтор списка" aria-pressed={repeat} onClick={toggle}><Repeat/></button>}
        <button aria-label={sample.muted?"Включить звук":"Выключить звук"} onClick={()=>send("mute")}>{sample.muted?<VolumeX/>:<Volume2/>}</button>
        {!mini&&<input className="deck-volume" type="range" min={0} max={1} step={.02} aria-label="Громкость"
          value={sample.muted?0:sample.volume} onChange={e=>send("volume",{volume:Number(e.target.value)})}/>}
        {guest&&<button className="deck-sync" title="Вернуться к позиции ведущего" onClick={()=>{detach(false);if(cinema)sync(cinema);}}><RotateCcw/>{local?"К эфиру":"Синхр."}</button>}
        <small>{sample.waiting?"Загрузка…":count??(audio?"Opus":film.levels.at(-1)+"p")}</small>
        {!mini&&!audio&&<button aria-label={full?"Выйти из полноэкранного режима":"На весь экран"}
          onClick={()=>expand(!full)}>{full?<Minimize/>:<Maximize/>}</button>}
      </div>
      {warning&&<small role="alert">Не удалось обновить показ. Повторяем…</small>}
      <div className="deck-extra" hidden={mini}>
        {room&&<small>{guest?local?"Личная пауза или перемотка. Нажмите «К эфиру», чтобы вернуться.":"Следуем за ведущим. Качество и громкость выбираете вы.":"Вы управляете показом. Закрытие завершит сеанс для канала."}</small>}
        {upNext&&<small>Дальше · {upNext}</small>}
        {film.start>0&&!room&&<button className="vh-action" onClick={()=>controls("seek",0)}>С начала</button>}
        {children}
      </div>
    </article>
    {room&&hub&&cinema?.audience&&room.session===cinema.session&&<CinemaAudience
      key={room.session} overlay={overlay} room={room} hub={hub} audience={cinema.audience} mini={mini} nextShow={nextShow}/>}
  </div>,document.querySelector(".altnet-shell")??document.body);
}
