import {checkMedia,extension,isMedia,mediaTypes,type MediaKind} from "../identity/messageMedia";
import { accountService } from "../identity/accountService";
import { workspaceRecords } from "../nativeWorkspaceRecords";

// Единственная точка подготовки загружаемых изображений. Исходный File
// никогда не становится вложением, в том числе при ошибке декодирования.
export type CdrErrorCode = "TOO_LARGE" | "UNSUPPORTED_TYPE" | "DECODE_FAILED" | "ENCODE_FAILED" | "SCAN_UNAVAILABLE" | "BLOCKED";

export class CdrError extends Error {
  readonly code: CdrErrorCode;
  readonly details?: string;

  constructor(code: CdrErrorCode, message: string, details?: string) {
    super(message);
    this.name = "CdrError";
    this.code = code;
    this.details = details;
  }
}

export type CdrResult = {
  file: File;
  removedMetadata: boolean;
  notes: string[];
};

export const DEFAULT_MAX_UPLOAD_BYTES = 10 * 1024 * 1024; // 10 MiB

const ALLOWED_IMAGE_MIME = new Set<string>([
  "image/png",
  "image/jpeg",
  "image/webp",
  "image/gif",
]);

const ready=new WeakSet<Blob>();
const documentSessions=new WeakMap<Blob,AbortSignal>();
export function requireCleanAttachment(file:Blob){
  if(!ready.has(file) || documentSessions.get(file)?.aborted)throw new CdrError("ENCODE_FAILED","Сначала очистите и проверьте вложение.");
}

function dimensions(w:number,h:number){
  if(!w||!h||w>16384||h>16384||w*h>16000000)
    throw new CdrError("TOO_LARGE","Слишком большое изображение. Допустимо до 16 мегапикселей.");
}
function invalid():never{
  throw new CdrError("DECODE_FAILED","Содержимое изображения не соответствует формату или повреждено.");
}

// Проверяем размер холста до вызова декодера. У JPEG размер может находиться
// после нескольких сегментов EXIF, у WebP зависит от вида первого блока.
function sniff(b:Uint8Array,mime:string){
  const v=new DataView(b.buffer,b.byteOffset,b.byteLength);
  const bytes=(i:number,n:number)=>String.fromCharCode(...b.subarray(i,i+n));
  if(b.length<12)invalid();
  if(mime==="image/png"&&b.length>=33&&v.getUint32(0)===0x89504e47&&v.getUint32(4)===0x0d0a1a0a&&
    v.getUint32(8)===13&&bytes(12,4)==="IHDR")return dimensions(v.getUint32(16),v.getUint32(20));
  if(mime==="image/gif"&&["GIF87a","GIF89a"].includes(bytes(0,6)))return dimensions(v.getUint16(6,true),v.getUint16(8,true));
  if(mime==="image/webp"&&b.length>=30&&bytes(0,4)==="RIFF"&&bytes(8,4)==="WEBP"&&v.getUint32(4,true)+8<=b.length){
    const type=bytes(12,4);
    if(type==="VP8X")return dimensions(1+(v.getUint32(23,true)>>>8),1+(v.getUint32(26,true)>>>8));
    if(type==="VP8L"&&b[20]===47)return dimensions((v.getUint16(21,true)&16383)+1,((v.getUint32(21,true)>>>14)&16383)+1);
    if(type==="VP8 "&&bytes(23,3)==="\x9d\x01\x2a")return dimensions(v.getUint16(26,true)&16383,v.getUint16(28,true)&16383);
  }
  if(mime==="image/jpeg"&&v.getUint16(0)===0xffd8){
    for(let i=2;i+8<b.length;){
      if(b[i++]!==255)invalid();
      while(b[i]===255)i++;
      if(i+8>b.length)invalid();
      const marker=b[i++],size=v.getUint16(i);
      if(size<2||i+size>b.length||marker===218||marker===217)invalid();
      if([192,193,194].includes(marker)&&size>=8)return dimensions(v.getUint16(i+5),v.getUint16(i+3));
      i+=size;
    }
  }
  invalid();
}

// Только результат отрисовки. Выкидываем даже служебные поля, добавленные
// самим браузером (профили цвета, разрешение печати, текстовые блоки).
async function pixels(blob:Blob){
  const bytes=new Uint8Array(await blob.arrayBuffer());
  sniff(bytes,"image/png");
  const parts=[bytes.slice(0,8)],v=new DataView(bytes.buffer);
  let data=false;
  for(let i=8;i+12<=bytes.length;){
    const end=i+12+v.getUint32(i);
    if(end>bytes.length)invalid();
    const name=String.fromCharCode(...bytes.subarray(i+4,i+8));
    if(["IHDR","PLTE","tRNS","IDAT","IEND"].includes(name))parts.push(bytes.slice(i,end));
    if(name==="IDAT")data=true;
    if(name==="IEND"&&data&&end===bytes.length)return parts;
    i=end;
  }
  return invalid();
}

