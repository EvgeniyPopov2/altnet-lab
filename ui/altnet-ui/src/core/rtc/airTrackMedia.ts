import { PrismReader, prismAvailable } from "./prismMedia";
import { airRequest } from "./contactAir";

export const trackFormats = {
  "720p30": [1280,720,30], "720p60": [1280,720,60],
  "1080p30": [1920,1080,30], "1080p60": [1920,1080,60],
} as const;
export type TrackFormat = keyof typeof trackFormats;
export type TrackSource = "camera" | "screen";
export type SpatialMode = readonly [number,number,number,number];
export type TrackInfo = {v:1|2|3; id:string; source:TrackSource; format:TrackFormat; codec:"vp8"|"altnet-prism-1"};
export type Packet = {ms:number; data:string};
export type TrackBatch = {track:TrackInfo; frames:Packet[]};
export type NativeCapture = {camera:boolean;screen:boolean};
export const qualityFPS = [60,20,10,4,1] as const;
export type TrackSnapshot = {pending?:boolean;level?:number; local:TrackInfo|null; tracks:Record<string,TrackBatch>; error:string; capture?:NativeCapture;
  controlId?:string|null; reconnecting?:{id:string;remainingMs:number}|null; modes?:SpatialMode[]};
const maxFrame = 96 * 1024;
const byteBudget = 192 * 1024;

function encodeConfig(format:TrackFormat): VideoEncoderConfig {
  const [width,height,framerate] = trackFormats[format];
  return {codec:"vp8",width,height,framerate,latencyMode:"realtime",
    bitrate:Math.round(width*height*framerate*.075)};
}

let knownEncoderModes:TrackFormat[]|undefined;
export async function receiverFormats():Promise<TrackFormat[]> {
  if (!window.isSecureContext || typeof VideoDecoder !== "function") return [];
  const formats = Object.keys(trackFormats) as TrackFormat[];
  if(typeof VideoEncoder==="function"){
    const modes=await Promise.all(formats.map(async name=>{
      try{return (await VideoEncoder.isConfigSupported(encodeConfig(name))).supported;}catch{return false;}
    }));
    knownEncoderModes=formats.filter((_,i)=>modes[i]);
  }
  const supported = await Promise.all(formats.map(async format=>{
    const [codedWidth,codedHeight] = trackFormats[format];
    try { return (await VideoDecoder.isConfigSupported({codec:"vp8",codedWidth,codedHeight})).supported; }
    catch { return false; }
  }));
  return formats.filter((_,i)=>supported[i]);
}

function base64(bytes:Uint8Array) {
  let binary = "";
  for (let i=0;i<bytes.length;i+=8192) binary+=String.fromCharCode(...bytes.subarray(i,i+8192));
  return btoa(binary);
}

