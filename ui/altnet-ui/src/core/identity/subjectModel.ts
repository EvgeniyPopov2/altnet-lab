import weightsUrl from "./subject.bin?url&inline";
import kernelUrl from "./subject.wasm?url&inline";
import type {Pixels} from "./stickerMask";

// U²-Net lite. Only the pinned local weights and the static convolution kernel
// are accepted. No user-supplied graphs, remote assets or model runtime.
type Map2d={size:number;channels:Float32Array[]};
const initialSize=256;
function bytes(url:string){
  if(!url.startsWith("data:")||!url.includes(";base64,"))throw Error();
  const raw=atob(url.slice(url.indexOf(",")+1)),data=new Uint8Array(raw.length);
  for(let i=0;i<raw.length;i++)data[i]=raw.charCodeAt(i);
  return data;
}
async function checked(url:string,expected:string){
  const data=bytes(url);
  const digest=new Uint8Array(await crypto.subtle.digest("SHA-256",data));
  if(Array.from(digest,v=>v.toString(16).padStart(2,"0")).join("")!==expected)throw Error();
  return data;
}
function half(v:number){
  const exp=(v>>10)&31,base=v&1023;
  return (v&32768?-1:1)*(exp===0?base*2**-24:(1024+base)*2**(exp-25));
}
function rescale(source:Float32Array,width:number,height:number,w:number,h:number){
  const next=new Float32Array(w*h);
  for(let y=0;y<h;y++){
    const fy=Math.max(0,(y+.5)*height/h-.5),y0=Math.floor(fy),y1=Math.min(height-1,y0+1),t=fy-y0;
    for(let x=0;x<w;x++){
      const fx=Math.max(0,(x+.5)*width/w-.5),x0=Math.floor(fx),x1=Math.min(width-1,x0+1),u=fx-x0;
      next[y*w+x]=(source[y0*width+x0]*(1-u)+source[y0*width+x1]*u)*(1-t)
        +(source[y1*width+x0]*(1-u)+source[y1*width+x1]*u)*t;
    }
  }
  return next;
}
function input(p:Pixels):Map2d{
  const {width:w,height:h,data}=p;
  const size=initialSize;
  const channels=[0,1,2].map(c=>{
    const v=new Float32Array(w*h);
    for(let j=0;j<v.length;j++)v[j]=data[4*j+c]*data[4*j+3]/65025;
    const a=rescale(v,w,h,size,size);
    const mean=[.485,.456,.406][c],std=[.229,.224,.225][c];
    for(let j=0;j<a.length;j++)a[j]=(a[j]-mean)/std;
    return a;
  });
  return {size,channels};
}
function pool({channels,size:w}:Map2d):Map2d{
  const size=Math.ceil(w/2);
  return {size,channels:channels.map(a=>{
    const out=new Float32Array(size*size);
    for(let y=0;y<w;y+=2)for(let x=0;x<w;x+=2){
      const i=y*w+x,dx=x+1<w?1:0,dy=y+1<w?w:0;
      out[(y>>1)*size+(x>>1)]=Math.max(a[i],a[i+dx],a[i+dy],a[i+dx+dy]);
    }
    return out;
  })};
}
type Step=["conv"|"up"|"pool"|"cat"|"add",number,...number[]];
async function model(){
  const raw=await checked(weightsUrl,"35daa0b45d5f5b1e9fa1cf7bc1e186d432504292b864cea994d104edfe17f01f");
  const len=new DataView(raw.buffer).getUint32(0,true);
  const steps:Step[]=JSON.parse(new TextDecoder().decode(raw.subarray(4,4+len)));
  const f16=new DataView(raw.buffer,len+4);
  const weights=new Float32Array(f16.byteLength/2);
  for(let i=0;i<weights.length;i++)weights[i]=half(f16.getUint16(2*i,true));
  const kernel=await WebAssembly.compile(await checked(kernelUrl,"3838a9e22935088c282f3aaeea2541d0f41f49a62c2722ecd51a4d4073ea4270"));
  return {steps,weights,kernel};
}
let cached:ReturnType<typeof model>|undefined;
export async function salient(p:Pixels,signal:AbortSignal){
  signal.throwIfAborted();
  const {steps,weights,kernel}=await (cached??=model());
  signal.throwIfAborted();
  const {exports}=await WebAssembly.instantiate(kernel);
  const buf=(exports.memory as WebAssembly.Memory).buffer;
  const a=new Float32Array(buf),ptr=new Uint32Array(buf);
  const plane=exports.plane as (dst:number,length:number,taps:number,bias:number)=>void;
  let cursor=0,last=performance.now();
  function yieldIfBusy(){
    if(performance.now()-last<17)return;
    return new Promise<void>(ok=>setTimeout(()=>{last=performance.now();ok();},0));
  }
  async function conv({channels,size:w}:Map2d,count:number,k:number,d:number,relu:number){
    const border=k===1?0:d, pitch=w+border*2,area=pitch*pitch;
    const length=channels.length*k*k,base=length*2,end=base+area*channels.length+16;
    if(end+area+16>a.length)throw Error();
    a.fill(0,base,end);
    let at=0;
    for(let c=0;c<channels.length;c++){
      const off=base+c*area;
      for(let y=0;y<k;y++)for(let x=0;x<k;x++)ptr[at++*2]=(off+(y*pitch+x)*d)*4;
      for(let y=0;y<w;y++)a.set(channels[c].subarray(w*y,w*y+w),off+(border+y)*pitch+border);
    }
    const result:Float32Array[]=[],bias=cursor+count*length;
    for(let j=0;j<count;j++){
      if(j%4===0){
        const pause=yieldIfBusy();
        if(pause)await pause;
        signal.throwIfAborted();
      }
      for(let n=0;n<length;n++)a[n*2+1]=weights[cursor++];
      plane(end*4,((w-1)*pitch+w)*4,length*8,weights[bias+j]);
      const out=new Float32Array(w*w);
      for(let y=0;y<w;y++){
        const off=end+y*pitch;
        for(let x=0;x<w;x++)out[y*w+x]=relu?Math.max(0,a[off+x]):a[off+x];
      }
      result.push(out);
    }
    cursor+=count;
    return {size:w,channels:result};
  }
  const maps=new Map<number,Map2d>([[0,input(p)]]),lastUse:number[]=[];
  steps.forEach(([op,source,...args],i)=>{
    lastUse[source]=i;
    if(op!=="conv")for(const id of args)lastUse[id]=i;
  });
  try{
    for(const [i,[op,id,...args]] of steps.entries()){
      const src=maps.get(id)!,w=src.size;
      const others=op==="conv"?[]:args.map(k=>maps.get(k)!);
      let result:Map2d;
      if(op==="conv")result=await conv(src,args[0],args[1],args[2],args[3]);
      else if(op==="pool")result=pool(src);
      else if(op==="up"){
        const size=others[0].size;
        result={size,channels:src.channels.map(ch=>rescale(ch,w,w,size,size))};
      }else if(op==="cat")result={size:w,channels:[src,...others].flatMap(m=>m.channels)};
      else result={size:w,channels:src.channels.map((ch,k)=>{
        const b=others[0].channels[k],out=new Float32Array(ch.length);
        for(let x=0;x<ch.length;x++)out[x]=ch[x]+b[x];
        return out;
      })};
      maps.set(i+1,result);
      for(const k of op==="conv"?[id]:[id,...args])if(lastUse[k]===i)maps.delete(k);
    }
    if(cursor!==weights.length)throw Error();
    const {size,channels:[scores]}=maps.get(steps.length)!;
    for(let j=0;j<scores.length;j++)scores[j]=1/(1+Math.exp(-scores[j]));
    const out=rescale(scores,size,size,p.width,p.height);
    let count=0;
    const mask=new Uint8ClampedArray(out.length);
    for(let j=0;j<out.length;j++){
      mask[j]=p.data[4*j+3]*Math.min(1,Math.max(0,(out[j]-.3)/.45));
      if(mask[j]>128)count++;
    }
    if(count<out.length*.04||count>out.length*.985)throw Error();
    return mask;
  }finally{a.fill(0);maps.clear();}
}
