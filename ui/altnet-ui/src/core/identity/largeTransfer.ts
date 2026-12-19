import {workspaceRecords} from "../nativeWorkspaceRecords";
import {MAX_FILE,PART,STREAM_LIMIT,type Descriptor,type FileKind} from "./attachmentCrypto";
import type {Profile} from "./accountService";
import type {Peer} from "../communities/rooms";
import type {Progress} from "./fileTransfer";

export const streamAccept=",video/mp4,video/webm,.mp4,.webm";
export const largeFile=(f:File)=>f.size>MAX_FILE||/\.(webm|mp4)$/i.test(f.name);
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
      const kind=file.name.split(".").at(-1)?.toLowerCase();
      if(!kind||!["txt","webm","mp4"].includes(kind)||file.size>STREAM_LIMIT||
        file.type!==(kind==="txt"?"text/plain":"video/"+kind))
        throw Error("Для больших вложений доступны TXT, MP4 и WebM до 3 ГиБ.");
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
    async preview(input:Uint8Array<ArrayBuffer>){
      if(!input.length||input.length>4*1024**2)throw Error();
      for(let pos=0;pos<input.length;pos+=8*PART)
        await write(input.buffer.slice(pos,Math.min(input.length,pos+8*PART)));
      const reply=await command("poll") as {size:number};
      const n=reply?.size;
      if(!Number.isSafeInteger(n)||n<=0||n>4*1024**2)throw Error();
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
