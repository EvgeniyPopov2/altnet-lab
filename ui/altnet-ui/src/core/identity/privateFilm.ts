import {PART,STREAM_LIMIT} from "./attachmentCrypto";
import type {Playback} from "../sites/streamQuality";
import type {VideoPart} from "../sites/videoReader";

type Clip={offset:number;size:number};
type Level={height:number;clips:Clip[]};
type Fetch=(part:number,limit:number)=>Promise<ArrayBuffer>;
type Screen=(data:Uint8Array<ArrayBuffer>)=>Promise<Uint8Array<ArrayBuffer>>;
const invalid=():never=>{throw Error("Некорректное оглавление видео.");};
const header=new TextDecoder("utf-8",{fatal:true});
const MAX=4*1024**2;

export function movieIndex(bytes:Uint8Array,size:number){
  if(!Number.isSafeInteger(size)||size<=12||size>STREAM_LIMIT||bytes.length<12||
     header.decode(bytes.subarray(0,8))!=="ALTVOD1\n")invalid();
  const length=new DataView(bytes.buffer,bytes.byteOffset).getUint32(8);
  let offset=12+length;
  if(!length||length>65536||offset>bytes.length)invalid();
  const info=JSON.parse(header.decode(bytes.subarray(12,offset)));
  if(!info||Object.keys(info).sort().join()!=="levels,ms"||!Number.isSafeInteger(info.ms)||
    info.ms<2000||info.ms>14400000||!Array.isArray(info.levels)||!info.levels.length||info.levels.length>3)invalid();
  const levels:Level[]=[];
  for(const row of info.levels){
    if(!row||Object.keys(row).sort().join()!=="height,sizes"||!Number.isSafeInteger(row.height)||
       row.height<=(levels.at(-1)?.height??0)||row.height>540||!Array.isArray(row.sizes)||
       row.sizes.length!==Math.ceil(info.ms/8000))invalid();
    const clips:Clip[]=[];
    for(const n of row.sizes){
      if(!Number.isSafeInteger(n)||n<=0||n>MAX||offset+n>=size)invalid();
      clips.push({offset,size:n});
      offset+=n;
    }
    levels.push({height:row.height,clips});
  }
  return {levels,duration:info.ms/1000,original:offset};
}

// Сигнатуры загружаются параллельно с первым чтением. Пока не нужен
// следующий фрагмент, хранить в памяти весь процесс ClamAV незачем.
export function previewSession(flow:{beginPreview:()=>Promise<void>;close:()=>Promise<void>}){
  let open=false,busy=false,closed=false,releasing=false;
  let timer:ReturnType<typeof setTimeout>|undefined;
  let closing=Promise.resolve();
  function release(){
    clearTimeout(timer);
    if(open){
      open=false;
      closing=flow.close();
    }
  }
  function suspend(){
    if(busy)releasing=true;
    else release();
  }
  return {
    suspend,
    dispose(){closed=true;release();},
    async run<T extends {end:number;duration:number}>(read:()=>Promise<T>){
      if(busy||closed)throw Error("Просмотр недоступен.");
      clearTimeout(timer);
      busy=true;
      releasing=false;
      try{
        await closing;
        if(closed)throw Error("Просмотр закрыт.");
        if(!open){
          open=true;
          await flow.beginPreview();
        }
        if(closed)throw Error("Просмотр закрыт.");
        const part=await read();
        if(closed)throw Error("Просмотр закрыт.");
        if(releasing||part.end>=part.duration)release();
        else timer=setTimeout(release,11000);
        return part;
      }catch(error){release();throw error;}
      finally{busy=false;}
    }
  };
}

