import {base64url} from "jose";
import {binaryString,bytes,fields,fromBytes,requireValue} from "./accountCrypto";
import {prepareMessage,storyPicture,requireCleanAttachment} from "../security/cdr";
import {fileDigest} from "./attachmentCrypto";
import type {Stamp} from "./deviceSpace";

type Piece={name:string;size:number;data:string};
type Pack={v:1;title:string;kind:"png"|"animated";items:Piece[]};
const invalid="Проверьте название, формат и размер набора.";
function label(name:string,length:number){
  return typeof name==="string"&&name.length<=length&&!!name&&name.trim()===name&&!/[\p{Cf}\p{Cc}\p{Zl}\p{Zp}]/u.test(name);
}
function check(pack:Pack){
  fields(pack,["v","kind","title","items"]);
  const png=pack.kind==="png";
  requireValue(pack.v===1&&(png||pack.kind==="animated")&&label(pack.title,32)&&Array.isArray(pack.items)&&
    pack.items.length>0&&pack.items.length<=(png?48:24),invalid);
  let total=0;
  for(const a of pack.items){
    fields(a,["name","data","size"]);
    requireValue(label(a.name,42)&&Number.isSafeInteger(a.size)&&a.size>0&&a.size<=(png?270000:1048576),invalid);
    binaryString(a.data,a.size);
    total+=a.size;
  }
  requireValue(total<=(png?270000:6*1048576-4096),invalid);
}
export function unpack(raw:Uint8Array){
  requireValue(raw.length<=8*1048576,invalid);
  const pack:Pack=JSON.parse(fromBytes(raw));
  check(pack);
  return pack;
}
export async function encodePack(title:string,kind:Pack["kind"],items:{file:File;name:string}[],guard:()=>void){
  const pack:Pack={v:1,title,kind,items:[]};
  for(const {file,name} of items){
    guard();
    const clean=kind==="png"?await storyPicture(file):await prepareMessage(file,kind);
    requireCleanAttachment(clean);
    const data=new Uint8Array(await clean.arrayBuffer());
    pack.items.push({name,size:data.length,data:base64url.encode(data)});
    data.fill(0);
  }
  guard();check(pack);
  return bytes(JSON.stringify(pack));
}
export async function inspectPack(pack:Pack,guard:()=>void,progress:(n:number)=>void){
  check(pack);
  const stamps:Stamp[]=[],animations:{file:File;name:string;id:string}[]=[];
  for(const [index,item] of pack.items.entries()){
    guard();progress(index+1);
    const png=pack.kind==="png",data=Uint8Array.from(base64url.decode(item.data));
    const file=new File([data],png?"stamp.png":"motion.gif",{type:png?"image/png":"image/gif",lastModified:0});
    data.fill(0);
    const clean=png?await storyPicture(file):await prepareMessage(file,"animated");
    guard();requireCleanAttachment(clean);
    const raw=new Uint8Array(await clean.arrayBuffer()),id=await fileDigest(raw);
    if(png){
      const view=new DataView(raw.buffer);
      requireValue(view.getUint32(16)<=144&&view.getUint32(20)<=144,invalid);
      if(!stamps.some(s=>s.id===id))stamps.push({name:pack.title,id,png:base64url.encode(raw)});
    }else if(!animations.some(a=>a.id===id))animations.push({name:item.name,file:clean,id});
    raw.fill(0);
  }
  guard();return {stamps,animations};
}
