import {encodeCinema,frameSize} from "./cinemaArt";
import {posterCanvas} from "./filmStudio";
import {artSize} from "./videoArtwork";

export type FrameChoice={cover:string;at:number;still?:string;poster?:Blob};
type Sample=FrameChoice&{score:number;signature:Uint8Array};
const [w,h]=artSize(false);
const tile=8;

// Анализируем только малую копию. Силу границ считаем в двух направлениях,
// уменьшая вес краёв кадра, где чаще находятся поля и титры.
export function assessFrame(pixels:Uint8ClampedArray){
  if(pixels.length!==4*w*h)throw Error("Некорректный кадр");
  const luma=new Uint8Array(w*h),sums=new Uint32Array((w/tile)*(h/tile)*3);
  let dark=0,light=0,total=0,total2=0,colour=0,detail=0,centre=0;
  for(let y=0;y<h;y++)for(let x=0;x<w;x++){
    const i=y*w+x,r=pixels[i*4],g=pixels[i*4+1],b=pixels[i*4+2];
    const v=(54*r+183*g+19*b)>>8;
    luma[i]=v;
    const k=3*(Math.floor(y/tile)*(w/tile)+Math.floor(x/tile));
    sums[k]+=r;sums[k+1]+=g;sums[k+2]+=b;
    total+=v;total2+=v*v;colour+=Math.max(r,g,b)-Math.min(r,g,b);
    if(v<18)dark++;
    if(v>239)light++;
    if(x&&y){
      const edge=Math.min(56,Math.abs(v-luma[i-1])+Math.abs(v-luma[i-w]));
      detail+=edge;
      if(x>w*.2&&x<w*.8&&y>h*.17&&y<h*.83)centre+=edge;
    }
  }
  const n=w*h,mean=total/n,contrast=Math.sqrt(Math.max(0,total2/n-mean**2));
  if(dark/n>.85||light/n>.85||contrast<9||detail/n<.6)return null;
  const score=Math.min(contrast,68)*.48+Math.min(colour/n,90)*.14+
    Math.min(detail/n,18)+Math.min(centre/n,9)*2-Math.abs(125-mean)*.14-22*(dark+light)/n;
  return {score,signature:Uint8Array.from(sums,v=>Math.round(v/(tile*tile)))};
}
export function bestFrames(samples:Sample[],distance=6):FrameChoice[]{
  const picks:Sample[]=[];
  for(const sample of [...samples].sort((a,b)=>b.score-a.score)){
    const similar=picks.some(p=>p.signature.reduce((sum,c,i)=>sum+Math.abs(c-sample.signature[i]),0)<p.signature.length*distance);
    if(!similar)picks.push(sample);
    if(picks.length===3)break;
  }
  return picks.map(({cover,at})=>({cover,at}));
}
export function frameTimes(duration:number){
  if(!Number.isFinite(duration)||duration<=0)return [];
  const count=Math.max(1,Math.min(10,Math.ceil(duration/2)));
  return Array.from({length:count},(_,i)=>duration*(.06+.88*(i+.5)/count));
}
function until(video:HTMLVideoElement,event:string,start:()=>void,signal:AbortSignal,timeout:number){
  return new Promise<void>((resolve,reject)=>{
    const cleanup=()=>{
      clearTimeout(timer);
      video.removeEventListener(event,ok);video.removeEventListener("error",failed);
      signal.removeEventListener("abort",failed);
    };
    const ok=()=>{cleanup();resolve();};
    const failed=()=>{cleanup();reject(Error("Кадр недоступен"));};
    const timer=setTimeout(failed,Math.max(1,timeout));
    video.addEventListener(event,ok);video.addEventListener("error",failed);
    signal.addEventListener("abort",failed);
    try{signal.throwIfAborted();start();}catch{failed();}
  });
}

// Вызывается после очистки и проверки дорожек. Декодируем последовательно,
// не воспроизводя звук, без сетевого доступа и сохранения исходных кадров.
export async function filmFrames(clean:File,duration:number,signal:AbortSignal){
  signal.throwIfAborted();
  const video=document.createElement("video"),canvas=document.createElement("canvas");
  video.muted=true;video.playsInline=true;video.preload="metadata";
  canvas.width=w;canvas.height=h;
  const ctx=canvas.getContext("2d",{willReadFrequently:true});
  if(!ctx)return [];
  const samples:Sample[]=[];
  const posters=new Map<number,Blob>();
  const pictures=new Map<number,Uint8ClampedArray>();
  const [fw,fh]=frameSize();
  const full=document.createElement("canvas");
  full.width=fw;full.height=fh;
  const fullCtx=full.getContext("2d",{willReadFrequently:true});
  const url=URL.createObjectURL(clean);
  const deadline=performance.now()+8000;
  try{
    await until(video,"loadedmetadata",()=>{video.src=url;},signal,3000);
    if(!video.videoWidth||!video.videoHeight||video.videoWidth*video.videoHeight>3840*2160)return [];
    const scale=Math.min(video.videoWidth/w,video.videoHeight/h);
    const sw=w*scale,sh=h*scale;
    ctx.imageSmoothingQuality="high";
    for(const at of frameTimes(duration)){
      const left=deadline-performance.now();
      if(left<=0)break;
      await until(video,"seeked",()=>{video.currentTime=at;},signal,Math.min(left,2000));
      signal.throwIfAborted();
      ctx.drawImage(video,(video.videoWidth-sw)/2,(video.videoHeight-sh)/2,sw,sh,0,0,w,h);
      const data=ctx.getImageData(0,0,w,h).data;
      const rank=assessFrame(data);
      if(rank&&fullCtx){
        fullCtx.imageSmoothingQuality="high";
        fullCtx.drawImage(video,(video.videoWidth-sw)/2,(video.videoHeight-sh)/2,sw,sh,0,0,fw,fh);
        pictures.set(at,fullCtx.getImageData(0,0,fw,fh).data);
        samples.push({...rank,cover:"",at});
      }
    }
    const best=bestFrames(samples);
    for(const {at} of best.length>1?best:bestFrames(samples,1)){
      if(performance.now()>deadline+4000)break;
      await until(video,"seeked",()=>{video.currentTime=at;},signal,1800);
      signal.throwIfAborted();
      const canvas=posterCanvas(video);
      const full=await new Promise<Blob|null>(resolve=>canvas.toBlob(resolve,"image/jpeg",.96));
      if(full&&full.size<=3*1024*1024)posters.set(at,full);
    }
  }catch{signal.throwIfAborted();}
  finally{
    video.removeAttribute("src");video.load();URL.revokeObjectURL(url);
  }
  const selected=bestFrames(samples);
  const chosen=selected.length>1?selected:bestFrames(samples,1);
  const [pw,ph]=frameSize(true);
  canvas.width=pw;canvas.height=ph;
  return chosen.map(({at})=>{
    signal.throwIfAborted();
    const pixels=pictures.get(at)!;
    fullCtx!.putImageData(new ImageData(new Uint8ClampedArray(pixels),fw,fh),0,0);
    ctx.drawImage(full,(fw-pw*fh/ph)/2,0,pw*fh/ph,fh,0,0,pw,ph);
    return {at,poster:posters.get(at),cover:encodeCinema(pixels),still:encodeCinema(ctx.getImageData(0,0,pw,ph).data,true)};
  });
}