export async function cdrSanitizeUpload(file:Blob,maxBytes=DEFAULT_MAX_UPLOAD_BYTES):Promise<CdrResult>{
  if(!file.size||!Number.isSafeInteger(maxBytes)||file.size>Math.min(DEFAULT_MAX_UPLOAD_BYTES,maxBytes))
    throw new CdrError("TOO_LARGE","Проверьте размер изображения. Допустимо до 10 МиБ.");
  const mime=file.type.toLowerCase();
  if(!ALLOWED_IMAGE_MIME.has(mime))throw new CdrError("UNSUPPORTED_TYPE","Допустимы только PNG, JPEG, GIF и WebP.");
  const bytes=new Uint8Array(await file.arrayBuffer());
  sniff(bytes,mime);
  let bmp:ImageBitmap|undefined;
  try{
    bmp=await createImageBitmap(new Blob([bytes],{type:mime}));
    dimensions(bmp.width,bmp.height);
    const canvas=document.createElement("canvas");
    canvas.width=bmp.width;canvas.height=bmp.height;
    const ctx=canvas.getContext("2d");
    if(!ctx)throw new CdrError("ENCODE_FAILED","Не удалось подготовить холст изображения.");
    ctx.drawImage(bmp,0,0);
    const png=await new Promise<Blob|null>(resolve=>canvas.toBlob(resolve,"image/png"));
    if(!png||png.type!=="image/png"||!png.size||png.size>Math.min(DEFAULT_MAX_UPLOAD_BYTES,maxBytes))
      throw new CdrError("ENCODE_FAILED","Не удалось подготовить PNG в пределах лимита.");
    const clean=new File(await pixels(png),"image.png",{type:"image/png",lastModified:0});
    ready.add(clean);
    return {file:clean,removedMetadata:true,notes:["Изображение пересобрано без метаданных исходного файла."]};
  }catch(error){
    if(error instanceof CdrError)throw error;
    return invalid();
  }finally{bmp?.close();}
}

const documentTypes = new Map([
  ["pdf", "application/pdf"], ["txt", "text/plain"], ["zip", "application/zip"],
  ["docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"],
  ["xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"],
  ["pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation"],
  ["odt", "application/vnd.oasis.opendocument.text"],
  ["ods", "application/vnd.oasis.opendocument.spreadsheet"],
  ["odp", "application/vnd.oasis.opendocument.presentation"],
]);

const imageAccept = [...ALLOWED_IMAGE_MIME].join(",");
export function attachmentAccept() {
  return workspaceRecords()?.linuxSites
    ? imageAccept + "," + [...documentTypes.keys()].map(kind => "." + kind).join(",")
    : imageAccept;
}
export function attachmentHint() {
  return workspaceRecords()?.linuxSites
    ? "До 10 МиБ. Изображения, TXT, PDF, DOCX, XLSX, PPTX, ODT, ODS, ODP и ZIP. Документы и архивы проверяет ClamAV. Страницы становятся статическими, имена файлов заменяются."
    : "Изображения до 10 МиБ. Документы и ZIP требуют локальной проверки в клиенте Ubuntu.";
}

export async function prepareAttachment(file: File, transfer=false): Promise<CdrResult> {
  const maxBytes=transfer?64*1024*1024:DEFAULT_MAX_UPLOAD_BYTES;
  const mime = file.type.toLowerCase();
  if (ALLOWED_IMAGE_MIME.has(mime)) return cdrSanitizeUpload(file);
  const kind = /\.([a-z0-9]+)$/i.exec(file.name)?.[1]?.toLowerCase() ?? "";
  if (!file.size || file.size > maxBytes)
    throw new CdrError("TOO_LARGE", "Выберите непустой файл до "+maxBytes/1048576+" МиБ.");
  if (!documentTypes.has(kind) || (mime !== documentTypes.get(kind) &&
      !(kind === "zip" && mime === "application/x-zip-compressed")))
    throw new CdrError("UNSUPPORTED_TYPE", "Неизвестный формат или тип файла не соответствует расширению.");
  const bridge = workspaceRecords();
  if (!bridge?.linuxSites)
    throw new CdrError("SCAN_UNAVAILABLE", "Для этого файла нужен клиент Ubuntu с локальной проверкой ClamAV.");
  // Only an extension from the allowlist and bytes cross the boundary. No local paths or names.
  let output: unknown, session: AbortSignal;
  try {
    session = accountService.uploadSignal();
    const value = await file.arrayBuffer();
    session.throwIfAborted();
    [output] = await bridge.batch("document-cdr", [{op: transfer?"sanitize-transfer":"sanitize", key: kind, value}]);
    session.throwIfAborted();
  } catch {
    throw new CdrError("SCAN_UNAVAILABLE", "Локальная проверка прервана. Откройте профиль и повторите попытку.");
  }
  if (output === "blocked")
    throw new CdrError("BLOCKED", "Проверка отклонила файл. Возможна угроза, защита паролем, повреждение или превышение лимита.");
  if (!(output instanceof ArrayBuffer) || !output.byteLength || output.byteLength > maxBytes)
    throw new CdrError("SCAN_UNAVAILABLE", "Проверка не завершена. Проверьте установку ClamAV и обновление баз сигнатур.");
  const ext = kind === "zip" || kind === "txt" ? kind : "pdf";
  const bytes = new Uint8Array(output);
  if ((ext === "pdf" && !new TextDecoder().decode(bytes.subarray(0, 8)).startsWith("%PDF-1.4")) ||
      (ext === "zip" && (bytes.length < 22 || new DataView(output).getUint32(0) !== 0x504b0304)))
    throw new CdrError("ENCODE_FAILED", "Не удалось подтвердить формат очищенного файла.");
  const clean = new File([output], (ext === "zip" ? "archive." : "document.") + ext,
    {type: documentTypes.get(ext), lastModified: 0});
  documentSessions.set(clean, session);
  ready.add(clean);
  return {file: clean, removedMetadata: true, notes: ["Файл пересобран и дважды проверен локально."]};
}

