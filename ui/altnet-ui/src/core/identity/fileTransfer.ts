import { workspaceRecords } from "../nativeWorkspaceRecords";
import { prepareAttachment, requireCleanAttachment } from "../security/cdr";
import { accountService, type Profile } from "./accountService";
import { digest } from "./accountCrypto";
import type { Peer } from "../communities/rooms";
import { MAX_FILE, fileDigest, kinds, PART, type Descriptor, type FileKind } from "./attachmentCrypto";

export type ContactDevice=Peer&{label:string};
export function helperDevices(profile:Profile,exclude:string[]):ContactDevice[]{
  const account=accountService.getSnapshot();
  return account.profiles?.[profile].contacts.flatMap(c=>
    exclude.includes(c.id)||account.reputation?.[profile].some(m=>m.kind==="person"&&m.id===c.id&&m.mark==="blocked")?
      []:c.devices.filter(d=>!d.revoked).map(d=>({id:c.id,device:d.id,label:c.callsign+" · "+d.label+" · "+d.id.slice(0,6)})))??[];
}

export type Offer = Descriptor & {header:string; count:number; saved:boolean; paused:boolean; sent:boolean;helper?:string;proof?:string};
type Action = "send"|"inbox"|"outbox"|"list"|"pull"|"append"|"start"|"resume"|"pause"|"forget"|"read"|"offers"|"proof"|"pick"|"keep"|"held"|"drop"|"seal";
export type Deposit={id:string;size:number;target:string;header:string;until:number;digest:string};
export type Held={id:string;size:number;until:number;complete:boolean;count:number};
const hash=(v:unknown)=>typeof v==="string"&&/^[a-f0-9]{64}$/.test(v);
export const peerTag=(p:Peer)=>digest("AltNet attachment peer v1:"+p.id+":"+p.device);
const unit=PART+16;
export type Stage = "prepare"|"encrypt"|"check"|"receive"|"restore";
export type Progress = (stage:Stage,current?:number,total?:number)=>void;
const kindsByType = (type:string) => (Object.keys(kinds) as FileKind[]).find(k=>kinds[k]===type);
const decoder=new TextDecoder("utf-8",{fatal:true});

