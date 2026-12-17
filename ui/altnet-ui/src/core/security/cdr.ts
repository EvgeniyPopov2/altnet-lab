// Единственная точка подготовки загружаемых изображений. Исходный File
// никогда не становится вложением, в том числе при ошибке декодирования.
export type CdrErrorCode = "TOO_LARGE" | "UNSUPPORTED_TYPE" | "DECODE_FAILED" | "ENCODE_FAILED";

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
export function requireCleanImage(file:Blob){
  if(!ready.has(file))throw new CdrError("ENCODE_FAILED","Сначала очистите изображение.");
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