export function captureTrack(room:string, source:TrackSource, format:TrackFormat, failed:(message:string)=>void, native=false, device="", resume=false) {
  let config = encodeConfig(format);
  const requested=trackFormats[format];
  if (!native && (typeof VideoEncoder !== "function" || typeof navigator.mediaDevices?.getUserMedia!=="function" ||
      (source==="screen" && typeof navigator.mediaDevices.getDisplayMedia!=="function")))
    throw new Error("HD-захват недоступен на этом устройстве. Для камеры доступен обычный режим.");
  const resumeAllowed=resume && native && source==="camera";
  let closed=false, id="", stream:MediaStream|undefined, encoder:VideoEncoder|undefined;
  let stopping:Promise<void>|undefined;
  const video=document.createElement("video");
  video.muted=true;
  video.playsInline=true;
  let callback=0, forceKey=true, waitingForKey=true, draining=false, buffered=0, inputStamp=-1;
  let lastKey=-2000;
  let maximumBitrate=config.bitrate!;
  let level=0, deviceBusyUntil=0;
  let modes:SpatialMode[]|undefined;
  let currentBitrate=maximumBitrate, lastChange=-10000, lastPressure=-10000;
  const pending:Packet[]=[];
  const stop=()=>{
    if (closed) return stopping??Promise.resolve();
    closed=true;
    window.removeEventListener("pagehide",stop);
    document.removeEventListener("visibilitychange",visibility);
    if (callback) video.cancelVideoFrameCallback(callback);
    stream?.getTracks().forEach(t=>t.stop());
    video.pause(); video.srcObject=null;
    if (encoder && encoder.state!=="closed") encoder.close();
    pending.length=0;
    // До ответа Open уже может существовать pending-захват. Отмена не даёт прав на открытие.
    stopping=airRequest("airTrackStop",id?{room,id}:{room,cancelPending:true}).then(()=>{});
    // Жизненный цикл страницы не ожидает Promise; UI отдельно проверяет отказ команды.
    void stopping.catch(()=>{});
    return stopping;
  };
  const error=(message:string)=>{if(!closed){stop();failed(message);}};
  function visibility(){if(document.hidden) error("Показ остановлен при скрытии панели.");}
  window.addEventListener("pagehide",stop);
  document.addEventListener("visibilitychange",visibility);
  function adapt(pressure:boolean,oversize=false){
    const now=performance.now();
    if(pressure) lastPressure=now;
    if(!encoder || encoder.state!=="configured" || now-lastChange<(pressure?500:3000)) return;
    const next=pressure?Math.max(192000,Math.floor(currentBitrate*.65)):
      now-lastPressure>=5000?Math.min(maximumBitrate,Math.ceil(currentBitrate*1.15)):currentBitrate;
    if(oversize && next===currentBitrate){error("Кадр слишком велик. Выберите меньшее разрешение.");return;}
    if(next!==currentBitrate){
      currentBitrate=next;lastChange=now;
      encoder.configure({...config,bitrate:next});
      forceKey=true;
    }
  }
  function applyLevel(next:number){
    if(!encoder || encoder.state!=="configured" || next===level || !Number.isInteger(next) || next<0 || next>4) return;
    level=next;
    const mode=modes?.[level];
    currentBitrate=mode?.[3]??Math.max(12000,Math.round(maximumBitrate*[1,.48,.19,.065,.012][level]));
    encoder.configure({...config,width:mode?.[0]??config.width,height:mode?.[1]??config.height,
      bitrate:currentBitrate,framerate:mode?.[2]??Math.min(config.framerate!,qualityFPS[level])});
    forceKey=true;
  }
  async function drain() {
    if (draining || closed) return;
    draining=true;
    try {
      while (!closed && pending.length) {
        const frames=pending.splice(0,6);
        buffered-=frames.reduce((n,f)=>n+f.data.length,0);
        const reply=await airRequest<{needKey:boolean;congested:boolean;level?:number}>("airTrackPush",{room,id,frames,busy:performance.now()<deviceBusyUntil});
        if(reply.level!==undefined) applyLevel(reply.level);
        else adapt(reply.congested);
        if (reply.needKey) forceKey=true;
      }
    } catch { error("Передача остановлена. Проверьте соединение с участниками."); }
    finally {draining=false;}
  }
  // Оба запроса стартуют в обработчике нажатия. Источник выбирает только
  // пользователь в системном диалоге; входящий пакет не может включить захват.
  // Gecko проверяет жест в момент отправки команды, до любого await.
  const encoders=native ? Object.keys(trackFormats) as TrackFormat[] : knownEncoderModes??[format];
  type Opened={id:string;format:TrackFormat;pending?:boolean};
  const opening=airRequest<string|Opened>("airTrackOpen",{room,source,format,native,device,resume:resumeAllowed,negotiate:true,asyncOpen:true,spatial:true,reserveFeedback:true,prism:native && source==="screen" && prismAvailable(),encoders:encoders}).then(async reply=>{
    id=typeof reply==="string"?reply:reply.id;
    let agreed=typeof reply==="string"?format:reply.format;
    if(typeof reply!=="string" && reply.pending){
      while(!closed){
        const status=await airRequest<{format?:TrackFormat;modes?:SpatialMode[];error?:string;pending?:boolean}>("airTrackPoll",{room,openStatus:id});
        if(status.error) throw new Error(status.error);
        if(!status.pending && status.format){agreed=status.format;modes=status.modes;break;}
        await new Promise(resolve=>window.setTimeout(resolve,150));
      }
    }
    if(!Object.hasOwn(trackFormats,agreed)) throw new Error("Неизвестный режим HD.");
    config=encodeConfig(agreed);
    if(modes) config={...config,bitrate:modes[0][3]};
    maximumBitrate=currentBitrate=config.bitrate!;
    if (closed) await airRequest("airTrackStop",{room,id}).catch(()=>{});
    return agreed;
  });
  if(native){
    const ready=opening.catch(e=>error(e instanceof Error?e.message:"Захват недоступен."));
    return {stop,ready,native,source,resumeAllowed,get closed(){return closed;},get modes(){return modes;},get id(){return id;}};
  }
  const permission=(async()=>source==="screen" ? navigator.mediaDevices.getDisplayMedia({video:{frameRate:requested[2]},audio:false})
    : navigator.mediaDevices.getUserMedia({video:{width:{ideal:requested[0]},height:{ideal:requested[1]},frameRate:{ideal:requested[2]}},audio:false}))();
  const capture=permission.then(s=>{
    if (closed) s.getTracks().forEach(t=>t.stop());
    else {stream=s;s.getVideoTracks()[0].addEventListener("ended",()=>error("Источник перестал передавать изображение."),{once:true});}
    return s;
  });
  const ready=Promise.all([capture,opening]).then(async ([s,agreed])=>{
    const [width,height,fps]=trackFormats[agreed];
    const support=await VideoEncoder.isConfigSupported(config);
    if (closed) return;
    if (!support.supported) throw new Error("Устройство не поддерживает выбранный режим VP8.");
    video.srcObject=s;
    await video.play();
    if (closed) return;
    const canvas=document.createElement("canvas");
    canvas.width=width;canvas.height=height;
    const ctx=canvas.getContext("2d",{alpha:false});
    if (!ctx || typeof video.requestVideoFrameCallback!=="function") throw new Error("Недоступна обработка кадров.");
    encoder=new VideoEncoder({error:()=>error("Видеокодер остановился."),output:chunk=>{
      if (closed) return;
      if (chunk.byteLength>maxFrame || buffered+4*Math.ceil(chunk.byteLength/3)>byteBudget || pending.length>=12) {
        pending.length=0;buffered=0;forceKey=waitingForKey=true;
        deviceBusyUntil=performance.now()+1200;
        if(performance.now()-lastChange>=600){applyLevel(Math.min(level+1,4));lastChange=performance.now();}
        if(chunk.byteLength>maxFrame) return;
      }
      if (waitingForKey && chunk.type!=="key") return;
      waitingForKey=false;
      const bytes=new Uint8Array(chunk.byteLength);chunk.copyTo(bytes);
      const data=base64(bytes);pending.push({ms:Math.round(chunk.timestamp/1000),data});
      buffered+=data.length;
      void drain();
    }});
    encoder.configure(config);
    let origin:number|undefined, nextFrame=0;
    function draw(_now:number, metadata:VideoFrameCallbackMetadata) {
      if (closed || !encoder || !ctx) return;
      origin??=metadata.mediaTime;
      const ms=Math.max(0,Math.round((metadata.mediaTime-origin)*1000));
      if(encoder.encodeQueueSize>=2) deviceBusyUntil=performance.now()+1000;
      const mode=modes?.[level];
      const targetFPS=mode?.[2]??Math.min(fps,qualityFPS[level]);
      if (ms>inputStamp && ms+3>=nextFrame && encoder.encodeQueueSize<2 && video.videoWidth) {
        const viewWidth=mode?.[0]??width,viewHeight=mode?.[1]??height;
        if(canvas.width!==viewWidth || canvas.height!==viewHeight){canvas.width=viewWidth;canvas.height=viewHeight;}
        const scale=Math.min(viewWidth/video.videoWidth,viewHeight/video.videoHeight);
        const w=Math.round(video.videoWidth*scale),h=Math.round(video.videoHeight*scale);
        ctx.fillStyle="black";ctx.fillRect(0,0,viewWidth,viewHeight);
        ctx.drawImage(video,(viewWidth-w)/2,(viewHeight-h)/2,w,h);
        const frame=new VideoFrame(canvas,{timestamp:ms*1000});
        try {
          const key=forceKey || ms-lastKey>=1000;
          encoder.encode(frame,{keyFrame:key});
          if(key){lastKey=ms;forceKey=false;}
          inputStamp=ms;
          nextFrame=Math.max(nextFrame+1000/targetFPS,ms+1000/targetFPS/2);
        } catch {error("Не удалось закодировать видео.");}
        finally {frame.close();}
      }
      if (!closed) callback=video.requestVideoFrameCallback(draw);
    }
    callback=video.requestVideoFrameCallback(draw);
  }).catch(e=>error(e instanceof Error?e.message:"Захват отклонён."));
  return {stop,ready,native,source,resumeAllowed,get closed(){return closed;},get modes(){return modes;},get id(){return id;}};
}

