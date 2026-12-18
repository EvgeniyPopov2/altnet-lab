import {choose,sample,trusted,type Candidate} from "./custodians";
import {streamFile,largeFile} from "./largeTransfer";
import { workspaceRecords } from "../nativeWorkspaceRecords";
import { prepareAttachment, requireCleanAttachment } from "../security/cdr";
import { accountService, type Profile } from "./accountService";
import { digest } from "./accountCrypto";
import type { Peer } from "../communities/rooms";
import { MAX_FILE, STREAM_LIMIT, fileDigest, kinds, PART, type Descriptor, type FileKind } from "./attachmentCrypto";

export type ContactDevice=Peer&{label:string};
export function helperDevices(profile:Profile,exclude:string[]):ContactDevice[]{
  const account=accountService.getSnapshot();
  return account.profiles?.[profile].contacts.flatMap(c=>
    exclude.includes(c.id)||account.reputation?.[profile].some(m=>m.kind==="person"&&m.id===c.id&&m.mark==="blocked")?
      []:c.devices.filter(d=>!d.revoked).map(d=>({id:c.id,device:d.id,label:c.callsign+" · "+d.label+" · "+d.id.slice(0,6)})))??[];
}

export type Offer = Descriptor & {header:string; count:number; saved:boolean; paused:boolean; sent:boolean;helpers?:string[];sources?:Peer[];helper?:string;proof?:string};
type Action = "send"|"inbox"|"outbox"|"list"|"pull"|"append"|"start"|"resume"|"pause"|"forget"|"read"|"offers"|"proof"|"pick"|"keep"|"held"|"drop"|"seal"|"capacity"|"index"|"begin"|"stage"|"commit";
export type Deposit={automatic?:boolean;id:string;size:number;target:string;header:string;until:number;digest:string};
export type Held={id:string;size:number;until:number;complete:boolean;count:number};
const hash=(v:unknown)=>typeof v==="string"&&/^[a-f0-9]{64}$/.test(v);
export const peerTag=(p:Peer)=>digest("AltNet attachment peer v1:"+p.id+":"+p.device);
const unit=PART+16;
export type Stage = "prepare"|"encrypt"|"check"|"receive"|"restore";
export type Progress = (stage:Stage,current?:number,total?:number)=>void;
const kindsByType = (type:string) => (Object.keys(kinds) as FileKind[]).find(k=>kinds[k]===type);
const decoder=new TextDecoder("utf-8",{fatal:true});

