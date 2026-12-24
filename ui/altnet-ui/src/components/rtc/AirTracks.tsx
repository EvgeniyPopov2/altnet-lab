import { useCallback, useEffect, useRef, useState } from "react";
import { airRequest } from "../../core/rtc/contactAir";
import { captureTrack, qualityFPS, receiverFormats, TrackDisplay, trackFormats, type TrackFormat, type TrackSource, type TrackSnapshot } from "../../core/rtc/airTrackMedia";

const reasons:Record<string,string>={
  latency:"Долгий отклик", speed:"Мало запаса скорости", receiver:"Собеседник не успевает принимать видео",
  delivery:"Кадры приходят с задержкой", voice:"Защищаем звук от пауз", queue:"Кадры ждут отправки",
  credit:"Ждём подтверждения доставки", device:"Высокая нагрузка на устройство", recover:"Восстанавливаем качество"
};

function storedFormat(key:string,fallback:TrackFormat):TrackFormat {
  try {
    const saved=localStorage.getItem(key);
    if(saved && Object.hasOwn(trackFormats,saved)) return saved as TrackFormat;
  } catch { /* Доступ к хранилищу необязателен для звонка. */ }
  return fallback;
}

export default function AirTracks({room,names,connected,camera,device,onCapture}:{room:string; names:Record<string,string>; connected:boolean; camera:boolean;device:string;onCapture?:(active:boolean)=>void}) {
  const [format,setFormat]=useState<TrackFormat>(()=>storedFormat("altnet.air.video.fast.v1","720p30"));
  const [receiveLimit,setReceiveLimit]=useState<TrackFormat>(()=>storedFormat("altnet.air.receive.fast.v1","1080p60"));
  const limit=useRef(receiveLimit);
  const [formats,setFormats]=useState<TrackFormat[]>([]);
  const [native,setNative]=useState({camera:false,screen:false});
  function available(kind:TrackSource){
    return native[kind] || (typeof VideoEncoder==="function" && typeof navigator.mediaDevices?.[kind==="screen"?"getDisplayMedia":"getUserMedia"]==="function");
  }
  const [source,setSource]=useState<TrackSource|null>(null);
  const [level,setLevel]=useState(0);
  const [reason,setReason]=useState("");
  const [actualFormat,setActualFormat]=useState<TrackFormat|null>(null);
  const [error,setError]=useState("");
  const local=useRef<ReturnType<typeof captureTrack>|null>(null);
  const mode=local.current?.modes?.[level];
  const stage=useRef<HTMLDivElement>(null);
  const labels=useRef(names);
  useEffect(()=>{labels.current=names;},[names]);
  const stop=useCallback(()=>{local.current?.stop();local.current=null;setSource(null);onCapture?.(false);setActualFormat(null);setLevel(0);},[onCapture]);
  useEffect(()=>{
    let ended=false, timer=0;
    const displays=new Map<string,TrackDisplay>();
    let supported:TrackFormat[]=[];
    let nativeSeen=false;
    setFormats([]);setSource(null);setError("");
    function remove(who:string) {
      const display=displays.get(who);
      const figure=display?.canvas.parentElement;
      display?.close();figure?.remove();displays.delete(who);
    }
    async function poll(){
      if(ended) return;
      try {
        const observed=local.current, observedId=observed?.id;
        const [width,,fps]=trackFormats[limit.current];
        const accepted=document.hidden?[]:supported.filter(f=>trackFormats[f][0]<=width && trackFormats[f][2]<=fps);
        const busy=[...displays].filter(([,display])=>display.busy).map(([who])=>who);
        const s=await airRequest<TrackSnapshot>("airTrackPoll",{room,formats:accepted,busy,spatial:true,reserveFeedback:true});
        if(ended) return;
        if(!nativeSeen){nativeSeen=true;setFormats(supported);setNative(s.capture??{camera:false,screen:false});}
        if(observedId && observed===local.current && s.local?.id===observedId && !s.pending) {setActualFormat(s.local.format);setLevel(s.level??0);setReason(s.qualityReason??"");}
        if(observedId && observed===local.current && s.local?.id!==observedId){
          stop();if(s.error)setError(s.error);
        }
        for(const who of displays.keys()) if(!s.tracks[who]) remove(who);
        for(const [who,{track,frames}] of Object.entries(s.tracks)){
          let display=displays.get(who);
          if(display && display.info.id!==track.id){remove(who);display=undefined;}
          if(!display && stage.current){
            const figure=document.createElement("figure"), label=document.createElement("figcaption");
            const prefix=(labels.current[who] ?? "Участник")+" · "+(track.source==="screen"?"Экран":"Камера")+" · ";
            label.textContent=prefix+track.format;
            display=new TrackDisplay(track,()=>{remove(who);setError("Декодер ждёт следующий опорный кадр.");},
              height=>{label.textContent=prefix+height+"p";});
            figure.append(display.canvas,label);stage.current.append(figure);displays.set(who,display);
          }
          display?.append(frames);
        }
      } catch{
        if(ended)return;
        for(const who of displays.keys())remove(who);
        if(local.current){stop();setError("Передача остановлена при потере комнаты.");}
        if(!nativeSeen) return; // Прежняя сборка поддерживает обычную камеру.
      }
      if(!ended) timer=window.setTimeout(()=>void poll(),document.hidden?500:displays.size?32:350);
    }
    if(connected) void receiverFormats().then(f=>{supported=f;if(!ended)void poll();});
    return ()=>{ended=true;window.clearTimeout(timer);local.current?.stop();local.current=null;onCapture?.(false);for(const who of displays.keys())remove(who);};
  },[room,connected,onCapture,stop]);
  function start(kind:TrackSource) {
    if(local.current || camera || !connected) return;
    setError("");
    try {
      const capture=captureTrack(room,kind,format,message=>{
        if(local.current!==capture)return;
        local.current=null;setSource(null);onCapture?.(false);setError(message);
      },native[kind],device);
      local.current=capture;
      setSource(kind);onCapture?.(true);
    } catch(e){setError(e instanceof Error?e.message:"Источник недоступен.");}
  }
  return <>
    <div ref={stage} data-air-level={source && actualFormat ? level : undefined} className="air-cameras air-track-stage"/>
    {formats.length>0 && <div className="air-media-tools">
      <label>Приём HD до <select aria-label="Приём HD до" value={receiveLimit} onChange={e=>{
        const value=e.target.value as TrackFormat;limit.current=value;setReceiveLimit(value);
        try{localStorage.setItem("altnet.air.receive.fast.v1",value);}catch{/* Локальное предпочтение */}
      }}>
        {(Object.keys(trackFormats) as TrackFormat[]).map(f=><option key={f} value={f}>{trackFormats[f][1]}p · {trackFormats[f][2]} кадров/с</option>)}
      </select></label>
      {source ? <button type="button" onClick={stop}>{source==="screen"?"Остановить показ экрана":"Выключить HD-камеру"}</button> : <>
        <label>Передача до <select aria-label="Передача до" value={formats.includes(format)?format:""} onChange={e=>{
          const value=e.target.value as TrackFormat;setFormat(value);
          try{localStorage.setItem("altnet.air.video.fast.v1",value);}catch{/* локальное предпочтение */}
        }}>
          {!formats.includes(format)&&<option value="">Выберите режим</option>}
          {formats.map(f=><option key={f} value={f}>{trackFormats[f][1]}p · {trackFormats[f][2]} кадров/с</option>)}
        </select></label>
        <button type="button" disabled={!connected || camera || !formats.includes(format) || !available("camera")} onClick={()=>start("camera")}>HD-камера</button>
        <button type="button" disabled={!connected || camera || !formats.includes(format) || !available("screen")} onClick={()=>start("screen")}>Показать экран</button>
      </>}
    </div>}
    {source && !actualFormat && <small role="status">Согласуем передачу с участниками…</small>}
    {source && actualFormat && actualFormat!==format && <small role="status">Общий режим участников · {trackFormats[actualFormat][1]}p · {trackFormats[actualFormat][2]} кадров/с</small>}
    {source && actualFormat && level>0 && <small role="status">{reasons[reason]??"Качество снижено"} · {mode && mode[1]+"p · "}до {mode?.[2]??Math.min(trackFormats[actualFormat][2],qualityFPS[level])} кадров/с</small>}
    {error&&<p role="alert">{error}</p>}
  </>;
}