export class TrackDisplay {
  readonly canvas=document.createElement("canvas");
  private decoder:VideoDecoder;
  private prism?:PrismReader;
  private pictures:{frame:VideoFrame; received:number}[]=[];
  private animation=0;
  private encoded:EncodedVideoChunk[]=[];
  private encodedBytes=0;
  private waitingForKey=true;
  private pressureUntil=0;
  get busy(){return performance.now()<this.pressureUntil;}
  readonly info:TrackInfo;
  constructor(info:TrackInfo, failed:()=>void, resized?:(height:number)=>void) {
    this.info=info;
    const [width,height]=trackFormats[info.format];
    this.canvas.width=width;this.canvas.height=height;
    const sizes=new Set([width+"x"+height,...(info.v>=2?["960x540","640x360","320x180","256x144"]:[])]);
    const ctx=this.canvas.getContext("2d",{alpha:false});
    if (!ctx) throw Error("Недоступен вывод видео.");
    const present=()=>{
      this.animation=0;
      const now=performance.now();
      while(this.pictures.length>1 && now-this.pictures[0].received>(this.pictures[0].frame.codedWidth<=640?220:100)){
        this.pictures.shift()!.frame.close();
      }
      const picture=this.pictures.shift();
      if(!picture)return;
      const w=picture.frame.displayWidth||picture.frame.codedWidth,h=picture.frame.displayHeight||picture.frame.codedHeight;
      if(this.canvas.width!==w || this.canvas.height!==h){this.canvas.width=w;this.canvas.height=h;resized?.(h);}
      try {ctx.drawImage(picture.frame,0,0,w,h);}
      finally {picture.frame.close();}
      if(this.pictures.length) this.animation=requestAnimationFrame(present);
    };
    const presentFrame=(frame:VideoFrame)=>{
      const w=frame.displayWidth||frame.codedWidth,h=frame.displayHeight||frame.codedHeight;
      if(!sizes.has(w+"x"+h) || frame.codedWidth>Math.ceil(w/16)*16 || frame.codedHeight>Math.ceil(h/16)*16){frame.close();return;}
      // Сетевой пакет может содержать несколько разных кадров. Даём каждому
      // отдельное обновление экрана, ограничивая задержку и число живых кадров.
      const capacity=w<=640?8:3;
      while(this.pictures.length>=capacity) this.pictures.shift()!.frame.close();
      this.pictures.push({frame,received:performance.now()});
      if(!this.animation) this.animation=requestAnimationFrame(present);
    };
    this.decoder=new VideoDecoder({error:failed,output:presentFrame});
    this.decoder.ondequeue=()=>this.decodePending();
    const config={codec:"vp8",codedWidth:width,codedHeight:height,optimizeForLatency:true};
    this.decoder.configure(config);
    if(info.codec==="altnet-prism-1"){
      this.prism=new PrismReader(sizes,presentFrame,(data,ms)=>this.appendMotion(data,ms),()=>{
        this.encoded=[];this.encodedBytes=0;this.waitingForKey=true;
        for(const picture of this.pictures) picture.frame.close();
        this.pictures=[];
        if(this.decoder.state!=="closed"){this.decoder.reset();this.decoder.configure(config);}
      },()=>{this.pressureUntil=performance.now()+1000;});
    }
  }
  append(frames:Packet[]) {
    for(const f of frames){
      const binary=atob(f.data);
      const data=Uint8Array.from(binary,c=>c.charCodeAt(0));
      if(this.prism) this.prism.push(data,f.ms);
      else this.appendMotion(data,f.ms);
    }
  }
  private appendMotion(data:Uint8Array<ArrayBufferLike>,ms:number) {
      const key=(data[0]&1)===0;
      if(this.encoded.length>=12 || this.encodedBytes+data.byteLength>192*1024){
        this.encoded.length=0;this.encodedBytes=0;this.waitingForKey=true;
        this.pressureUntil=performance.now()+1000;
      }
      if(this.waitingForKey && !key) return;
      this.waitingForKey=false;
      this.encoded.push(new EncodedVideoChunk({type:key?"key":"delta",timestamp:ms*1000,data:new Uint8Array(data)}));
      this.encodedBytes+=data.byteLength;
      this.decodePending();
  }
  private decodePending(){
    // Одна пачка из сети может быть длиннее очереди декодера. Продолжаем с
    // очередной дельты, как только освободится место, сохраняя зависимости VP8.
    while(this.encoded.length && this.decoder.state==="configured" && this.decoder.decodeQueueSize<5){
      const chunk=this.encoded.shift()!;
      this.encodedBytes-=chunk.byteLength;
      this.decoder.decode(chunk);
    }
  }
  close(){
    this.prism?.close();
    this.decoder.ondequeue=null;
    this.encoded.length=0;this.encodedBytes=0;
    if(this.decoder.state!=="closed") this.decoder.close();
    if(this.animation) cancelAnimationFrame(this.animation);
    this.animation=0;
    for(const picture of this.pictures) picture.frame.close();
    this.pictures.length=0;
    this.canvas.remove();
  }
}

