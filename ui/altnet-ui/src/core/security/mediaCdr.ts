// Пересборка без обращения к сети. В новый контейнер попадают основные
// дорожки и параметры декодирования. Теги, главы, имена дорожек, вложенные
// файлы и дополнительные потоки из исходника не переносятся.
import {frontIndex} from "./webmIndex";
import {
  CustomSource, EncodedPacket, EncodedAudioPacketSource, EncodedPacketSink, EncodedVideoPacketSource,
  Input, MP4, Mp4OutputFormat, Output, WEBM, WebMOutputFormat, StreamTarget,
  MP3, Mp3OutputFormat, WAVE, WavOutputFormat, OGG, OggOutputFormat,
} from "mediabunny";

const LIMIT=1024**3, PAGE=2*1024**2;
function reject():never{throw Error("Не удалось безопасно пересобрать медиафайл. Проверьте формат и дорожки.");}
const movieTypes={"video/webm":"webm","video/mp4":"mp4"} as const;
const formats={
  "audio/webm":[WEBM,()=>new WebMOutputFormat()],
  "video/webm":[WEBM,()=>new WebMOutputFormat()],
  "video/mp4":[MP4,()=>new Mp4OutputFormat({fastStart:false})],
  "audio/mpeg":[MP3,()=>new Mp3OutputFormat()],
  "audio/wav":[WAVE,()=>new WavOutputFormat()],
  "audio/ogg":[OGG,()=>new OggOutputFormat()],
} as const;
type Mime=keyof typeof formats;
export function movieType(file:File){
  const type=/\.webm$/i.test(file.name)&&file.type==="audio/webm"?"audio/webm":/\.webm$/i.test(file.name)?"video/webm":/\.mp4$/i.test(file.name)?"video/mp4":reject();
  if(file.type&&file.type!=="application/octet-stream"&&file.type!==type)reject();
  return type;
}
export async function checkHeader(media:Blob,mime:string){
  const b=new Uint8Array(await media.slice(0,32).arrayBuffer());
  const text=String.fromCharCode(...b);
  if(b.length<12||!({
    "audio/webm":text.startsWith("\x1a\x45\xdf\xa3"),
    "video/webm":text.startsWith("\x1a\x45\xdf\xa3"),
    "video/mp4":text.slice(4,8)==="ftyp",
    "audio/mpeg":text.startsWith("ID3")||b[0]===255&&(b[1]&224)===224,
    "audio/wav":text.startsWith("RIFF")&&text.slice(8,12)==="WAVE",
    "audio/ogg":text.startsWith("OggS")
  } as Record<string,boolean>)[mime])reject();
}

// Записи по произвольным смещениям нужны для индекса. Не выделяем общий
// гигабайтный ArrayBuffer и не копируем весь ролик при правке заголовка.
function destination(limit:number){
  const pages:Blob[]=[];
  let size=0;
  const target=new StreamTarget(new WritableStream({
    write({data,position}){
      if(position<0||!Number.isSafeInteger(position)||position+data.length>limit)reject();
      size=Math.max(size,position+data.length);
      for(let offset=0;offset<data.length;){
        const index=Math.floor(position/PAGE),start=position%PAGE;
        const count=Math.min(PAGE-start,data.length-offset),old=pages[index]??new Blob();
        pages[index]=new Blob([old.slice(0,start),new Uint8Array(Math.max(0,start-old.size)),
          data.subarray(offset,offset+count),old.slice(start+count)]);
        position+=count;offset+=count;
      }
    },
  }),{chunked:true,chunkSize:PAGE});
  return {target,finish(mime:Mime){
    const type=mime in movieTypes?movieTypes[mime as keyof typeof movieTypes]:mime.split("/")[1];
    const result=new File(pages,"media."+type,{type:mime,lastModified:0});
    if(!size||result.size!==size)reject();
    return result;
  }};
}

// У H.264 даже после удаления тегов контейнера сведения о кодировщике
// могут оставаться в SEI. Длины берём из конфигурации avcC.
function avcHeader(bytes:Uint8Array){
  if(bytes.length<7||bytes[0]!==1)reject();
  let i=6;
  function sets(count:number,type:number){
    for(let n=0;n<count;n++){
      if(i+3>bytes.length)reject();
      const size=bytes[i]*256+bytes[i+1];
      if(!size||i+2+size>bytes.length||(bytes[i+2]&31)!==type)reject();
      i+=2+size;
    }
  }
  sets(bytes[5]&31,7);
  if(i>=bytes.length)reject();
  sets(bytes[i++],8);
  if(i<bytes.length){
    // Расширенная конфигурация высоких профилей содержит только
    // параметры цветности, глубины и дополнительные наборы SPS.
    if(i+4>bytes.length)reject();
    i+=3;
    sets(bytes[i++],13);
  }
  if(i!==bytes.length)reject();
  return (bytes[4]&3)+1;
}
function avcData(data:Uint8Array,length:number){
  const parts:Uint8Array[]=[];
  let size=0;
  for(let i=0;i<data.length;){
    if(i+length>=data.length)reject();
    let n=0;
    for(let j=0;j<length;j++)n=n*256+data[i+j];
    if(!n||i+length+n>data.length)reject();
    if((data[i+length]&31)!==6){
      parts.push(data.subarray(i,i+length+n));size+=length+n;
    }
    i+=length+n;
  }
  if(size===data.length)return data;
  const fresh=new Uint8Array(size);
  let i=0;
  for(const part of parts){fresh.set(part,i);i+=part.length;}
  return fresh;
}
// Ogg присваивает случайный серийный номер. После сборки единственного
// потока фиксируем его и обновляем CRC страниц, чтобы CID был повторяемым.
async function singleStream(file:File){
  if(file.size>16*1024**2)reject();
  const data=new Uint8Array(await file.arrayBuffer()),view=new DataView(data.buffer);
  for(let i=0;i<data.length;){
    if(i+27>data.length||view.getUint32(i)!==0x4f676753)reject();
    const header=i+27+data[i+26];
    let end=header;
    if(header>data.length)reject();
    for(let j=i+27;j<header;j++)end+=data[j];
    if(end>data.length)reject();
    view.setUint32(i+14,1,true);
    view.setUint32(i+22,0,true);
    let crc=0;
    for(let j=i;j<end;j++){
      crc^=data[j]<<24;
      for(let bit=0;bit<8;bit++)crc=(crc<<1)^((crc>>>31)*0x04c11db7);
    }
    view.setUint32(i+22,crc,true);
    i=end;
  }
  return new File([data],"media.ogg",{type:file.type,lastModified:0});
}

