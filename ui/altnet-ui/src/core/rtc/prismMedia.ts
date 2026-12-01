/** Декодер экрана AltNet Призма 1 для доверенной панели клиента. */
type RecordFrame = {data:Uint8Array; ms:number};

const header = 22;
const maxFrame = 96 * 1024;
const anchor = 0xffffffff;

export function prismAvailable() {
  return typeof DecompressionStream === "function" && typeof VideoFrame === "function";
}

async function inflatePixels(payload:Uint8Array, length:number) {
  const stream=new Blob([new Uint8Array(payload)]).stream().pipeThrough(new DecompressionStream("deflate"));
  const reader=stream.getReader();
  const out=new Uint8Array(length);
  let offset=0;
  try {
    for (;;) {
      const {value,done}=await reader.read();
      if(done) break;
      if(value.length>length-offset) throw Error("Слишком большая область экрана.");
      out.set(value,offset);
      offset+=value.length;
    }
  } finally {
    await reader.cancel().catch(()=>{});
    reader.releaseLock();
  }
  if(offset!==length) throw Error("Неполная область экрана.");
  return out;
}

export class PrismReader {
  private queue:RecordFrame[]=[];
  private bytes=0;
  private running=false;
  private closed=false;
  private generation=0;
  private lastQueued=-1;
  private reference=-1;
  private pixels:Uint8Array<ArrayBuffer>|null=null;
  private width=0;
  private height=0;
  private mode:"exact"|"motion"|null=null;
  private readonly sizes:ReadonlySet<string>;
  private readonly show:(frame:VideoFrame)=>void;
  private readonly motion:(data:Uint8Array,ms:number)=>void;
  private readonly resetVideo:()=>void;
  private readonly pressure:()=>void;
  constructor(sizes:ReadonlySet<string>, show:(frame:VideoFrame)=>void,
              motion:(data:Uint8Array,ms:number)=>void, resetVideo:()=>void, pressure:()=>void) {
    this.sizes=sizes;this.show=show;this.motion=motion;this.resetVideo=resetVideo;this.pressure=pressure;
  }

  push(data:Uint8Array, ms:number) {
    if(this.closed || ms<=this.lastQueued || !Number.isInteger(ms) || ms<0 || ms>=anchor ||
       data.length>maxFrame || data.length<5 || data[0]!==65 || data[1]!==80 || data[2]!==1 || (data[3]>9 || data[3]===8)) return;
    this.lastQueued=ms;
    if(this.queue.length>=12 || this.bytes+data.length>192*1024) {
      this.invalidate();this.pressure();
    }
    this.queue.push({data,ms});
    this.bytes+=data.length;
    if(!this.running) void this.drain();
  }

  private invalidate() {
    this.generation++;
    this.queue=[];this.bytes=0;
    this.pixels=null;this.reference=-1;this.mode=null;
    this.resetVideo();
  }

  close() {
    this.closed=true;
    this.invalidate();
  }

  private async drain() {
    this.running=true;
    try {
      while(!this.closed && this.queue.length) {
        const {data,ms}=this.queue.shift()!;
        this.bytes-=data.length;
        const generation=this.generation;
        try {await this.consume(data,ms,generation);}
        catch {if(this.generation===generation){this.invalidate();this.pressure();}}
      }
    } finally {this.running=false;}
  }

  private async consume(data:Uint8Array, ms:number, generation:number) {
    const kind=data[3];
    if(kind<2) {
      if((data[4]&1)!==kind || (kind===1 && this.mode!=="motion")) return;
      if(this.mode!=="motion"){this.resetVideo();this.mode="motion";this.pixels=null;this.reference=-1;}
      this.motion(data.subarray(4),ms);
      return;
    }
    if(data.length<header) throw Error("Короткая запись.");
    const v=new DataView(data.buffer,data.byteOffset,data.byteLength);
    const w=v.getUint16(4),h=v.getUint16(6),parent=v.getUint32(8),dy=v.getInt16(12);
    const x=v.getUint16(14),y=v.getUint16(16),rw=v.getUint16(18),rh=v.getUint16(20);
    const key=kind===2 || kind===4 || kind===6;
    if(!this.sizes.has(w+"x"+h) || Math.abs(dy)>32 || Math.abs(dy)>=h || x+rw>w || y+rh>h ||
       Boolean(rw)!==Boolean(rh) || Boolean(rw)!==(data.length>header) || (!rw && (x||y)) ||
       (key && (parent!==anchor || dy!==0 || x!==0 || y!==0 || rw!==w || rh!==h))) throw Error("Границы области.");
    if(!key && (this.mode!=="exact" || parent!==this.reference || parent>=ms || this.width!==w || this.height!==h)) {
      this.reference=-1;return;
    }
    const patch=rw?await inflatePixels(data.subarray(header),rw*rh*3):null;
    if(generation!==this.generation || this.closed) return;
    if(this.mode!=="exact"){this.resetVideo();this.mode="exact";}
    if(key) this.pixels=new Uint8Array(w*h*4);
    const pixels=this.pixels!;
    const stride=w*4;
    if(dy>0){pixels.copyWithin(dy*stride,0,(h-dy)*stride);pixels.fill(0,0,dy*stride);}
    else if(dy<0){pixels.copyWithin(0,-dy*stride);pixels.fill(0,(h+dy)*stride);}
    if(dy){
      const start=dy>0?0:(h+dy)*stride;
      for(let i=start+3;i<start+Math.abs(dy)*stride;i+=4)pixels[i]=255;
    }
    if(patch) {
      if(kind===4 || kind===5) {
        for(let row=0;row<rh;row++){
          const start=row*rw*3,end=start+rw*3;
          for(let i=start+3;i<end;i++)patch[i]+=patch[i-3];
        }
      } else if(kind===6 || kind===7) {
        for(let i=rw*3;i<patch.length;i++)patch[i]+=patch[i-rw*3];
      }
      let read=0;
      for(let row=0;row<rh;row++){
        let write=((y+row)*w+x)*4;
        for(let col=0;col<rw;col++,write+=4) {
          if(kind===9){
            pixels[write]^=patch[read++];pixels[write+1]^=patch[read++];pixels[write+2]^=patch[read++];
          } else {
            pixels[write]=patch[read++];pixels[write+1]=patch[read++];pixels[write+2]=patch[read++];
          }
          pixels[write+3]=255;
        }
      }
    }
    this.width=w;this.height=h;this.reference=ms;
    this.show(new VideoFrame(pixels,{format:"RGBA",codedWidth:w,codedHeight:h,timestamp:ms*1000,
      colorSpace:{primaries:"bt709",transfer:"iec61966-2-1",matrix:"rgb",fullRange:true}}));
  }
}
