import { workspaceRecords } from "../nativeWorkspaceRecords";
import type { PrivacyProfile } from "../policy/types";
import { MAX_FILM } from "./film";
import { isRecord } from "../records";

const BLOCK = 2 * 1024 * 1024;
type Notice = (text: string, percent: number) => void;
export type Encoding = "auto" | "2160" | "720" | "360" | "source";
const messages: Record<string, string> = {
  scan: "Антивирус не подтвердил безопасность файла. Проверьте базы и повторите.",
  decode: "Не удалось прочитать видео. Проверьте формат и дорожки файла.",
  encode: "Кодирование прервано. Проверьте свободную память или выберите меньшее разрешение.",
  tools: "Недоступны FFmpeg или изоляция. Проверьте установку AltNet.",
  space: "Не хватает места в квоте или временной памяти. Выберите более короткое видео или увеличьте доступное место.",
  invalid: "Проверьте дорожки и длительность файла. Минимум 2 секунды.",
};

// Вызов start должен остаться внутри нажатия кнопки. Байты отправляются только
// локальному процессу. Для публикации всегда требуется второе нажатие.
export async function encodeMovie(source: File, mode: Exclude<Encoding,"source">,
  profile: PrivacyProfile, available: number, notice: Notice, signal: AbortSignal): Promise<File[]> {
  const api=workspaceRecords();
  if (!api?.linuxSites) throw Error("Автоматическая подготовка доступна в клиенте Ubuntu.");
  if (!source.size || source.size>MAX_FILM || !/\.(webm|mp4|mkv|avi|mp3|ogg|opus|flac|m4a|wav|aac)$/i.test(source.name))
    throw Error("Выберите WebM, MP4, MKV, AVI или музыку размером до 1 ГиБ.");
  const key=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
  const cancel=()=>{ void api.batch("movie-encoder",[{op:"cancel",key}]).catch(()=>{}); };
  const ask=async(op:"start"|"put"|"status"|"read",value?:unknown)=>{
    signal.throwIfAborted();
    const [reply]=await api.batch("movie-encoder",[{op,key,value}]).catch(()=>{
      throw Error("Кодирование остановлено. Проверьте, открыт ли профиль, и завершите активный звонок.");
    });
    signal.throwIfAborted();
    if(isRecord(reply) && typeof reply.error==="string")
      throw Error(messages[reply.error]??messages.invalid);
    return reply;
  };
  signal.addEventListener("abort",cancel,{once:true});
  try {
    notice("Читаем исходное видео…",0);
    const start=await ask("start",{size:source.size,container:source.name.split(".").at(-1)!.toLowerCase(),
      budget:Math.min(MAX_FILM,Math.floor(available)),ceiling:mode==="auto"?1080:Number(mode),profile});
    if(!isRecord(start) || start.ready!==true)throw Error(messages.encode);
    const {checkHeader,movieType}=await import("../security/mediaCdr");
    if(/\.(webm|mp4)$/i.test(source.name))await checkHeader(source,movieType(source));
    else{
      const data=new Uint8Array(await source.slice(0,32).arrayBuffer());
      const head=String.fromCharCode(...data);
      const magic:Record<string,boolean>={
        mkv:head.startsWith("\x1a\x45\xdf\xa3"),avi:head.startsWith("RIFF")&&head.slice(8,12)==="AVI ",
        mp3:head.startsWith("ID3")||data[0]===255&&(data[1]&224)===224,
        m4a:head.slice(4,8)==="ftyp",aac:head.startsWith("ID3")||data[0]===255&&(data[1]&240)===240,
        wav:head.startsWith("RIFF")&&head.slice(8,12)==="WAVE",flac:head.startsWith("fLaC"),
        ogg:head.startsWith("OggS"),opus:head.startsWith("OggS")
      };
      if(data.length<12||!magic[source.name.split(".").at(-1)!.toLowerCase()])throw Error(messages.decode);
    }
    for(let i=0;i<source.size;i+=BLOCK){
      signal.throwIfAborted();
      const chunk=await source.slice(i,i+BLOCK).arrayBuffer();
      const size=chunk.byteLength;
      const reply=await ask("put",chunk);
      if(!isRecord(reply)||reply.received!==size)throw Error(messages.encode);
      notice("Читаем исходное видео…",Math.floor(10*(i+size)/source.size));
    }
    let sizes:number[], levels:number[];
    for(;;){
      const row=await ask("status");
      if(isRecord(row)&&row.checking===true){
        notice("Проверяем файл на устройстве…",10);
        await new Promise(resolve=>setTimeout(resolve,500));continue;
      }
      if(!isRecord(row) || !Array.isArray(row.levels) || !Array.isArray(row.sizes) ||
         !row.levels.length || row.levels.length>3 || !row.levels.every(n=>Number.isSafeInteger(n)&&(n>=2&&n<=2160||n===0&&/\.(mp3|ogg|opus|flac|m4a|wav|aac)$/i.test(source.name))) ||
         typeof row.completed!=="number" || !Number.isInteger(row.completed) || row.completed<0 || row.completed>row.levels.length ||
         typeof row.progress!=="number" || !Number.isFinite(row.progress) || row.progress<0 || row.progress>100)throw Error(messages.encode);
      levels=row.levels;
      if(row.sizes.length){
        sizes=row.sizes;
        if(sizes.length!==levels.length || row.completed!==levels.length ||
           !sizes.every(n=>Number.isSafeInteger(n)&&n>0) ||
           sizes.reduce((n,k)=>n+k,0)>Math.min(available,MAX_FILM))throw Error(messages.encode);
        break;
      }
      if(row.completed===levels.length)throw Error(messages.encode);
      if(row.active!==undefined || row.overall!==undefined){
        const {active,overall}=row;
        if(!Array.isArray(active) || !active.length || active.length>2 ||
           active.length+row.completed>levels.length || active.some(h=>!levels.includes(h)) ||
           new Set(active).size!==active.length || typeof overall!=="number" ||
           !Number.isInteger(overall) || overall<0 || overall>=100)throw Error(messages.encode);
        notice("Готовим "+active.map(h=>h+"p").join(" и ")+" · готово "+row.completed+" из "+levels.length,
          10+Math.floor(72*overall/100));
      }else{
        notice("Готовим "+(levels[row.completed]?levels[row.completed]+"p":"музыку")+" · "+(row.completed+1)+" из "+levels.length,
          10+Math.floor(72*(row.completed+row.progress/100)/levels.length));
      }
      await new Promise(resolve=>setTimeout(resolve,300));
    }
    const files:File[]=[];
    for(const [index,size] of sizes.entries()){
      const parts:ArrayBuffer[]=[];
      for(let offset=0;offset<size;offset+=BLOCK){
        const part=await ask("read");
        if(!(part instanceof ArrayBuffer) || part.byteLength!==Math.min(BLOCK,size-offset))throw Error(messages.encode);
        parts.push(part);
      }
      const file=new File(parts,"altnet-"+levels[index]+".webm",{type:levels[index]?"video/webm":"audio/webm"});
      // На статичной сцене старшая версия иногда занимает меньше места.
      // Такой вариант уже покрывает бюджет более тяжёлой младшей версии.
      while(files.length && files.at(-1)!.size>=file.size)files.pop();
      files.push(file);
      notice("Проверяем результат…",82+Math.floor(8*(index+1)/levels.length));
    }
    return files;
  } finally {
    signal.removeEventListener("abort",cancel);
    if(!signal.aborted)cancel();
  }
}
