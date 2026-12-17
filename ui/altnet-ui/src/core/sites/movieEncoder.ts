import { workspaceRecords } from "../nativeWorkspaceRecords";
import type { PrivacyProfile } from "../policy/types";
import { MAX_FILM } from "./film";
import { isRecord } from "../records";

const BLOCK = 2 * 1024 * 1024;
type Notice = (text: string, percent: number) => void;
export type Encoding = "auto" | "720" | "360" | "source";
const messages: Record<string, string> = {
  decode: "Не удалось прочитать видео. Проверьте формат и дорожки файла.",
  encode: "Кодирование прервано. Проверьте свободную память или выберите меньшее разрешение.",
  tools: "Недоступны FFmpeg или изоляция. Проверьте установку AltNet.",
  space: "Не хватает места в квоте или временной памяти. Выберите более короткое видео или увеличьте доступное место.",
  invalid: "Нужен корректный WebM или MP4 длительностью от 2 секунд до 24 часов.",
};

// Вызов start должен остаться внутри нажатия кнопки. Байты отправляются только
// локальному процессу. Для публикации всегда требуется второе нажатие.
export async function encodeMovie(source: File, mode: Exclude<Encoding,"source">,
  profile: PrivacyProfile, available: number, notice: Notice, signal: AbortSignal): Promise<File[]> {
  const api=workspaceRecords();
  if (!api?.linuxSites) throw Error("Автоматическая подготовка доступна в клиенте Ubuntu.");
  if (!source.size || source.size>MAX_FILM || !/\.(webm|mp4)$/i.test(source.name))
    throw Error("Выберите WebM или MP4 размером до 1 ГиБ.");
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
    const start=await ask("start",{size:source.size,container:/\.webm$/i.test(source.name)?"webm":"mp4",
      budget:Math.min(MAX_FILM,Math.floor(available)),ceiling:mode==="auto"?1080:Number(mode),profile});
    if(!isRecord(start) || start.ready!==true)throw Error(messages.encode);
    const {checkHeader,movieType}=await import("../security/mediaCdr");
    await checkHeader(source,movieType(source));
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
      if(!isRecord(row) || !Array.isArray(row.levels) || !Array.isArray(row.sizes) ||
         !row.levels.length || row.levels.length>3 || !row.levels.every(n=>Number.isSafeInteger(n)&&n>=2&&n<=1080) ||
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
        notice("Готовим "+levels[row.completed]+"p · "+(row.completed+1)+" из "+levels.length,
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
      const file=new File(parts,"altnet-"+levels[index]+".webm",{type:"video/webm"});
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
