import {useEffect,useRef,useState} from "react";
import {ChevronLeft,ChevronRight,Pause,Play,Volume2,VolumeX} from "lucide-react";
import {catalog} from "../../core/identity/stickerCatalog";
import {melodies,type Asset,type Design,type Draft,type Reel} from "../../core/identity/storySeries";
import {score} from "../../core/identity/storyMusic";
import {accountService} from "../../core/identity/accountService";
import "./series.css";

import {stickerUrl} from "./stickerImages";
import {useUrl} from "./useStoryUrl";
type Move=(change:Partial<Design>)=>void;
export function Frame({slide,file,move,running=false,quiet=false,ready}:{ready?:()=>void;slide:Design;file?:File;move?:Move;running?:boolean;quiet?:boolean}){
  const media=useUrl(file),video=useRef<HTMLVideoElement>(null);
  useEffect(()=>{
    const v=video.current;
    if(v&&running)void v.play().catch(()=>{});
    else v?.pause();
  },[running,media]);
  function drag(item:"text"|"sticker"){
    if(!move)return {};
    return {onPointerDown:(e:React.PointerEvent)=>{e.currentTarget.setPointerCapture(e.pointerId);},
      onPointerMove:(e:React.PointerEvent)=>{
        if(!e.currentTarget.hasPointerCapture(e.pointerId))return;
        const b=e.currentTarget.parentElement!.getBoundingClientRect();
        const pos=(n:number)=>Math.max(0,Math.min(100,Math.round(n*100)));
        const x=pos((e.clientX-b.x)/b.width),y=pos((e.clientY-b.y)/b.height);
        move(item==="sticker"?{x,y}:{tx:x,ty:y});
      }};
  }
  const pos=(x:number,y:number)=>({left:x+"%",top:y+"%",transform:"translate(-"+x+"%,-"+y+"%)"});
  return <div className="reel-frame" data-theme={slide.theme} data-edit={!!move}>
    {media&&(file?.type==="video/webm"?<video ref={video} onLoadedData={ready} onError={ready} src={media} muted={quiet||!!move} controls={!move} playsInline loop disablePictureInPicture/>:<img src={media} onLoad={ready} onError={ready} alt="Фото истории" draggable={false}/>)}
    {slide.sticker&&<img className="reel-stamp" src={stickerUrl(slide.sticker)} alt={catalog[slide.sticker]} draggable={false}
      {...drag("sticker")} style={{...pos(slide.x,slide.y),width:slide.scale+"%"}}/>}
    {slide.text&&<div className="reel-title" dir="auto" {...drag("text")} style={{...pos(slide.tx,slide.ty),fontSize:Math.min(slide.size,slide.text.length>180?5:14)+"cqw"}}>{slide.text}</div>}
  </div>;
}
type Shot={index:number;slide:Design;file?:File};
function Stage({shot,waiting,running,quiet}:{shot:Shot;waiting:boolean;running:boolean;quiet:boolean}){
  // Hold the previous decoded frame until the replacement has loaded. Only
  // two layers may exist, even if the viewer skips several slides in a row.
  const [last,remember]=useState(shot),[out,leave]=useState<Shot>(),[ready,mark]=useState(false);
  if(!waiting&&last.index!==shot.index){
    leave(out&&!ready?out:last);remember(shot);mark(!shot.file);
  }else if(!waiting&&last.file!==shot.file)remember(shot);
  useEffect(()=>{
    if(!out||!ready)return;
    // Loading music can delay the first paint. Start the fallback only once
    // the browser has had a chance to draw the two layers.
    let timer:number|undefined;
    const paint=requestAnimationFrame(()=>{
      timer=window.setTimeout(()=>leave(undefined),window.matchMedia("(prefers-reduced-motion: reduce)").matches?0:1200);
    });
    return ()=>{cancelAnimationFrame(paint);clearTimeout(timer);};
  },[out,ready]);
  const shown=waiting?last:shot;
  return <div className="story-stage">
    <div key={shown.index} className="story-front">
      <Frame slide={shown.slide} file={shown.file} running={running&&!waiting} quiet={quiet||waiting} ready={()=>mark(true)}/>
    </div>
    {out&&out.index!==shown.index&&<div key={out.index} className="story-back" inert aria-hidden="true" data-leave={ready}
      onAnimationEnd={e=>{if(e.target===e.currentTarget&&e.animationName==="pin-leave")leave(undefined);}}>
      <Frame slide={out.slide} file={out.file} quiet/>
    </div>}
  </div>;
}
export function Player({series,load}:{series:Reel|Draft;load?:(a:Asset,s:AbortSignal)=>Promise<File>}){
  const [index,show]=useState(0),[running,run]=useState(false),[quiet,mute]=useState(false),[started,start]=useState(false);
  const [pending,wait]=useState(false),[error,hint]=useState(""),[retry,bump]=useState(0);
  const [loaded,set]=useState<{source:string;file:File}>(),[sound,track]=useState<Blob>();
  const row=series.slides[index],item=row.asset;
  const source=item instanceof File?undefined:item?.id;
  const file=item instanceof File?item:loaded?.source===source?loaded?.file:undefined;
  const audio=useRef<HTMLAudioElement>(null),url=useUrl(sound);
  const music=!!(series.track||series.melody);
  const fetcher=useRef(load);
  useEffect(()=>{fetcher.current=load;},[load]);
  useEffect(()=>{
    if(!started)return;
    const ctl=new AbortController(),s=ctl.signal;
    const lock=accountService.uploadSignal();
    const stop=()=>{ctl.abort();run(false);track(undefined);set(undefined);};
    lock.addEventListener("abort",stop,{once:true,signal:s});
    async function read(){
      hint("");wait(true);
      try{
        let picture:File|undefined;
        if(item&&!(item instanceof File)&&loaded?.source!==item.id){
          picture=await fetcher.current!(item,s);
          s.throwIfAborted();
        }
        if(!sound&&music){
          const t=series.track;
          const source=t instanceof File?t:t?await fetcher.current!(t,s):score(series.melody);
          s.throwIfAborted();track(source);
        }
        if(item&&!(item instanceof File)&&picture)set({source:item.id,file:picture});
      }catch{if(!s.aborted){hint("Кадр или музыка недоступны. Проверьте связь с автором.");run(false);}}
      finally{if(!s.aborted)wait(false);}
    }
    if(lock.aborted)stop();else void read();
    return ()=>ctl.abort();
  },[started,item,series.track,series.melody,music,retry,loaded,sound]);
  const active=running&&!pending&&(!item||!!file);
  useEffect(()=>{
    const a=audio.current;
    if(!a)return;
    a.volume=series.volume/100;
    if(active&&!quiet&&url)void a.play().catch(()=>{if(!a.paused||!a.isConnected)return;hint("Нажмите воспроизведение, чтобы включить музыку.");run(false);});
    else a.pause();
  },[active,url,series.volume,quiet]);
  useEffect(()=>{
    if(!active)return;
    const timer=setTimeout(()=>{if(index+1<series.slides.length)show(index+1);else run(false);},row.seconds*1000);
    return ()=>clearTimeout(timer);
  },[active,index,row.seconds,series.slides.length]);
  useEffect(()=>{
    function hide(){if(document.hidden){run(false);audio.current?.pause();}}
    document.addEventListener("visibilitychange",hide);
    return ()=>document.removeEventListener("visibilitychange",hide);
  },[]);
  function to(n:number){hint("");show(n);start(true);}
  return <section className="reel-player">
    <div className="reel-bars">{series.slides.map((_,i)=><button type="button" aria-label={"Кадр "+(i+1)} key={i} aria-pressed={i===index} onClick={()=>to(i)}/>)}</div>
    <Stage shot={{index,slide:row,file}} waiting={!!item&&!file&&!error} running={active} quiet={quiet}/>
    <div className="reel-controls">
      <button type="button" aria-label="Предыдущий кадр" disabled={!index} onClick={()=>to(index-1)}><ChevronLeft size={17}/></button>
      <button type="button" onClick={()=>{start(true);run(!running);if(error)bump(x=>x+1);}}>{running?<Pause size={15}/>:<Play size={15}/>}{pending?"Загрузка…":running?"Пауза":"Смотреть"} · {index+1}/{series.slides.length}</button>
      {music&&<button type="button" aria-label="Звук серии" aria-pressed={!quiet} onClick={()=>mute(!quiet)}>{quiet?<VolumeX size={16}/>:<Volume2 size={16}/>}</button>}
      <button type="button" aria-label="Следующий кадр" disabled={index+1===series.slides.length} onClick={()=>to(index+1)}><ChevronRight size={17}/></button>
    </div>
    {music&&<small>♫ {series.track?"Свой трек":melodies[series.melody]}</small>}
    {url&&<audio ref={audio} src={url} preload="auto" loop/>}
    {error&&<small role="alert">{error}</small>}
  </section>;
}
