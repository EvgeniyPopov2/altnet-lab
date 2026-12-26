import {workspaceRecords} from "../nativeWorkspaceRecords";
import {cacheVerifiedSite,ipfsCacheKey} from "../sites/ipfsSiteCache";
import {createSitePackage,parseSiteRoot,verifySitePackage,type SitePackage} from "../sites/ipfsSitePackage";
import {cdrSanitizeUpload} from "../security/cdr";
import type {PrivacyProfile} from "../policy/types";

const title="Постер AltNet";
const prefix='<img alt="Постер" src="data:image/png;base64,';
const limit=10*1024*1024;
export type PosterFile=SitePackage&{width:number;height:number;url:string};
export function posterSize(width:number,height:number){
  if(![width,height].every(n=>Number.isSafeInteger(n)&&n>0&&n<=16384))throw Error();
  const scale=Math.min(1,1920/Math.max(width,height),Math.sqrt(1920*1080/(width*height)));
  return [Math.max(1,Math.floor(width*scale)),Math.max(1,Math.floor(height*scale))] as const;
}

// Не увеличиваем маленькие кадры. Произвольный внешний файл сначала проходит CDR.
export function posterCanvas(image:ImageBitmap|HTMLVideoElement){
  const [w,h]=image instanceof HTMLVideoElement?[image.videoWidth,image.videoHeight]:[image.width,image.height];
  const canvas=document.createElement("canvas");
  [canvas.width,canvas.height]=posterSize(w,h);
  const ctx=canvas.getContext("2d")!;
  ctx.fillStyle="#101319";ctx.fillRect(0,0,canvas.width,canvas.height);
  ctx.imageSmoothingQuality="high";
  ctx.drawImage(image,0,0,canvas.width,canvas.height);
  return canvas;
}
export async function buildPoster(input:Blob,profile:PrivacyProfile,signal:AbortSignal):Promise<PosterFile>{
  const {file}=await cdrSanitizeUpload(input);
  signal.throwIfAborted();
  const bmp=await createImageBitmap(file);
  let canvas:HTMLCanvasElement;
  try{canvas=posterCanvas(bmp);}finally{bmp.close();}
  const {width,height}=canvas;
  // createSitePackage повторно проверяет PNG перед вычислением CID.
  const url=canvas.toDataURL("image/png");
  const html='<img alt="Постер" src="'+url+'">';
  const pack=await createSitePackage(title,[{path:"index.html",title,html}]);
  signal.throwIfAborted();
  if(pack.car.length>limit)throw Error();
  if(profile==="anon")await cacheVerifiedSite(pack.car,pack.root,profile,signal,"preview");
  return {...pack,width,height,url};
}
export async function pinPoster(pack:PosterFile,profile:PrivacyProfile){
  const api=workspaceRecords();
  if(!api?.linuxSites)throw Error();
  const bytes=pack.car.slice().buffer;
  const [saved]=profile==="anon"?
    await api.batch("tor-replica-settings",[{op:"pin",key:pack.root,...{archive:bytes}}]):
    await api.batch("replica-settings",[{op:"pin",key:pack.root,value:bytes}]);
  if(!saved||typeof saved!=="object"||!("items" in saved)||!Array.isArray(saved.items)||
    !saved.items.some(r=>r?.cid===pack.root))throw Error();
}
export async function posterImage(car:Uint8Array,root:string){
  if(car.length>limit)throw Error();
  const site=await verifySitePackage(car,root);
  const page=site.pages[0];
  if(site.film||site.title!==title||site.pages.length!==1||page.path!=="index.html"||page.title!==title||
      !page.html.startsWith(prefix)||!page.html.endsWith('">'))throw Error();
  // Разметка никогда не отправляется в DOM. Даже от подписанта принимаем только пиксели.
  const payload=page.html.slice(prefix.length,-2);
  const raw=atob(payload);
  if(raw.length<33||btoa(raw)!==payload)throw Error();
  const data=Uint8Array.from(raw,c=>c.charCodeAt(0));
  const view=new DataView(data.buffer);
  if(view.getUint32(0)!==0x89504e47||view.getUint32(4)!==0x0d0a1a0a||view.getUint32(12)!==0x49484452)throw Error();
  const w=view.getUint32(16),h=view.getUint32(20);
  if(Math.max(w,h)>1920||w*h>1920*1080||!w||!h)throw Error();
  const {file}=await cdrSanitizeUpload(new Blob([data],{type:"image/png"}));
  return file;
}
export async function loadPoster(root:string,profile:PrivacyProfile,signal:AbortSignal){
  if(parseSiteRoot(root).toString()!==root)throw Error();
  const api=workspaceRecords();
  if(!api)throw Error();
  signal.throwIfAborted();
  const [cached]=await api.batch("altnet-ipfs-site-cache",[{op:"read",key:ipfsCacheKey(root,profile)}]);
  signal.throwIfAborted();
  const [bytes]=cached instanceof ArrayBuffer?[cached]:
    await api.batch("site-transport",[{cid:root,profile,...(profile==="fast"?{mediaIndex:true}:{})}]);
  signal.throwIfAborted();
  if(!(bytes instanceof ArrayBuffer)||bytes.byteLength>limit)throw Error();
  const car=new Uint8Array(bytes);
  const clean=await posterImage(car,root);
  signal.throwIfAborted();
  if(!cached)await cacheVerifiedSite(car,root,profile,signal,"preview").catch(()=>{});
  return clean;
}

export function previewWindow(duration:number,second?:number){
  if(!Number.isFinite(duration)||duration<=0)throw Error();
  const length=Math.min(duration,10);
  const start=Math.min(duration-length,second!==undefined&&Number.isInteger(second)&&second>=0?second:Math.floor(duration*.12));
  return {start,end:start+length};
}