// Изолированный процесс получает только данные, без имени и пути. Повторно
// проверяем сеанс после каждого перехода между приложением и службой.
async function processMedia(file:Blob,kind:MediaKind|"transcribe"|"music-source"|"music-cut"){
  const bridge=workspaceRecords();
  if(!bridge?.linuxSites)throw new CdrError("SCAN_UNAVAILABLE","Нужен установленный клиент Ubuntu.");
  if(!file.size||file.size>DEFAULT_MAX_UPLOAD_BYTES)
    throw new CdrError("TOO_LARGE","У записи должен быть размер до 10 МиБ.");
  const session=accountService.uploadSignal();
  const value=await file.arrayBuffer();
  session.throwIfAborted();
  try{
    const [result]=await bridge.batch("document-cdr",[{op:"sanitize",key:kind,value}]);
    session.throwIfAborted();
    if(result==="blocked")throw new CdrError("BLOCKED","Проверка отклонила запись или анимацию. Проверьте формат и длительность.");
    if(!(result instanceof ArrayBuffer)||!result.byteLength)throw Error();
    return {result,session};
  }catch(e){
    if(e instanceof CdrError)throw e;
    throw new CdrError("SCAN_UNAVAILABLE",kind==="transcribe"?
      "Локальное распознавание недоступно. Проверьте русскую модель Vosk и ClamAV.":
      "Не удалось завершить проверку. Проверьте профиль и базы ClamAV.");
  }finally{if(value.byteLength)new Uint8Array(value).fill(0);}
}
const storyReady=new WeakSet<File>();
export function checkedStory(file:File){if(!storyReady.has(file))return false;requireCleanAttachment(file);return true;}
export async function storySource(file:Blob){
  const {result,session}=await processMedia(file,"music-source");
  session.throwIfAborted();
  if(String.fromCharCode(...new Uint8Array(result,0,4))!=="OggS")throw Error();
  return result;
}
export function storyCut(pcm:Blob){
  return checkedRecording(pcm,"voice",true);
}
export function prepareMessage(file:Blob,kind:MediaKind){
  return checkedRecording(file,kind,false);
}
async function checkedRecording(file:Blob,kind:MediaKind,cut:boolean){
  if(!isMedia(kind))throw Error();
  const {result,session}=await processMedia(file,cut?"music-cut":kind);
  session.throwIfAborted();
  checkMedia(kind,result);
  const clean=new File([result],"altnet."+extension(kind),{type:mediaTypes[kind],lastModified:0});
  documentSessions.set(clean,session);
  ready.add(clean);storyReady.add(clean);
  return clean;
}
// Пересборка PNG и локальная проверка нужны также до публикации истории.
export async function storyPicture(file:File){
  const bridge=workspaceRecords(),session=accountService.uploadSignal();
  if(!bridge?.linuxSites)throw new CdrError("SCAN_UNAVAILABLE","Для проверки фото нужен клиент Ubuntu.");
  const source=file.type==="image/png"?file:(await cdrSanitizeUpload(file)).file;
  if(!source.size||source.size>DEFAULT_MAX_UPLOAD_BYTES)throw new CdrError("TOO_LARGE","Фото должно быть до 10 МиБ.");
  const value=await source.arrayBuffer();
  session.throwIfAborted();
  try{
    const [result]=await bridge.batch("document-cdr",[{op:"sanitize",key:"png",value}]);
    session.throwIfAborted();
    if(!(result instanceof ArrayBuffer)||result.byteLength<32||result.byteLength>DEFAULT_MAX_UPLOAD_BYTES||
       new DataView(result).getUint32(0)!==0x89504e47)throw new CdrError("BLOCKED","Проверка фото не пройдена.");
    const clean=new File([result],"story.png",{type:"image/png",lastModified:0});
    ready.add(clean);documentSessions.set(clean,session);storyReady.add(clean);
    return clean;
  }finally{if(value.byteLength)new Uint8Array(value).fill(0);}
}
export async function transcribe(file:Blob){
  const {result,session}=await processMedia(file,"transcribe");
  session.throwIfAborted();
  if(result.byteLength>24000)throw Error();
  const {text}=JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(result));
  if(typeof text!=="string"||text.length>5000||/[\p{Cc}\p{Cf}]/u.test(text))throw Error();
  return text;
}
