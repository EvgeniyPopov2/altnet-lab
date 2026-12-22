import {useEffect,useRef,useState} from "react";
import {Mic,Video,Square} from "lucide-react";
import {accountService,type Profile} from "../../core/identity/accountService";

import {workspaceRecords} from "../../core/nativeWorkspaceRecords";
import MessagePlayer from "./MessagePlayer";
import {clock,type MediaKind} from "../../core/identity/messageMedia";

function Camera({stream}:{stream:MediaStream}){
  const element=useRef<HTMLVideoElement>(null);
  useEffect(()=>{
    const video=element.current!;
    video.srcObject=stream;
    return ()=>{video.srcObject=null;};
  },[stream]);
  return <video className="dm-self" ref={element} muted autoPlay playsInline aria-label="Предпросмотр камеры"/>;
}

export default function MessageRecorder({profile,busy,pick,videoOnly=false}:{videoOnly?:boolean;profile:Profile;busy:boolean;pick:(f:File,caption:string,kind:MediaKind)=>void}){
  const [phase,setPhase]=useState(""),[notice,hint]=useState(""),[review,preview]=useState<{url:string;file:File;video:boolean}>();
  const [camera,live]=useState<MediaStream>(),[seconds,tick]=useState(0);
  const stopNative=useRef<null|(()=>void)>(null);
  const current=useRef<AbortController|null>(null),rec=useRef<MediaRecorder|null>(null);
  useEffect(()=>{
    function hide(){if(document.hidden&&(stopNative.current||rec.current?.state==="recording"))cancel();}
    document.addEventListener("visibilitychange",hide);
    return ()=>{current.current?.abort();document.removeEventListener("visibilitychange",hide);};
  },[]);
  useEffect(()=>()=>{if(review)URL.revokeObjectURL(review.url);},[review]);
  function cancel(){
    current.current?.abort();current.current=null;rec.current=null;stopNative.current=null;preview(undefined);setPhase("");live(undefined);tick(0);
  }
  async function record(video:boolean){
    if(current.current||busy||video&&profile!=="fast")return;
    const native=workspaceRecords();
    if(!native?.linuxSites&&(!navigator.mediaDevices?.getUserMedia||typeof MediaRecorder==="undefined")){
      hint("В этом клиенте нет записи с устройства. Можно прикрепить готовый файл.");return;
    }
    const ctl=new AbortController(),{signal}=ctl;
    current.current=ctl;
    hint("");setPhase("Запрос доступа");
    try{
      const lock=accountService.uploadSignal();
      lock.throwIfAborted();lock.addEventListener("abort",cancel,{once:true,signal});
      // В защищённом окне Gecko захват недоступен сайтам. Обращаемся
      // синхронно из нажатия кнопки, разрешение действует на одну запись.
      if(native?.linuxSites){
        const key=video?"circle":"voice";
        const request=(op:"start"|"stop"|"read"|"cancel")=>native.batch("message-capture",[{op,key,value:profile}]);
        const abort=()=>{void request("cancel").catch(()=>{});};
        signal.addEventListener("abort",abort,{once:true});
        const [accepted]=await request("start");
        if(signal.aborted)return;
        if(!accepted||document.hidden){cancel();return;}
        const at=performance.now();
        const timer=window.setInterval(()=>tick(Math.min(60,(performance.now()-at)/1000)),250);
        stopNative.current=()=>{
          stopNative.current=null;
          setPhase("Подготовка");
          void request("stop").catch(()=>{if(!signal.aborted)cancel();});
        };
        setPhase(video?"Камера и микрофон":"Микрофон");
        try{
          const [data]=await request("read");
          signal.throwIfAborted();
          if(!(data instanceof ArrayBuffer)||!data.byteLength||data.byteLength>10*1024*1024)throw Error();
          const file=new File([data],video?"circle.webm":"voice.ogg",{type:video?"video/webm":"audio/ogg",lastModified:0});
          signal.removeEventListener("abort",abort);
          preview({file,video,url:URL.createObjectURL(file)});setPhase("");
        }finally{
          clearInterval(timer);
          if(!signal.aborted)stopNative.current=null;
        }
        return;
      }
      const type=(video?["video/webm;codecs=vp8,opus","video/webm"]:["audio/ogg;codecs=opus","audio/webm;codecs=opus"]).find(t=>MediaRecorder.isTypeSupported(t));
      if(!type)throw Error();
      const stream=await navigator.mediaDevices.getUserMedia({
        audio:{channelCount:1,noiseSuppression:true,echoCancellation:true},
        video:video?{width:{ideal:480},height:{ideal:480},frameRate:{ideal:24,max:30},facingMode:"user"}:false});
      const release=()=>stream.getTracks().forEach(t=>t.stop());
      if(signal.aborted||document.hidden){release();if(!signal.aborted)cancel();return;}
      signal.addEventListener("abort",release,{once:true});
      const recorder=new MediaRecorder(stream,{mimeType:type,audioBitsPerSecond:64000,...(video?{videoBitsPerSecond:900000}:{})});
      rec.current=recorder;
      const parts:Blob[]=[];
      let size=0;
      const error=()=>{if(!signal.aborted){cancel();hint("Не удалось записать сообщение. Проверьте разрешения.");}};
      const stop=()=>{if(recorder.state==="recording")recorder.stop();};
      const at=performance.now();
      const elapsed=window.setInterval(()=>tick(Math.min(60,(performance.now()-at)/1000)),250);
      const end=window.setTimeout(stop,60000);
      signal.addEventListener("abort",()=>{window.clearTimeout(end);clearInterval(elapsed);stop();},{once:true});
      recorder.onerror=error;
      recorder.ondataavailable=({data})=>{
        if(signal.aborted)return;
        size+=data.size;
        if(size>10*1024*1024){error();return;}
        if(data.size)parts.push(data);
      };
      recorder.onstop=async()=>{
        window.clearTimeout(end);clearInterval(elapsed);release();
        if(signal.aborted)return;
        live(undefined);setPhase("Подготовка");
        try{
          if(!size)throw Error();
          const raw=new Blob(parts,{type:type.split(";")[0]});
          const file=new File([raw],video?"circle.webm":raw.type==="audio/ogg"?"voice.ogg":"voice.webm",{type:raw.type,lastModified:0});
          if(signal.aborted)return;
          preview({file,video,url:URL.createObjectURL(file)});setPhase("");
        }catch{error();}
      };
      recorder.start(500);if(video)live(stream);setPhase(video?"Камера и микрофон":"Микрофон");
    }catch{if(!signal.aborted){cancel();hint("Запись недоступна. Проверьте микрофон, камеру и разрешения устройства.");}}
  }
  return <div className="dm-record">
    {!phase&&!review&&<>
      {!videoOnly&&<button type="button" disabled={busy} onClick={()=>void record(false)}><Mic size={16}/> Голосовое</button>}
      {profile==="fast"&&<button type="button" disabled={busy} onClick={()=>void record(true)}><Video size={16}/> {videoOnly?"Записать видео":"Кружок"}</button>}
    </>}
    {camera&&<Camera stream={camera}/>}
    {phase&&<span role="status" className="dm-timer">{phase} · {clock(seconds)} / 1:00</span>}
    {phase&&(stopNative.current||rec.current?.state==="recording")&&<button type="button" onClick={()=>stopNative.current?stopNative.current():rec.current?.stop()}><Square size={14}/> Стоп</button>}
    {review&&<>
      <MessagePlayer kind={review.video?"circle":"voice"} url={review.url} file={review.file}/>
      <button type="button" disabled={busy} onClick={()=>{pick(review.file,review.video?"Кружок":"Голосовое сообщение",review.video?"circle":"voice");cancel();}}>Прикрепить запись</button>
    </>}
    {(phase||review)&&<button type="button" onClick={cancel}>Отменить</button>}
    {notice&&<small role="status">{notice}</small>}
  </div>;
}
