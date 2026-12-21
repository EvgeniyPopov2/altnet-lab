import {workspaceRecords} from "../nativeWorkspaceRecords";
import {MAX_FILE,PART,STREAM_LIMIT,type Descriptor,type FileKind} from "./attachmentCrypto";
import type {Profile} from "./accountService";
import type {Peer} from "../communities/rooms";
import type {Progress} from "./fileTransfer";

const mediaTypes:Record<string,string[]>={
  mp4:["video/mp4"],webm:["video/webm","audio/webm"],mkv:["video/x-matroska","video/matroska"],
  avi:["video/x-msvideo","video/avi","video/msvideo"],mp3:["audio/mpeg","audio/mp3"],m4a:["audio/mp4","audio/x-m4a","audio/m4a"],
  ogg:["audio/ogg","application/ogg"],opus:["audio/ogg","audio/opus"],wav:["audio/wav","audio/x-wav","audio/wave"],
  flac:["audio/flac","audio/x-flac"],aac:["audio/aac","audio/x-aac"]
};
export const streamAccept=",video/mp4,video/webm,."+Object.keys(mediaTypes).join(",.");
const ext=(f:File)=>f.name.split(".").at(-1)?.toLowerCase()??"";
export const playable=(f:File)=>Object.hasOwn(mediaTypes,ext(f));
export const musicFile=(f:File)=>playable(f)&&(!["mkv","mp4","avi","webm"].includes(ext(f))||f.type==="audio/webm");
export const largeFile=(f:File)=>f.size>MAX_FILE||playable(f);
export type LocalSave={name:string;size:number;save:()=>Promise<string>;close:()=>Promise<void>};
type Checked={kind:FileKind;size:number;cid:string};

export function streamFile(profile:Profile,peer:Peer,guard:()=>void){
  const token=Array.from(crypto.getRandomValues(new Uint8Array(32)),x=>x.toString(16).padStart(2,"0")).join("");
  async function command(phase:string,request:Record<string,unknown>={}){
    if(phase!=="close")guard();
    const [value]=await workspaceRecords()!.batch("contact-attachments",[{op:"attachment",key:"flow",
      value:{profile,issuer:peer.id,device:peer.device,id:token,phase,...request}}]);
    if(phase!=="close")guard();
    return value;
  }
  async function close(){try{await command("close");}catch{/* При блокировке процесс завершает клиент. */}}
  async function write(bytes:ArrayBuffer){await command("write",{bytes});}
  async function checked():Promise<Checked>{
    for(;;){
      const reply=await command("poll") as Checked&{working?:boolean};
      if(!reply?.working){
        if(!reply||!Number.isSafeInteger(reply.size)||reply.size<=0||reply.size>STREAM_LIMIT||
          !["txt","webm","film"].includes(reply.kind)||!/^cidv1-sha256-[a-f0-9]{64}$/.test(reply.cid))throw Error("Проверка отклонила файл.");
        return reply;
      }
      await new Promise(resolve=>setTimeout(resolve,700));
    }
  }
  return {
    close,write,
    async prepare(file:File,progress:Progress,vod=false){
      const kind=ext(file);
      if(!file.size||file.size>STREAM_LIMIT||(kind==="txt"?file.type!=="text/plain":
        !playable(file)||!!file.type&&file.type!=="application/octet-stream"&&!mediaTypes[kind].includes(file.type)))
        throw Error("Проверьте тип файла и размер до 3 ГиБ.");
      vod=playable(file)&&(vod||musicFile(file)||kind==="mkv"||kind==="avi");
      await command("open",{size:file.size,kind,receive:false,...(vod?{vod}:{} )});
      for(let pos=0;pos<file.size;pos+=8*PART){
        guard();
        await write(await file.slice(pos,pos+8*PART).arrayBuffer());
        progress("prepare",Math.min(file.size,pos+8*PART),file.size);
      }
      progress("check");
      return checked();
    },
    async read(){
      const raw=await command("read");
      if(!(raw instanceof ArrayBuffer)||raw.byteLength>8*PART||!raw.byteLength)throw Error();
      return new Uint8Array(raw);
    },
    async beginPreview(){
      await command("open",{size:1,kind:"clip",receive:false});
    },
    async preview(input:Uint8Array<ArrayBuffer>,text=false){
      if(!input.length||input.length>16*1024**2)throw Error();
      for(let pos=0;pos<input.length;pos+=8*PART)
        await write(input.buffer.slice(pos,Math.min(input.length,pos+8*PART)));
      const reply=await command("poll",text?{text:true}:{}) as {size:number};
      const n=reply?.size;
      if(!Number.isSafeInteger(n)||n<=0||n>16*1024**2)throw Error();
      const out=new Uint8Array(n);
      for(let pos=0;pos<n;){
        const b=await this.read();
        if(b.length>n-pos)throw Error();
        out.set(b,pos);
        pos+=b.length;
        b.fill(0);
      }
      return out;
    },
    async start({kind,size,cid}:Descriptor){await command("open",{kind,size,cid,receive:true});},
    async finish():Promise<LocalSave>{
      const result=await checked();
      return {close,size:result.size,name:"altnet."+result.kind,async save(){
        const reply=await command("save") as {name:string};
        if(!/^altnet-[0-9a-f]{16}\.(txt|webm)$/.test(reply.name))throw Error();
        return reply.name;
      }};
    }
  };
}
