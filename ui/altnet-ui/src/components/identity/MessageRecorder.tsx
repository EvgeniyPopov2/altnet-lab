import {useEffect,useRef,useState} from "react";
import {Mic,Video,Square} from "lucide-react";
import {accountService,type Profile} from "../../core/identity/accountService";

// Chromium records Opus in WebM. The protected music import accepts Ogg or PCM.
// Convert locally instead of treating an audio-only WebM as a video with a missing track.
async function audioFile(raw:Blob){
  if(raw.type.startsWith("audio/ogg"))return new File([raw],"voice.ogg",{type:"audio/ogg",lastModified:0});
  const context=new AudioContext({sampleRate:48000});
  try{
    const audio=await context.decodeAudioData(await raw.arrayBuffer());
    if(!audio.length||audio.duration>65)throw Error();
    const out=new ArrayBuffer(44+audio.length*2),data=new DataView(out);
    const word=(offset:number,n:number)=>data.setUint32(offset,n,true);
    const tag=(i:number,s:string)=>new Uint8Array(out,i,s.length).set(new TextEncoder().encode(s));
    tag(0,"RIFF");word(4,out.byteLength-8);tag(8,"WAVEfmt ");word(16,16);
    data.setUint16(20,1,true);data.setUint16(22,1,true);word(24,audio.sampleRate);word(28,audio.sampleRate*2);
    data.setUint16(32,2,true);data.setUint16(34,16,true);tag(36,"data");word(40,out.byteLength-44);
    const pcm=audio.getChannelData(0);
    for(let i=0;i<pcm.length;i++)data.setInt16(44+2*i,Math.max(-1,Math.min(1,pcm[i]))*32767,true);
    return new File([out],"voice.wav",{type:"audio/wav",lastModified:0});
  }finally{await context.close();}
}

export default function MessageRecorder({profile,busy,pick}:{profile:Profile;busy:boolean;pick:(f:File,caption:string)=>void}){
  const [phase,setPhase]=useState(""),[notice,hint]=useState(""),[review,preview]=useState<{url:string;file:File;video:boolean}>();
  const current=useRef<AbortController|null>(null),rec=useRef<MediaRecorder|null>(null);
  useEffect(()=>()=>{current.current?.abort();},[]);
  useEffect(()=>()=>{if(review)URL.revokeObjectURL(review.url);},[review]);
  function cancel(){
    current.current?.abort();current.current=null;rec.current=null;preview(undefined);setPhase("");
  }
  async function record(video:boolean){
    if(current.current||busy||video&&profile!=="fast")return;
    if(!navigator.mediaDevices?.getUserMedia||typeof MediaRecorder==="undefined"){
      hint("В этом клиенте нет записи с устройства. Можно прикрепить готовый файл.");return;
    }
    const ctl=new AbortController(),{signal}=ctl;
    current.current=ctl;
    hint("");setPhase("Запрос доступа");
    try{
      const lock=accountService.uploadSignal();
      lock.throwIfAborted();lock.addEventListener("abort",cancel,{once:true,signal});
      const type=(video?["video/webm;codecs=vp8,opus","video/webm"]:["audio/ogg;codecs=opus","audio/webm;codecs=opus"]).find(t=>MediaRecorder.isTypeSupported(t));
      if(!type)throw Error();
      const stream=await navigator.mediaDevices.getUserMedia({
        audio:{channelCount:1,noiseSuppression:true,echoCancellation:true},
        video:video?{width:{ideal:480},height:{ideal:480},frameRate:{ideal:24,max:30},facingMode:"user"}:false});
      const release=()=>stream.getTracks().forEach(t=>t.stop());
      if(signal.aborted){release();return;}
      signal.addEventListener("abort",release,{once:true});
      const recorder=new MediaRecorder(stream,{mimeType:type,audioBitsPerSecond:64000,...(video?{videoBitsPerSecond:900000}:{})});
      rec.current=recorder;
      const parts:Blob[]=[];
      let size=0;
      const error=()=>{if(!signal.aborted){cancel();hint("Не удалось записать сообщение. Проверьте разрешения.");}};
      const stop=()=>{if(recorder.state==="recording")recorder.stop();};
      const end=window.setTimeout(stop,60000);
      signal.addEventListener("abort",()=>{window.clearTimeout(end);stop();},{once:true});
      recorder.onerror=error;
      recorder.ondataavailable=({data})=>{
        if(signal.aborted)return;
        size+=data.size;
        if(size>12*1024*1024){error();return;}
        if(data.size)parts.push(data);
      };
      recorder.onstop=async()=>{
        window.clearTimeout(end);release();
        if(signal.aborted)return;
        setPhase("Подготовка");
        try{
          if(!size)throw Error();
          const raw=new Blob(parts,{type:type.split(";")[0]});
          const file=video?new File([raw],"circle.webm",{type:"video/webm",lastModified:0}):await audioFile(raw);
          if(signal.aborted)return;
          preview({file,video,url:URL.createObjectURL(file)});setPhase("");
        }catch{error();}
      };
      recorder.start(500);setPhase(video?"Камера и микрофон":"Микрофон");
    }catch{if(!signal.aborted){cancel();hint("Запись недоступна. Проверьте разрешения устройства.");}}
  }
  return <div className="dm-record">
    {!phase&&!review&&<>
      <button type="button" disabled={busy} onClick={()=>void record(false)}><Mic size={16}/> Голосовое</button>
      {profile==="fast"&&<button type="button" disabled={busy} onClick={()=>void record(true)}><Video size={16}/> Кружок</button>}
    </>}
    {phase&&<span role="status">{phase} · до 60 с</span>}
    {phase&&rec.current?.state==="recording"&&<button type="button" onClick={()=>rec.current?.stop()}><Square size={14}/> Стоп</button>}
    {review&&<>
      {review.video?<video src={review.url} controls playsInline/>:<audio src={review.url} controls/>}
      <button type="button" disabled={busy} onClick={()=>{pick(review.file,review.video?"Кружок":"Голосовое сообщение");cancel();}}>Прикрепить запись</button>
    </>}
    {(phase||review)&&<button type="button" onClick={cancel}>Отменить</button>}
    {notice&&<small role="status">{notice}</small>}
  </div>;
}
