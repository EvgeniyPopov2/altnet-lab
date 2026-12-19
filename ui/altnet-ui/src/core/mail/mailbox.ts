import {accountService,type Profile} from "../identity/accountService";
import {fileTransfer,helperDevices,type Offer} from "../identity/fileTransfer";
import type {ReadSlots} from "../identity/rangeReader";
import {PART} from "../identity/attachmentCrypto";
import {checkLetter,recipient,validId,type Letter,type Draft} from "./letter";

export type Row=Letter&{id:string;issuer:string;device:string;sent:boolean;read:boolean;expires:number};
type Book={v:1;owner:string;device:string;rows:Row[];deleted:Record<string,number>;draft?:Draft};
export type CheckResult={added:number;failed:number;direct:boolean};
const week=7*86400000;
export const sentAt=(row:Row)=>row.expires-week;
function validate(book:Book,owner:string,device:string){
  if(book?.v!==1||book.owner!==owner||book.device!==device||!Array.isArray(book.rows)||
    typeof book.deleted!=="object"||!book.deleted||Array.isArray(book.deleted)||
    Object.entries(book.deleted).some(([id,t])=>!validId(id)||!Number.isSafeInteger(t))||
    new Set(book.rows.map(r=>r.id)).size!==book.rows.length)throw Error("Архив не соответствует устройству.");
  for(const r of book.rows){
    checkLetter(r);
    if(!validId(r.id)||!validId(r.issuer)||!validId(r.device)||!Number.isSafeInteger(r.expires)||
      typeof r.sent!=="boolean"||typeof r.read!=="boolean")throw Error("Проверьте архив почты.");
  }
  const d=book.draft;
  if(d&&(![d.subject,d.text,d.address,d.device].every(s=>typeof s==="string")||d.subject.length>160||
     d.text.length>24000||d.address.length>120||d.device&&!validId(d.device)))throw Error("Повреждён черновик.");
}
export async function openMail(profile:Profile,owner:string,device:string,signal:AbortSignal,notify:(b:Book)=>void,slots?:ReadSlots){
  const archive=await accountService.mailArchive(profile,owner,device,signal);
  let book:Book=archive.data===null?{v:1,owner,device,rows:[],deleted:{}}:JSON.parse(archive.data);
  validate(book,owner,device);
  archive.check();
  notify(book);
  let writing=Promise.resolve();
  function update(edit:(b:Book)=>Book){
    const job=writing.then(async()=>{
      archive.check();
      const next=edit(book);
      if(next===book)return;
      next.deleted=Object.fromEntries(Object.entries(next.deleted).filter(([,until])=>until>Date.now()));
      validate(next,owner,device);
      await archive.save(JSON.stringify(next));
      archive.check();
      book=next;
      notify(book);
    });
    writing=job.catch(()=>{});
    return job;
  }
  function budget(){
    if(slots?.()===0)throw Error("Проверка почты приостановлена сетевым центром.");
  }
  function peer(issuer:string,target:string){
    archive.check();
    if(!helperDevices(profile,[]).some(p=>p.id===issuer&&p.device===target))throw Error("Добавьте проверенный контакт и выберите действующее устройство.");
    return fileTransfer(profile,issuer,target,signal,"mail",undefined,true,slots);
  }
  const known=(id:string)=>!!book.deleted[id]||book.rows.some(r=>r.id===id);
  const append=(row:Row,clear?:Draft)=>update(b=>known(row.id)?b:
    {...b,rows:[row,...b.rows].sort((a,b)=>b.expires-a.expires),draft:clear&&b.draft?.address===clear.address&&b.draft.device===clear.device&&b.draft.subject===clear.subject&&b.draft.text===clear.text?undefined:b.draft});
  return {
    snapshot:()=>book,
    save:(draft?:Draft)=>update(b=>({...b,draft})),
    mark:(id:string)=>update(b=>({...b,rows:b.rows.map(r=>r.id===id?{...r,read:true}:r)})),
    async remove(row:Row){
      await update(b=>({...b,rows:b.rows.filter(r=>r.id!==row.id),deleted:{...b.deleted,[row.id]:row.expires}}));
      if(row.expires>Date.now()){
        try{await peer(row.issuer,row.device).forget(row.id);}
        catch{throw Error("Удалено из архива. Зашифрованная очередь может сохраниться до конца срока.");}
      }
    },
    async send(draft:Draft,files:File[],saved?:Draft){
      budget();
      const issuer=recipient(profile,draft.address),target=draft.device;
      const api=peer(issuer,target);
      const {id,letter}=await api.sendLetter(draft.subject,draft.text,files);
      // После записи в нативную очередь сбой архива не должен вызывать повторную отправку.
      archive.check();
      try{
        const offer=(await api.list("outbox")).find(o=>o.id===id);
        if(!offer)throw Error();
        await append({...letter,id,issuer,device:target,read:true,sent:true,expires:offer.expires},saved);
        return {id,helpers:offer.helpers?.length??0,archived:true};
      }catch{
        archive.check();
        return {id,helpers:0,archived:false};
      }
    },
    async proof(row:Row){
      budget();
      if(!row.sent)throw Error();
      const api=peer(row.issuer,row.device);
      const offer=(await api.list("outbox")).find(o=>o.id===row.id);
      if(!offer)throw Error("Письмо уже недоступно для выдачи.");
      const required=offer.hashes?.length===6?4:offer.hashes?.length===3?2:1;
      const copies=await api.proofs(offer);
      archive.check();
      return {copies,required,assigned:!!offer.helpers?.length};
    },
    async file(row:Row,index:number){
      if(row.sent||row.expires<=Date.now())throw Error("Срок вложения истёк.");
      const api=peer(row.issuer,row.device);
      const offer=(await api.list("inbox")).find(o=>o.id===row.id);
      if(!offer)throw Error("Конверт не найден.");
      const {file}=await api.readLetter(offer,index);
      archive.check();
      if(!file||!book.rows.some(r=>r.id===row.id))throw Error();
      return file;
    },
    async poll(issuer:string,target:string):Promise<CheckResult>{
      const api=peer(issuer,target);
      budget();
      const result={added:0,failed:0,direct:false};
      const incoming=await api.list("inbox");
      const outgoing=await api.list("outbox");
      for(const offer of outgoing){
        if(!known(offer.id)){
          const letter=await api.sentLetter(offer);
          await append({...letter,id:offer.id,issuer,device:target,read:true,sent:true,expires:offer.expires});
        }
      }
      async function receive(offers:Offer[]){
        for(const entry of offers){
          budget();
          if(known(entry.id))continue;
          const local=incoming.find(o=>o.id===entry.id);
          if(local?.paused||local&&local.header!==entry.header)continue;
          let letter:Letter;
          try{
            ({letter}=await api.readLetter(local?{...local,sources:entry.sources}:entry));
          }catch{archive.check();result.failed++;continue;}
          await append({...letter,id:entry.id,issuer,device:target,read:false,sent:false,expires:entry.expires});
          result.added++;
        }
      }
      // Сначала восстанавливаем записанное до перезапуска, затем спрашиваем хранителей.
      await receive(incoming.filter(o=>o.count===Math.ceil(o.size/PART)));
      budget();
      await receive(await api.list("list","keepers"));
      budget();
      let direct:Offer[];
      try{direct=await api.list("list",true);}
      catch{archive.check();return result;}
      result.direct=true;
      await receive(direct);
      return result;
    }
  };
}
export type MailSession=Awaited<ReturnType<typeof openMail>>;
export type MailBook=ReturnType<MailSession["snapshot"]>;
