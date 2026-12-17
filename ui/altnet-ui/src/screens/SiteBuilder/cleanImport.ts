import {cleanPublicationMarkup} from "../../core/security/publication";
import {readAnimation} from "./lottie";
import {prepareMediaAsset,validMediaLibrary} from "./mediaLibrary";
import {isRecord} from "../../core/records";
import type {MediaAsset} from "./types";

// Работаем только с новым объектом, полученным из файла. Отказ не меняет
// текущий документ и не запускает автосохранение исходного вложения.
export async function readProjectFile(file:File){
  const limit=64*1024**2;
  if(!file.size||file.size>limit||!file.name.toLowerCase().endsWith(".json")||
    file.type&&!["application/json","text/json","text/plain","application/octet-stream"].includes(file.type))
    throw Error("Выберите проект JSON размером до 64 МиБ.");
  const root=JSON.parse(await file.text());
  if(!isRecord(root))throw Error("Некорректный проект.");
  let entries=0,bytes=file.size;
  const assets=new Map<string,MediaAsset>(),ids=new Map<string,string>();
  const references:Record<string,unknown>[]=[];
  const strings=new Map<string,string>();
  async function visit(value:unknown,depth:number):Promise<void>{
    if(!value||typeof value!=="object")return;
    if(++entries>250000||depth>96)throw Error("Проект слишком сложный.");
    if(Array.isArray(value)){
      for(const row of value)await visit(row,depth+1);
      return;
    }
    if(!isRecord(value))return;
    if(typeof value.mediaId==="string")references.push(value);
    for(const [key,item] of Object.entries(value)){
      if(key==="mediaLibrary"){
        if(!validMediaLibrary(item)||item.length>512)throw Error("Некорректная медиатека.");
        const unique=new Map<string,MediaAsset>();
        for(const entry of item){
          let prepared=assets.get(entry.dataUrl);
          if(!prepared){
            const raw=atob(entry.dataUrl.slice(entry.dataUrl.indexOf(",")+1));
            const input=new File([Uint8Array.from(raw,c=>c.charCodeAt(0))],"image.png",{type:"image/png"});
            prepared=await prepareMediaAsset(input);
            assets.set(entry.dataUrl,prepared);
            strings.set(entry.dataUrl,prepared.dataUrl);
          }
          if(ids.has(entry.id)&&ids.get(entry.id)!==prepared.id)throw Error("Конфликт ссылок на вложения.");
          ids.set(entry.id,prepared.id);
          bytes+=prepared.dataUrl.length-entry.dataUrl.length;
          unique.set(prepared.id,{...prepared,alt:entry.alt,caption:entry.caption});
        }
        value[key]=[...unique.values()];
      }else if(typeof item==="string"){
        if(key==="animationJson"&&item){
          const clean=await cleanPublicationMarkup(JSON.stringify(readAnimation(item)));
          readAnimation(clean);
          bytes+=clean.length-item.length;value[key]=clean;
        }else if(/^data:/i.test(item)){
          let clean=strings.get(item);
          if(!clean){
            if(strings.size>=1024)throw Error("Слишком много вложений.");
            clean=await cleanPublicationMarkup(item);
            strings.set(item,clean);
          }
          bytes+=clean.length-item.length;value[key]=clean;
        }
      }else await visit(item,depth+1);
      if(bytes>limit)throw Error("После очистки проект превышает 64 МиБ.");
    }
  }
  await visit(root,0);
  for(const block of references){
    const id=ids.get(String(block.mediaId));
    if(id)block.mediaId=id;
  }
  return root;
}