// Одна очередь для воспроизведения. Запас готовых кадров хранит MediaSource.
// Повторно используем только соседние проверенные блоки. В памяти нет файла целиком.
export function privateFilm(size:number,fetch:Fetch,screen:Screen,check:()=>void,close:()=>void){
  const cache=new Map<number,Uint8Array>();
  let index:ReturnType<typeof movieIndex>|undefined;
  let closed=false,busy=false,lastEnd=-1,current=0,stable=0,speed=0,processing=0;
  const guard=()=>{if(closed)throw Error("Просмотр закрыт.");check();};
  function dispose(){
    if(closed)return;
    closed=true;
    for(const data of cache.values())data.fill(0);
    cache.clear();
    close();
  }
  async function bytes({offset,size:count}:Clip){
    guard();
    const out=new Uint8Array(count);
    let at=offset,got=0;
    const began=performance.now();
    try{
      while(at<offset+count){
        guard();
        const i=Math.floor(at/PART);
        if(!cache.has(i)){
          let stop=Math.min(i+8,Math.ceil((offset+count)/PART));
          for(let j=i+1;j<stop;j++)if(cache.has(j))stop=j;
          const plain=new Uint8Array(await fetch(i,stop));
          try{
            guard();
            if(plain.length!==Math.min(size,stop*PART)-i*PART)invalid();
            got+=plain.length;
            for(let j=i;j<stop;j++){
              if(cache.size>=8){
                const k=cache.keys().next().value!;
                cache.get(k)!.fill(0);
                cache.delete(k);
              }
              cache.set(j,plain.slice((j-i)*PART,(j-i+1)*PART));
            }
          }finally{plain.fill(0);}
        }
        const data=cache.get(i)!;
        const segment=data.subarray(at-i*PART,offset+count-i*PART);
        if(!segment.length)invalid();
        out.set(segment,at-offset);
        at+=segment.length;
      }
      if(got){
        const rate=got*1000/Math.max(1,performance.now()-began);
        speed=speed?0.65*rate+0.35*speed:rate;
      }
      return out;
    }catch(error){out.fill(0);throw error;}
  }
  return {dispose,async part(time:number,quality=-1,state:Playback={rate:1,reserve:0,stalled:false}):Promise<VideoPart>{
    guard();
    if(busy||!Number.isFinite(time)||time<0)throw Error("Позиция недоступна.");
    busy=true;
    try{
      if(!index){
        const prefix=await bytes({offset:0,size:Math.min(PART,size)});
        try{index=movieIndex(prefix,size);}finally{prefix.fill(0);}
      }
      const {levels,duration}=index;
      if(time>=duration)invalid();
      const position=Math.floor(time/8);
      const start=position*8,end=Math.min(duration,start+8);
      const seeking=lastEnd<0||Math.abs(lastEnd-time)>.05;
      const reserve=state.reserve/state.rate;
      const cost=(n:number)=>{
        const {offset,size}=levels[n].clips[position];
        return Math.ceil(((offset%PART)+size)/PART)*PART/Math.max(1,speed)+processing;
      };
      if(seeking||state.stalled)stable=0;
      let use=current;
      if(Number.isInteger(quality)&&quality>=0&&quality<levels.length)use=quality;
      // В первом блоке уже есть начало экономичной дорожки. При быстрой
      // выдаче оглавления начинаем с обычной, при задержке не ждём второй запрос.
      else if(lastEnd<0&&!state.stalled&&levels.length===3&&cost(1)<1.6/state.rate)use=1;
      else if(seeking||state.stalled||cost(use)>Math.min(reserve+1,8/state.rate)*.9)use=0;
      else if(stable>=2&&use+1<levels.length&&cost(use+1)*1.35<Math.min(reserve,8/state.rate))use++;
      const data=await bytes(levels[use].clips[position]);
      let clean:Uint8Array<ArrayBuffer>|undefined;
      const then=performance.now();
      try{
        guard();
        clean=await screen(data);
        guard();
        if(!clean.length||clean.length>MAX)throw Error("Фрагмент отклонён.");
        const {videoReader}=await import("../sites/videoReader");
        const clip=clean;
        const reader=await videoReader({size:clip.length,container:"webm",read:async(a,b)=>clip.slice(a,b)},true);
        if(!reader)throw Error("Не удалось открыть фрагмент.");
        try{
          if(reader.height!==levels[use].height||Math.abs(reader.duration-(end-start))>.35)invalid();
          const part=await reader.part(0);
          guard();
          processing=Math.min(8,(performance.now()-then)/1000);
          stable=state.stalled||use<current?0:stable+1;
          lastEnd=end;
          current=use;
          return {...part,start,end,duration,quality:use,levels:levels.map(l=>l.height)};
        }finally{reader.dispose();}
      }finally{clean?.fill(0);data.fill(0);}
    }finally{busy=false;}
  }};
}
