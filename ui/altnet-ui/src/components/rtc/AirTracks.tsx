import { prismAvailable } from "../../core/rtc/prismMedia";
import { useEffect, useRef, useState } from "react";
import { airRequest } from "../../core/rtc/contactAir";
import { captureTrack, qualityFPS, receiverFormats, TrackDisplay, trackFormats, type TrackFormat, type TrackSource, type TrackSnapshot, type SpatialMode } from "../../core/rtc/airTrackMedia";

function storedFormat(key:string,fallback:TrackFormat):TrackFormat {
  try {
    const saved=localStorage.getItem(key);
    if(saved && Object.hasOwn(trackFormats,saved)) return saved as TrackFormat;
  } catch { /* Доступ к хранилищу необязателен для звонка. */ }
  return fallback;
}

export default function AirTracks({room,names,connected,camera,device,resume=false,onBusyChange}:{room:string; names:Record<string,string>; connected:boolean; camera:boolean;device:string;resume?:boolean;onBusyChange?:(busy:boolean)=>void}) {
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
  const [actualFormat,setActualFormat]=useState<TrackFormat|null>(null);
  const [error,setError]=useState("");
  const [reconnecting,setReconnecting]=useState<{remainingMs:number;negotiating:boolean}|null>(null);
  const [unknown,setUnknown]=useState(false);
  const [stopping,setStopping]=useState(false);
  const [nativeModes,setNativeModes]=useState<SpatialMode[]|undefined>();
  const connection=useRef(connected);connection.current=connected;
  const consent=useRef<{device:string;resume:boolean}|null>(null);
  const unknownSince=useRef<number|null>(null);
  const local=useRef<ReturnType<typeof captureTrack>|null>(null);
  const mode=(nativeModes??local.current?.modes)?.[level];
  const stage=useRef<HTMLDivElement>(null);
  const labels=useRef(names);
  useEffect(()=>{labels.current=names;},[names]);
  function clearLocal() {
    local.current=null;consent.current=null;unknownSince.current=null;
    setSource(null);setActualFormat(null);setLevel(0);setNativeModes(undefined);
    setReconnecting(null);setUnknown(false);
  }
  function stop() {
    const owned=local.current;
    clearLocal();
    if(!owned)return;
    setStopping(true);
    void owned.stop().catch(()=>setError("Не удалось подтвердить остановку камеры. Проверяем состояние соединения."))
      .finally(()=>setStopping(false));
  }
  useEffect(()=>{
    onBusyChange?.(!!source || stopping);
    return ()=>onBusyChange?.(false);
  },[source,stopping,onBusyChange]);
  useEffect(()=>{
    const permission=consent.current;
    if(permission && (permission.device!==device || (permission.resume && !resume))) {
      stop();setError("Настройки камеры изменились. Для передачи включите её снова.");
    }
  },[device,resume]);
  useEffect(()=>{
    let ended=false, timer=0;
    const displays=new Map<string,TrackDisplay>();
    let supported:TrackFormat[]=[];
    let nativeSeen=false;
    setFormats([]);clearLocal();setError("");
    function remove(who:string) {
      const display=displays.get(who);
      const figure=display?.canvas.parentElement;
      display?.close();figure?.remove();displays.delete(who);
    }
    async function poll(){
      if(ended) return;
      if(document.hidden || (!connection.current && !local.current)) {
        timer=window.setTimeout(()=>void poll(),350);return;
      }
      try {
        const observed=local.current, observedId=observed?.id;
        const [width,,fps]=trackFormats[limit.current];
        const accepted=document.hidden?[]:supported.filter(f=>trackFormats[f][0]<=width && trackFormats[f][2]<=fps);
        const busy=[...displays].filter(([,display])=>display.busy).map(([who])=>who);
        const s=await airRequest<TrackSnapshot>("airTrackPoll",{room,formats:accepted,busy,spatial:true,reserveFeedback:true,prism:prismAvailable()});
        if(ended) return;
        if(!nativeSeen){nativeSeen=true;setFormats(supported);setNative(s.capture??{camera:false,screen:false});}
        if(observedId && observed===local.current && !observed.closed){
          unknownSince.current=null;setUnknown(false);
          const controlled=(s.controlId??s.local?.id)===observedId;
          const waiting=s.reconnecting;
          if(controlled && observed.resumeAllowed && waiting?.id===observedId &&
             Number.isFinite(waiting.remainingMs) && waiting.remainingMs>0 && waiting.remainingMs<=90000) {
            setReconnecting({remainingMs:waiting.remainingMs,negotiating:!!s.local});setActualFormat(null);
          } else if(controlled && s.local){
            setReconnecting(null);
            if(!s.pending){setActualFormat(s.local.format);setLevel(s.level??0);setNativeModes(s.modes);}
          } else {
            stop();if(s.error)setError(s.error);
          }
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
        const owned=local.current;
        if(owned && !owned.closed){
          const since=unknownSince.current??performance.now();unknownSince.current=since;
          if(owned.resumeAllowed && performance.now()-since<90000) {
            // Сохраняем только право отмены. Решение открыть устройство принимает native.
            setUnknown(true);setReconnecting(null);setActualFormat(null);
          } else {stop();setError("Передача остановлена при потере комнаты.");}
        }
      }
      if(!ended) timer=window.setTimeout(()=>void poll(),document.hidden?500:displays.size?32:350);
    }
    const visibility=()=>{if(document.hidden)stop();};
    const pagehide=()=>stop();
    document.addEventListener("visibilitychange",visibility);
    window.addEventListener("pagehide",pagehide);
    void receiverFormats().then(f=>{supported=f;if(!ended)void poll();}).catch(()=>{
      if(!ended)setError("Не удалось проверить поддержку HD-видео.");
    });
    return ()=>{
      ended=true;window.clearTimeout(timer);
      document.removeEventListener("visibilitychange",visibility);window.removeEventListener("pagehide",pagehide);
      const owned=local.current;local.current=null;consent.current=null;
      if(owned)void owned.stop().catch(()=>{});
      for(const who of displays.keys())remove(who);
    };
  },[room]);
  function start(kind:TrackSource) {
    if(local.current || stopping || camera || !connected || document.hidden) return;
    setError("");
    try {
      let owned:ReturnType<typeof captureTrack>;
      owned=captureTrack(room,kind,format,message=>{
        if(local.current===owned){stop();setError(message);}
      },native[kind],device,resume && kind==="camera");
      local.current=owned;consent.current={device,resume:owned.resumeAllowed};
      setReconnecting(null);setUnknown(false);setSource(kind);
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
      {source ? <button type="button" className="min-h-11 rounded-lg border border-current/20 px-3" onClick={stop}>{source==="screen"?"Остановить показ экрана":reconnecting!==null||unknown?"Отменить восстановление HD-камеры":"Выключить HD-камеру"}</button> : <>
        <label>Передача до <select aria-label="Передача до" value={formats.includes(format)?format:""} onChange={e=>{
          const value=e.target.value as TrackFormat;setFormat(value);
          try{localStorage.setItem("altnet.air.video.fast.v1",value);}catch{/* локальное предпочтение */}
        }}>
          {!formats.includes(format)&&<option value="">Выберите режим</option>}
          {formats.map(f=><option key={f} value={f}>{trackFormats[f][1]}p · {trackFormats[f][2]} кадров/с</option>)}
        </select></label>
        <button type="button" disabled={stopping || camera || !connected || !formats.includes(format) || !available("camera")} onClick={()=>start("camera")}>HD-камера</button>
        <button type="button" disabled={stopping || camera || !connected || !formats.includes(format) || !available("screen")} onClick={()=>start("screen")}>Показать экран</button>
      </>}
    </div>}
    {reconnecting!==null && <p role="status" className="mt-3 rounded-lg border border-current/20 p-3 text-sm">{reconnecting.negotiating ? "Восстанавливаем HD-видео для прежних участников." : "HD-камера выключена. Ждём прежних участников, чтобы вернуть видео."} Осталось до {Math.ceil(reconnecting.remainingMs/1000)} с.</p>}
    {unknown && reconnecting===null && <p role="status" className="mt-3 rounded-lg border border-current/20 p-3 text-sm">Проверяем состояние HD-камеры после обрыва. Восстановление можно отменить.</p>}
    {source && !actualFormat && reconnecting===null && !unknown && <small role="status">Согласуем передачу с участниками…</small>}
    {source && actualFormat && actualFormat!==format && <small role="status">Общий режим участников · {trackFormats[actualFormat][1]}p · {trackFormats[actualFormat][2]} кадров/с</small>}
    {source && actualFormat && level>0 && <small role="status">Качество снижено · {mode && mode[1]+"p · "}до {mode?.[2]??Math.min(trackFormats[actualFormat][2],qualityFPS[level])} кадров/с</small>}
    {error&&<p role="alert">{error}</p>}
  </>;
}