export function fileTransfer(profile:Profile,issuer:string,device:string,signal:AbortSignal,scope="dm",helper?:Peer) {
  const {check,box}=accountService.fileContact(profile,issuer,device);
  if(helper?.id===issuer)throw Error("Хранитель должен быть другим участником.");
  const backup=helper&&accountService.fileContact(profile,helper.id,helper.device);
  const api=workspaceRecords();
  if(!api?.linuxSites)throw Error("Для передачи нужен установленный клиент Ubuntu.");
  const guard=()=>{signal.throwIfAborted();check();backup?.check();};
  async function call(action:Action,details:Record<string,unknown>={},via=false){
    guard();
    const address=via?helper:{id:issuer,device};
    if(!address)throw Error("Не выбран хранитель.");
    const [result]=await api!.batch("contact-attachments",[{op:"attachment",key:action,
      value:{...details,profile,issuer:address.id,device:address.device}}]);
    guard();
    if(!(result instanceof ArrayBuffer)||result.byteLength>unit*Number(details.span??1)||!result.byteLength)throw Error("Неверный ответ.");
    return result;
  }
  async function update(action:Action,details:Record<string,unknown>){
    if(decoder.decode(await call(action,details))!=="ok")throw Error("Не удалось сохранить часть.");
  }
  // Пакет по Tor использует один поток. Каждая часть по-прежнему проверяется отдельно.
  async function* blocks(id:string,from:number,total:number,copy=false){
    for(let part=from;part<total;){
      const span=Math.min(profile==="anon"?8:1,total-part);
      const via=!copy&&!!helper;
      const origin=via?await peerTag({id:issuer,device}):undefined;
      const data=await call(copy?"pick":"pull",{id,part,...(span>1?{span}:{}),...(origin?{origin}:{})},via);
      if(Math.ceil(data.byteLength/unit)!==span)throw Error("Неполный ответ.");
      for(let pos=0;pos<span;pos++,part++){
        guard();
        yield data.slice(pos*unit,(pos+1)*unit);
      }
    }
  }
  async function list(action:"inbox"|"outbox"|"list"){
    const via=action==="list"&&!!helper;
    const rows:unknown=JSON.parse(decoder.decode(await call(action,via?{origin:await peerTag({id:issuer,device})}:{},via)));
    if(!Array.isArray(rows)||rows.length>16)throw Error("Неверный список.");
    const items:Offer[]=[];
    for(const row of rows){
      try{
        const {id,header}=row;
        if(typeof id!=="string"||items.some(x=>x.id===id))continue;
        const meta=await box.inspect(id,header,action==="outbox");
        if((meta.delivery?.scope??"dm")!==scope)continue;
        const saved=action!=="list",count=saved?row.count:0;
        if(!Number.isSafeInteger(count)||count<0||count>Math.ceil(meta.size/PART))continue;
        const outgoing=action==="outbox";
        const job=outgoing&&hash(row.helper)&&hash(row.digest)?{helper:row.helper,proof:row.digest}:{};
        items.push({...meta,header,saved,count,paused:saved&&row.paused===true,sent:outgoing,...job});
      }catch{guard();} // Просроченный или поддельный конверт не скрывает остальные.
    }
    guard();
    return items;
  }
  return {
    list,
    pause:(id:string)=>update("pause",{id}),
    forget:(id:string)=>update("forget",{id}),
    async remember(offer:Offer){
      const {id,header}=offer;
      const meta=await box.inspect(id,header,false);
      if(meta.delivery?.note&&scope==="dm")await update("start",{id,header});
    },
    async offers(){
      const rows:Deposit[]=JSON.parse(decoder.decode(await call("offers")));
      if(!Array.isArray(rows)||rows.length>16||rows.some(r=>!r||!hash(r.id)||!hash(r.digest)||!hash(r.target)||
        typeof r.header!=="string"||!/^[A-Za-z0-9._-]{64,4096}$/.test(r.header)||!Number.isSafeInteger(r.until)||
        !Number.isSafeInteger(r.size)||r.size<=16||r.size>MAX_FILE+342*16))throw Error("Неверное поручение.");
      return rows;
    },
    async held():Promise<Held[]>{
      return JSON.parse(decoder.decode(await call("held")));
    },
    drop:(id:string)=>update("drop",{id}),
    async keep(r:Deposit,progress:Progress){
      const {id,header,digest,target,until,size}=r;
      let part=Number(decoder.decode(await call("keep",{id,header,digest,target,until,size})));
      const total=Math.ceil(size/unit);
      if(!Number.isInteger(part)||part<0||part>total)throw Error("Неверное смещение.");
      progress("receive",part,total);
      for await(const bytes of blocks(id,part,total,true)){
        await update("seal",{id,part,bytes});
        progress("receive",++part,total);
      }
    },
    async confirmed(offer:Offer){
      if(!helper||!offer.sent||!offer.proof||offer.helper!==await peerTag(helper))return false;
      return decoder.decode(await call("proof",{id:offer.id},true))===offer.proof;
    },
    async send(file:File|undefined,progress:Progress,caption="",prepared?:File){
      guard();
      if(!file&&!caption.trim())throw Error("Пустое сообщение.");
      progress("prepare");
      const copy=file?(prepared??(await prepareAttachment(file,true)).file):undefined;
      guard();
      if(copy)requireCleanAttachment(copy);
      const kind=copy?kindsByType(copy.type):"txt";
      if(!kind)throw Error("Тип файла не поддерживается.");
      progress("encrypt");
      const raw=copy?new Uint8Array(await copy.arrayBuffer()):new Uint8Array([0]);
      try{
        const encrypted=await box.encode(raw,kind,scope!=="dm"||caption?{scope,caption,note:!copy}:undefined);
        await update("send",{...encrypted,...(helper?{helper:await peerTag(helper)}:{})});
        return encrypted.id;
      }finally{raw.fill(0);}
    },
    async receive(offer:Offer,progress:Progress){
      guard();
      const {id,header}=offer;
      const meta=await box.inspect(id,header,false);
      if((meta.delivery?.scope??"dm")!==scope||meta.delivery?.note)throw Error("Другая переписка.");
      const decrypt=await box.reader(meta);
      const total=Math.ceil(meta.size/PART);
      if(offer.saved)await update("resume",{id});
      else await update("start",{id,header});
      const data=new Uint8Array(meta.size);
      try{
        const network=blocks(id,offer.count,total);
        for(let part=0;part<total;part++){
          const cached=part<offer.count;
          progress(cached?"restore":"receive",part,total);
          const encrypted=cached?await call("read",{id,part}):(await network.next()).value;
          if(!encrypted)throw Error("Не хватает частей.");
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
        const [clean]=await api.batch("document-cdr",[{op:meta.size>10*1024*1024?"sanitize-transfer":"sanitize",key:meta.kind,value:data.buffer}]);
        guard();
        if(clean==="blocked")throw Error("Проверка отклонила вложение. Файл не выдан.");
        if(!(clean instanceof ArrayBuffer)||!clean.byteLength||clean.byteLength>MAX_FILE)
          throw Error("Нет подтверждения локальной проверки. Проверьте базы ClamAV.");
        return new File([clean],"altnet-"+id.slice(0,8)+"."+meta.kind,{type:kinds[meta.kind],lastModified:0});
      }finally{if(data.byteLength)data.fill(0);}
    }
  };
}
