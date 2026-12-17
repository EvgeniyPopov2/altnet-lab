import { workspaceRecords } from "../nativeWorkspaceRecords";
import { prepareAttachment } from "../security/cdr";
import { accountService, type Profile } from "./accountService";
import { fileDigest, kinds, PART, type Descriptor, type FileKind } from "./attachmentCrypto";

export type Offer = Descriptor & {header:string; count:number; saved:boolean; paused:boolean; sent:boolean};
type Action = "send"|"inbox"|"outbox"|"list"|"pull"|"append"|"start"|"resume"|"pause"|"forget"|"read";
export type Stage = "prepare"|"encrypt"|"check"|"receive"|"restore";
export type Progress = (stage:Stage,current?:number,total?:number)=>void;
const kindsByType = (type:string) => (Object.keys(kinds) as FileKind[]).find(k=>kinds[k]===type);
const decoder=new TextDecoder("utf-8",{fatal:true});

export function fileTransfer(profile:Profile,issuer:string,device:string,signal:AbortSignal) {
  const {check,box}=accountService.fileContact(profile,issuer,device);
  const api=workspaceRecords();
  if(!api?.linuxSites)throw Error("Для передачи нужен установленный клиент Ubuntu.");
  const guard=()=>{signal.throwIfAborted();check();};
  async function call(action:Action,details:Record<string,unknown>={}){
    guard();
    const [result]=await api!.batch("contact-attachments",[{op:"attachment",key:action,
      value:{...details,profile,issuer,device}}]);
    guard();
    if(!(result instanceof ArrayBuffer)||result.byteLength>PART+16||!result.byteLength)throw Error("Неверный ответ.");
    return result;
  }
  async function update(action:Action,details:Record<string,unknown>){
    if(decoder.decode(await call(action,details))!=="ok")throw Error("Не удалось сохранить часть.");
  }
  async function list(action:"inbox"|"outbox"|"list"){
    const rows:unknown=JSON.parse(decoder.decode(await call(action)));
    if(!Array.isArray(rows)||rows.length>16)throw Error("Неверный список.");
    const items:Offer[]=[];
    for(const row of rows){
      try{
        const {id,header}=row;
        if(typeof id!=="string"||items.some(x=>x.id===id))continue;
        const meta=await box.inspect(id,header,action==="outbox");
        const saved=action!=="list",count=saved?row.count:0;
        if(!Number.isSafeInteger(count)||count<0||count>Math.ceil(meta.size/PART))continue;
        items.push({...meta,header,saved,count,paused:saved&&row.paused===true,sent:action==="outbox"});
      }catch{guard();} // Просроченный или поддельный конверт не скрывает остальные.
    }
    guard();
    return items;
  }
  return {
    list,
    pause:(id:string)=>update("pause",{id}),
    forget:(id:string)=>update("forget",{id}),
    async send(file:File,progress:Progress){
      guard();
      progress("prepare");
      const {file:copy}=await prepareAttachment(file);
      guard();
      const kind=kindsByType(copy.type);
      if(!kind)throw Error("Тип файла не поддерживается.");
      progress("encrypt");
      const raw=new Uint8Array(await copy.arrayBuffer());
      try{
        const encrypted=await box.encode(raw,kind);
        await update("send",encrypted);
      }finally{raw.fill(0);}
    },
    async receive(offer:Offer,progress:Progress){
      guard();
      const {id,header}=offer;
      const meta=await box.inspect(id,header,false);
      const decrypt=await box.reader(meta);
      const total=Math.ceil(meta.size/PART);
      if(offer.saved)await update("resume",{id});
      else await update("start",{id,header});
      const data=new Uint8Array(meta.size);
      try{
        for(let part=0;part<total;part++){
          const cached=part<offer.count;
          progress(cached?"restore":"receive",part,total);
          const encrypted=await call(cached?"read":"pull",{id,part});
          const plain=await decrypt(part,encrypted);
          try{
            guard();
            if(!cached)await update("append",{id,part,bytes:encrypted});
            data.set(plain,part*PART);
          }finally{plain.fill(0);}
          progress(cached?"restore":"receive",part+1,total);
        }
        if(await fileDigest(data)!==meta.cid)throw Error("Контрольная сумма вложения не совпадает.");
        guard();
        progress("check",total,total);
        // Входящий файл никогда не становится ссылкой на скачивание до локальной
        // проверки. Сканирование и пересборка выполняются даже при полном кэше.
        const [clean]=await api.batch("document-cdr",[{op:"sanitize",key:meta.kind,value:data.buffer}]);
        guard();
        if(clean==="blocked")throw Error("Проверка отклонила вложение. Файл не выдан.");
        if(!(clean instanceof ArrayBuffer)||!clean.byteLength||clean.byteLength>10*1024*1024)
          throw Error("Нет подтверждения локальной проверки. Проверьте базы ClamAV.");
        return new File([clean],"altnet-"+id.slice(0,8)+"."+meta.kind,{type:kinds[meta.kind],lastModified:0});
      }finally{if(data.byteLength)data.fill(0);}
    }
  };
}
