import {base64url} from "multiformats/bases/base64";

export const moods={focus:"Фокус",energy:"Заряд",calm:"Отдых",dance:"Танцы",night:"Поздний вечер",sun:"Хорошее настроение"};
export type Album={cover?:string;mood?:string};
export const edge=24;
const length=48+edge*edge/2;

// The only public representation is a fixed palette and 576 colour indices.
// No URLs, external decoders, source metadata or arbitrary markup in the catalogue.
export function pixels(cover:string){
  if(typeof cover!=="string"||cover.length!==1+Math.ceil(length*4/3))throw Error();
  const raw=base64url.decode(cover);
  if(raw.length!==length||base64url.encode(raw)!==cover)throw Error();
  return raw;
}
export function album({cover,mood}:Album):Album{
  if(cover!==undefined)pixels(cover);
  if(mood!==undefined&&(typeof mood!=="string"||!Object.hasOwn(moods,mood)))throw Error();
  return {...(cover?{cover}:{}),...(mood?{mood}:{})};
}

export function compressCover(data:Uint8ClampedArray){
  return compressPalette(data,edge*edge);
}
export function compressPalette(data:Uint8ClampedArray,count:number){
  if(data.length!==4*count||count%16!==0)throw Error();
  const raw=new Uint8Array(48+count/2);
  let buckets=[Array.from({length:count},(_,i)=>4*i)];
  for(let n=0;n<4;n++){
    buckets=buckets.flatMap(group=>{
      const ranges=[0,1,2].map(c=>{
        const values=group.map(i=>data[i+c]);
        return Math.max(...values)-Math.min(...values);
      });
      const c=ranges.indexOf(Math.max(...ranges));
      group.sort((i,j)=>data[i+c]-data[j+c]);
      return [group.slice(0,group.length/2),group.slice(group.length/2)];
    });
  }
  buckets.forEach((group,k)=>{
    for(let c=0;c<3;c++)raw[k*3+c]=Math.round(group.reduce((sum,i)=>sum+data[i+c],0)/group.length);
    for(const i of group)raw[48+(i>>3)]|=k<<(i&4);
  });
  return base64url.encode(raw);
}

export async function makeCover(file:File){
  const {cdrSanitizeUpload}=await import("../security/cdr");
  const clean=await cdrSanitizeUpload(file);
  const image=await createImageBitmap(clean.file);
  try{
    const canvas=document.createElement("canvas");
    canvas.height=canvas.width=edge;
    const ctx=canvas.getContext("2d")!;
    ctx.fillStyle="#151922";
    ctx.fillRect(0,0,edge,edge);
    const side=Math.min(image.width,image.height);
    ctx.imageSmoothingQuality="high";
    ctx.drawImage(image,(image.width-side)/2,(image.height-side)/2,side,side,0,0,edge,edge);
    return compressCover(ctx.getImageData(0,0,edge,edge).data);
  }finally{image.close();}
}