export function fileTransfer(profile:Profile,issuer:string,device:string,signal:AbortSignal,scope="dm",helper?:Peer,automatic=false) {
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
  const pool=()=>helperDevices(profile,[issuer]).filter(p=>trusted(profile,p));
  async function remote(peer:Peer,action:Action,details:Record<string,unknown>={}){
    const auth=accountService.fileContact(profile,peer.id,peer.device);
    const valid=()=>{guard();auth.check();if(!trusted(profile,peer))throw Error();};
    valid();
    const [result]=await api!.batch("contact-attachments",[{op:"attachment",key:action,
      value:{...details,profile,issuer:peer.id,device:peer.device}}]);
    valid();
    if(!(result instanceof ArrayBuffer)||result.byteLength>unit*Number(details.span??1)||!result.byteLength)throw Error();
    return result;
  }
  async function assign(size:number,id:string){
    if(helper)return {helpers:[await peerTag(helper)]};
    if(!automatic)return {};
    const candidates:Candidate[]=[];
    const shortlist=sample(pool(),id);
    for(let i=0;i<shortlist.length;i+=2){
      await Promise.all(shortlist.slice(i,i+2).map(async p=>{
        try{
          const start=performance.now();
          const cap=Number(decoder.decode(await remote(p,"capacity")));
          if(cap>0&&cap<=4096)candidates.push({...p,capacity:cap*1048576,latency:performance.now()-start});
        }catch{guard();}
      }));
      if(choose(candidates,size).length===2)break;
    }
    const selected=choose(candidates,size).filter(p=>trusted(profile,p));
    return {automatic:true,helpers:await Promise.all(selected.map(peerTag))};
  }
  async function directory(){
    const rows:{id:string;header:string;source:Peer}[]=[];
    for(const p of sample(pool(),issuer+device+Math.floor(Date.now()/60000))){
      try{
        const items=JSON.parse(decoder.decode(await remote(p,"index")));
        if(Array.isArray(items)&&items.length<=32)for(const item of items){
          if(typeof item?.id==="string"&&hash(item.id)&&typeof item.header==="string"&&item.header.length<=4096)
            rows.push({id:item.id,header:item.header,source:p});
        }
      }catch{guard();}
    }
    return rows;
  }
  async function* blocks(id:string,from:number,total:number,copy=false,sources:Peer[]=[]){
    const origin=await peerTag({id:issuer,device});
    const options=sources.slice();
    for(let part=from;part<total;){
      const span=Math.min(profile==="anon"||total>342?8:1,total-part);
      const via=!copy&&!!helper;
      const req={id,part,...(span>1?{span}:{})};
      let data:ArrayBuffer;
      if(!copy&&automatic&&options.length){
        try{data=await remote(options[0],"pull",{...req,origin});}
        catch{guard();options.shift();continue;}
      }else data=await call(copy?"pick":"pull",{...req,...(via?{origin}:{})},via);
      if(Math.ceil(data.byteLength/unit)!==span)throw Error("Неполный ответ.");
      guard();
      yield {data,span,part};
      part+=span;
    }
  }
  async function list(action:"inbox"|"outbox"|"list",direct=false):Promise<Offer[]>{
    const via=action==="list"&&!!helper;
    const index=!direct&&automatic&&action==="list"?await directory():[];
    const rows:unknown=index.length?index:JSON.parse(decoder.decode(await call(action,via?{origin:await peerTag({id:issuer,device})}:{},via)));
    if(!Array.isArray(rows)||rows.length>(index.length?192:16))throw Error("Неверный список.");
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
        const job=outgoing&&hash(row.helper)&&hash(row.digest)?{helper:row.helper,proof:row.digest,
          helpers:Array.isArray(row.helpers)?row.helpers.filter(hash).slice(0,2):[row.helper]}:{};
        const sources=index.filter(r=>r.id===id&&r.header===header).map(r=>r.source);
        items.push({...meta,header,...(sources.length?{sources}:{}),saved,count,paused:saved&&row.paused===true,sent:outgoing,...job});
      }catch{guard();} // Просроченный или поддельный конверт не скрывает остальные.
    }
    guard();
    if(index.length&&!items.length)return list(action,true);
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
        !Number.isSafeInteger(r.size)||r.size<=16||r.size>STREAM_LIMIT+16384*16))throw Error("Неверное поручение.");
      return rows;
    },
    async held(announce=false):Promise<Held[]>{
      return JSON.parse(decoder.decode(await call("held",{automatic:announce&&trusted(profile,{id:issuer,device})})));
    },
    drop:(id:string)=>update("drop",{id}),
    async keep(r:Deposit,progress:Progress,auto=false){
      const {id,header,digest,target,until,size}=r;
      let part=Number(decoder.decode(await call("keep",{id,header,digest,target,until,size,automatic:auto})));
      const total=Math.ceil(size/unit);
      if(!Number.isInteger(part)||part<0||part>total)throw Error("Неверное смещение.");
      progress("receive",part,total);
      for await(const chunk of blocks(id,part,total,true)){
        if(auto&&!trusted(profile,{id:issuer,device}))throw Error();
        await update("seal",{id,part,bytes:chunk.data,automatic:auto});
        part+=chunk.span;
        progress("receive",part,total);
      }
    },
    async proofs(offer:Offer){
      let count=0;
      for(const p of pool()){
        if(!offer.helpers?.includes(await peerTag(p)))continue;
        try{if(decoder.decode(await remote(p,"proof",{id:offer.id}))===offer.proof)count++;}catch{guard();}
      }
      return count;
    },
    async confirmed(offer:Offer){
      if(!helper||!offer.sent||!offer.proof||!offer.helpers?.includes(await peerTag(helper)))return false;
      return decoder.decode(await call("proof",{id:offer.id},true))===offer.proof;
    },
    async send(file:File|undefined,progress:Progress,caption="",prepared?:File){
      guard();
      if(!file&&!caption.trim())throw Error("Пустое сообщение.");
      progress("prepare");
      const delivery=scope!=="dm"||caption?{scope,caption,note:!file}:undefined;
      if(file&&largeFile(file)){
        const flow=streamFile(profile,{id:issuer,device},guard);
        let draft="";
        try{
          const clean=await flow.prepare(file,progress);
          const {size,kind,cid}=clean;
          const writer=await box.writer(size,cid,kind,delivery);
          const {id,header}=writer;
          const total=Math.ceil(size/PART),wire=size+16*total;
          const job=await assign(wire,id);
          await update("begin",{id,header,size:wire});
          draft=id;
          for(let part=0;part<total;part+=8){
            progress("encrypt",part,total);
            const bytes=await flow.read();
            try{await update("stage",{id,part,bytes:await writer.encrypt(bytes)});}
            finally{bytes.fill(0);}
          }
          await update("commit",{id,...job});
          draft="";
          return id;
        }finally{
          await flow.close();
          if(draft)try{await update("forget",{id:draft});}catch{/* Временная запись истечёт сама. */}
        }
      }
      const copy=file?(prepared??(await prepareAttachment(file,true)).file):undefined;
      guard();
      if(copy)requireCleanAttachment(copy);
      const kind=copy?kindsByType(copy.type):"txt";
      if(!kind)throw Error("Тип файла не поддерживается.");
      progress("encrypt");
      const raw=copy?new Uint8Array(await copy.arrayBuffer()):new Uint8Array([0]);
      try{
        const encrypted=await box.encode(raw,kind,delivery);
        await update("send",{...encrypted,...await assign(encrypted.bytes.byteLength,encrypted.id)});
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
      const streaming=meta.size>MAX_FILE||meta.kind==="webm";
      const stream=streaming?streamFile(profile,{id:issuer,device},guard):null;
      const data=new Uint8Array(stream?0:meta.size);
      let keep=false;
      try{
        if(stream)await stream.start(meta);
        const sources=automatic&&offer.count<total?(offer.sources??(await directory()).filter(r=>r.id===id&&r.header===header).map(r=>r.source)):[];
        const network=blocks(id,offer.count,total,false,sources);
        for(let part=0;part<total;){
          const cached=part<offer.count;
          progress(cached?"restore":"receive",part,total);
          const span=cached?Math.min(stream?8:1,offer.count-part):0;
          const batch=cached?{data:await call("read",{id,part,...(span>1?{span}:{})}),span}: (await network.next()).value;
          if(!batch)throw Error("Не хватает частей.");
          const decoded=new Uint8Array(Math.min(batch.span*PART,meta.size-part*PART));
          try{
            for(let i=0;i<batch.span;i++){
              const plain=await decrypt(part+i,batch.data.slice(i*unit,(i+1)*unit));
              try{decoded.set(plain,i*PART);}finally{plain.fill(0);}
            }
            guard();
            if(!cached)await update("append",{id,part,bytes:batch.data});
            if(stream)await stream.write(decoded.buffer);
            else data.set(decoded,part*PART);
          }finally{if(decoded.byteLength)decoded.fill(0);}
          part+=batch.span;
          progress(cached?"restore":"receive",part,total);
        }
        if(stream){
          progress("check");
          const result=await stream.finish();
          guard();
          keep=true;
          return result;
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
      }finally{if(stream&&!keep)await stream.close();if(data.byteLength)data.fill(0);}
    }
  };
}
