import {cdrSanitizeUpload, DEFAULT_MAX_UPLOAD_BYTES} from "./cdr";

// Единственная разрешённая служебная SVG — неизменяемая иконка приложения.
export const FAVICON_SVG = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128"><rect width="128" height="128" rx="28" fill="#5865F2"/><path d="M64 36c-12 0-22 9-22 20 0 9 7 16 16 19v9l14-9c8-3 14-10 14-19 0-11-10-20-22-20z" fill="#fff"/></svg>`;
export const FAVICON_DATA = `data:image/svg+xml;utf8,${encodeURIComponent(FAVICON_SVG)}`;

const MAX_MARKUP=16*1024**2;
function reject():never{
  throw Error("Не удалось очистить встроенный файл. Замените его в проекте и повторите публикацию.");
}
function encode(data:Uint8Array){
  const chunks:string[]=[];
  for(let i=0;i<data.length;i+=16384)chunks.push(String.fromCharCode(...data.subarray(i,i+16384)));
  return btoa(chunks.join(""));
}

async function cleanUrl(url:string){
  const match=/^data:(image\/(?:png|jpeg|gif|webp)|audio\/(?:mpeg|ogg|wav)|video\/(?:mp4|webm));base64,([a-z0-9+/]+={0,2})$/i.exec(url);
  if(!match||match[2].length%4!==0||match[2].length>4*Math.ceil(DEFAULT_MAX_UPLOAD_BYTES/3))reject();
  const type=match[1].toLowerCase();
  const data=atob(match[2]);
  if(data.length>DEFAULT_MAX_UPLOAD_BYTES||btoa(data)!==match[2])reject();
  const bytes=new Uint8Array(data.length);
  for(let i=0;i<data.length;i++)bytes[i]=data.charCodeAt(i);
  const input=new Blob([bytes],{type});
  const file=type.startsWith("image/")?(await cdrSanitizeUpload(input)).file:
    await (await import("./mediaCdr")).cleanMedia(input,type,new AbortController().signal,DEFAULT_MAX_UPLOAD_BYTES);
  return "data:"+file.type+";base64,"+encode(new Uint8Array(await file.arrayBuffer()));
}

// Только канонические URL. Проверяем также CSS, постеры, превью и встроенные
// ресурсы Lottie. Отдельное data: в политике CSP не является файлом.
export async function cleanPublicationMarkup(markup:string){
  if(markup.length>MAX_MARKUP)reject();
  // В старых экспортированных страницах могли остаться служебные
  // комментарии и метатеги редактора. SEO и политику безопасности сохраняем.
  if(markup.includes("<!--")){
    const parts:string[]=[];
    let i=0;
    for(;;){
      const start=markup.indexOf("<!--",i);
      if(start<0)break;
      const end=markup.indexOf("-->",start+4);
      if(end<0||parts.length>4096)reject();
      parts.push(markup.slice(i,start));
      i=end+3;
    }
    markup=parts.join("")+markup.slice(i);
  }
  markup=markup
    .replace(/<meta\b[^>]*>/gi,tag=>
      /\s(?:name|property)\s*=\s*["']?(?:author|creator|generator|copyright|date|modified|publisher|geo[.:][\w.-]+|dc[.:][\w.-]+|article:author|(?:article:)?(?:published|modified)_time)(?:\s|['"/>])/i.test(tag)?"":tag);
  if(/<!--|<\?xpacket|<(?:metadata|x:xmpmeta|rdf:rdf)\b/i.test(markup))reject();
  // Не допускаем второй вариант записи URL через сущности, управляющие
  // символы, CSS-экранирование или кодирование заголовка.
  if(/&#|&(?:colon|Tab|NewLine);|\\|[\n\r\t]/i.test(markup)){
    const folded=markup.replace(/&#(x[\da-f]{1,6}|\d{1,7});?/gi,(_,code:string)=>
        String.fromCharCode(code[0].toLowerCase()==="x"?parseInt(code.slice(1),16):Number(code)))
      .replace(/&colon;/gi,":").replace(/&(?:Tab|NewLine);|[\r\t\n]/gi,"")
      .replace(/\\([\da-f]{1,6})\s?|\\(.)/gi,(_,hex:string,ch:string)=>hex?String.fromCharCode(parseInt(hex,16)):ch);
    if((folded.match(/data:/gi)?.length??0)!==(markup.match(/data:/gi)?.length??0))reject();
  }
  if(/data:(?:[ \r\n\t]+(?:image|audio|video|application)\/|%|&|\\)|data:[^<>"'\s,]{0,80}(?:&#|&colon;|\\|%|[\n\r\t])/i.test(markup))reject();
  const cache=new Map<string,string>();
  const output:string[]=[];
  let offset=0,total=markup.length,count=0;
  const pattern=/data:(?=(?:image|video|audio|application|text|font|model)\/|[a-z0-9.+-]{1,40}\/|,|;base64)/gi;
  for(let match; (match=pattern.exec(markup));){
    const from=match.index;
    if(markup.startsWith(FAVICON_DATA,from)){
      pattern.lastIndex=from+FAVICON_DATA.length;
      if(!/["']/.test(markup[pattern.lastIndex]??""))reject();
      continue;
    }
    const token=/data:[^\s"'&<>)(]+/iy;
    token.lastIndex=from;
    const url=token.exec(markup)?.[0];
    if(!url||++count>1024)reject();
    const end=from+url.length;
    if(end<markup.length&&!"\"')<".includes(markup[end])&&!markup.startsWith("&quot;",end))reject();
    let clean=cache.get(url);
    if(!clean){
      if(cache.size>=256)reject();
      clean=await cleanUrl(url);
      cache.set(url,clean);
    }
    total+=clean.length-url.length;
    if(total>MAX_MARKUP)reject();
    output.push(markup.slice(offset,from),clean);
    offset=pattern.lastIndex=end;
  }
  output.push(markup.slice(offset));
  return output.join("");
}