export async function cleanMedia(source:Blob,mime:string,signal:AbortSignal,limit=LIMIT){
  signal.throwIfAborted();
  if(!Object.hasOwn(formats,mime)||!source.size||source.size>LIMIT||!Number.isSafeInteger(limit)||limit<1||limit>LIMIT)reject();
  await checkHeader(source,mime);
  const type=mime as Mime,[format,create]=formats[type],video=Object.hasOwn(movieTypes,type);
  const input=new Input({formats:[format],source:new CustomSource({
    getSize:()=>source.size,read:async(start,end)=>{
      signal.throwIfAborted();
      if(end-start>64*1024**2)reject();
      return new Uint8Array(await source.slice(start,end).arrayBuffer());
    },maxCacheSize:4*1024**2,
  })});
  const dest=destination(limit),output=new Output({format:create(),target:dest.target});
  try{
    if((await input.getTracks()).length>32)reject();
    const duration=await input.getDurationFromMetadata();
    if(duration!==null&&(!Number.isFinite(duration)||duration>86400||duration<=0))reject();
    const v=await input.getPrimaryVideoTrack(),a=await input.getPrimaryAudioTrack();
    if(!!v!==video||(!video&&!a))reject();
    if(type==="audio/webm"&&await a?.getCodec()!=="opus")reject();
    const vc=await v?.getCodec(),vd=await v?.getDecoderConfig();
    const ac=await a?.getCodec(),ad=await a?.getDecoderConfig();
    if(v&&(!vc||!vd||!["avc","vp8","vp9"].includes(vc)||!vd.codedWidth||!vd.codedHeight||
        vd.codedWidth*vd.codedHeight>8192*4320))reject();
    if(a&&(!ac||!ad||!(["aac","opus","mp3"].includes(ac)||ac.startsWith("pcm-"))||
      ad.numberOfChannels>8||ad.sampleRate>192000))reject();
    if((vd?.description?.byteLength??0)>65536||(ad?.description?.byteLength??0)>64)reject();
    if(ac==="opus"&&ad?.description){
      const size=ad.description.byteLength;
      if(size!==19&&size!==21+ad.numberOfChannels)reject();
    }
    let nal=0;
    if(vc==="avc"){
      const d=vd?.description;
      if(!d||d.byteLength<7)reject();
      const bytes=ArrayBuffer.isView(d)?new Uint8Array(d.buffer,d.byteOffset,d.byteLength):new Uint8Array(d);
      nal=avcHeader(bytes);
    }
    const vs=vc&&new EncodedVideoPacketSource(vc),as=ac&&new EncodedAudioPacketSource(ac);
    if(vs&&v)output.addVideoTrack(vs,{rotation:await v.getRotation()});
    if(as)output.addAudioTrack(as);
    output.setMetadataTags({creationTime:null});
    await output.start();
    const frames=v&&new EncodedPacketSink(v),sound=a&&new EncodedPacketSink(a);
    let frame=await frames?.getFirstPacket(),sample=await sound?.getFirstPacket();
    let visuals=0,audios=0;
    while(frame||sample){
      signal.throwIfAborted();
      if(visuals+audios>16000000)reject();
      for(const p of [frame,sample])if(p&&(!Number.isFinite(p.timestamp+p.duration)||
          p.timestamp< -10||p.duration<0||p.timestamp+p.duration>86401||p.data.length>32*1024**2))reject();
      if(frame&&(!sample||frame.timestamp<=sample.timestamp)){
        const bytes=nal?avcData(frame.data,nal):frame.data;
        if(bytes.length){
          await vs!.add(new EncodedPacket(bytes,frame.type,frame.timestamp,frame.duration),{decoderConfig:vd!});
          visuals++;
        }
        frame=await frames!.getNextPacket(frame);
      }else if(sample){
        await as!.add(new EncodedPacket(sample.data,sample.type,sample.timestamp,sample.duration),{decoderConfig:ad!});
        audios++;sample=await sound!.getNextPacket(sample);
      }
    }
    if(v&&!visuals||a&&!audios)reject();
    signal.throwIfAborted();
    await output.finalize();
    const file=dest.finish(type);
    await checkHeader(file,type);
    if(type==="audio/ogg")return await singleStream(file);
    if(type==="video/webm"&&vc==="vp9")return await frontIndex(file,limit);
    return file;
  }catch{
    await output.cancel().catch(()=>{});
    signal.throwIfAborted();
    return reject();
  }finally{input.dispose();}
}
