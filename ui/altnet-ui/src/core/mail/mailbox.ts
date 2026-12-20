import {collectMail,mergeMail} from "../identity/deviceSpace";
import {accountService,type Profile} from "../identity/accountService";
import {fileTransfer,helperDevices,type Offer} from "../identity/fileTransfer";
import type {ReadSlots} from "../identity/rangeReader";
import {PART} from "../identity/attachmentCrypto";
import {checkMailRoutes,mailDelivery,type MailRoute} from "./routeDelivery";
import {checkSearches,mailDiscovery,type Search} from "./discovery";
import {loadNetwork,packNetwork,networkNames,type NetworkBook} from "./networkNames";
import {inspectRegistry,nameRegistry,registryGuard,type Registry} from "./nameRegistry";
import {validMailName} from "../identity/mailClaim";
import {address,checkLetter,destination,shortDestination,validId,type Letter,type Draft} from "./letter";

import {applyRules,canRespond,checkStorage,defaults,myBox,theirBox,uid,
  type Editing,type Mark,type Planned,type Settings,type Storage} from "./organizer";

export type Row=Letter&Mark&{id:string;issuer:string;device:string;sent:boolean;read:boolean;expires:number;delivered?:true};
type Pin={name:string;id:string};
type Target={id:string;box:string;alias?:string;display?:string;pinned:boolean};
type Book=Storage&{v:1;copies?:string[];registry?:Registry;network?:NetworkBook;routes:MailRoute[];searches:Search[];pins:Pin[];owner:string;device:string;rows:Row[];deleted:Record<string,number>};
export type CheckResult={added:number;failed:number;direct:boolean};
const week=7*86400000;
export const sentAt=(row:Row)=>row.expires-week;
function validate(book:Book,owner:string,device:string){
  if(book?.v!==1||book.owner!==owner||book.device!==device||!Array.isArray(book.rows)||
    book.copies!==undefined&&(!Array.isArray(book.copies)||book.copies.some(id=>!validId(id)))||
    typeof book.deleted!=="object"||!book.deleted||Array.isArray(book.deleted)||
    Object.entries(book.deleted).some(([id,t])=>!validId(id)||!Number.isSafeInteger(t))||
    new Set(book.rows.map(r=>r.id)).size!==book.rows.length)throw Error("Архив не соответствует устройству.");
  for(const r of book.rows){
    checkLetter(r);
    if(!validId(r.id)||!validId(r.issuer)||!validId(r.device)||!Number.isSafeInteger(r.expires)||
      typeof r.sent!=="boolean"||typeof r.read!=="boolean"||r.delivered!==undefined&&(r.delivered!==true||!r.sent))throw Error("Проверьте архив почты.");
  }
  if(!Array.isArray(book.pins)||book.pins.length>4096||
     book.pins.some(p=>!validMailName(p?.name)||!validId(p.id)||p.id===owner)||
     new Set(book.pins.map(p=>p.name)).size!==book.pins.length)throw Error("Проверьте закреплённые адреса.");
  checkStorage(book);
  checkMailRoutes(book.routes);
}
export async function openMail(profile:Profile,owner:string,device:string,signal:AbortSignal,notify:(b:Book)=>void,slots?:ReadSlots){
  const archive=await accountService.mailArchive(profile,owner,device,signal);
  const raw:Partial<Book>&{draft?:Draft}=archive.data===null?{v:1,owner,device,rows:[],deleted:{}}:JSON.parse(archive.data);
  const {draft,...data}=raw;
  const bookDefaults:Storage={settings:defaults(),drafts:[],plans:[],answered:{}};
  let book={...bookDefaults,pins:[],searches:[],routes:[],...data} as Book;
  book.settings={...{acceptSearch:false,relaySearch:false,chainSearch:false,chainMail:false,forwardMail:false,mailQuota:32},...book.settings};
  const network=await loadNetwork(profile,book.network);
  if(network)book.network=network;
  if(book.registry!==undefined)book.registry=await inspectRegistry(book.registry,profile);
  checkMailRoutes(book.routes);
  book.routes=book.routes.filter(r=>r.until>Date.now());
  checkSearches(book.searches,profile);
  book.searches=book.searches.filter(r=>r.question.until>Date.now());
  if(draft)book.drafts.push({...draft,key:uid(),updated:Date.now()});
  validate(book,owner,device);
  // При сбое в момент передачи неизвестно, успела ли служба сохранить конверт.
  book.plans=book.plans.map(p=>p.state==="sending"?{...p,state:"uncertain"}:p);
  archive.check();
  notify(book);
  let writing=Promise.resolve();
  let encoded:{source:NetworkBook;value:Awaited<ReturnType<typeof packNetwork>>}|undefined;
  let pendingEdit:Book|undefined;
  function update(edit:(b:Book)=>Book|Promise<Book>,remote=false){
    const job=writing.then(async()=>{
      archive.check();
      const next=await edit(book);
      archive.check();
      if(next===book)return;
      if(next.copies)next.copies=next.copies.filter(id=>next.rows.some(r=>r.id===id));
      next.deleted=Object.fromEntries(Object.entries(next.deleted).filter(([,until])=>until>Date.now()));
      next.routes=next.routes.filter(r=>r.until>Date.now());
      next.searches=next.searches.filter(r=>r.question.until>Date.now());
      checkSearches(next.searches,profile);
      validate(next,owner,device);
      if(next.network){
        if(!encoded||encoded.source!==next.network){
          encoded={source:next.network,value:await packNetwork(next.network)};
        }
        archive.check();
        await archive.save(JSON.stringify({...next,network:encoded.value}));
      }else await archive.save(JSON.stringify(next));
      archive.check();
      const before=book;
      book=next;
      notify(book);
      if(!remote&&accountService.deviceSpace){
        // Архив уже сохранён. Не повторяем отправку при сбое репликации.
        try{
          const from=pendingEdit??before;
          await accountService.deviceSpace(profile,(s,by)=>collectMail(s,by,next,from));
          pendingEdit=undefined;
        }catch{pendingEdit??=before;}
      }
    });
    writing=job.catch(()=>{});
    return job;
  }
  function budget(){
    if(slots?.()===0)throw Error("Проверка почты приостановлена сетевым центром.");
  }
  function peer(issuer:string,target:string,automatic=true){
    archive.check();
    if(!helperDevices(profile,[]).some(p=>p.id===issuer&&p.device===target))throw Error("Добавьте проверенный контакт и выберите действующее устройство.");
    return fileTransfer(profile,issuer,target,signal,"mail",undefined,automatic,slots);
  }
  const names=networkNames(profile,owner,()=>{archive.check();budget();},()=>book,update);
  const registry=nameRegistry({profile,self:{id:owner,device},signal,check:archive.check,snapshot:()=>book,update,slots});
  const discovery=mailDiscovery({profile,self:{id:owner,device},signal,check:archive.check,snapshot:()=>book,update,slots});
  const known=(id:string)=>!!book.deleted[id]||book.rows.some(r=>r.id===id);
  function lookup(value:string):Target{
    archive.check();
    const short=shortDestination(value);
    if(!short)return {...destination(profile,value),pinned:true};
    const {name,box}=short;
    const confirmed=registryGuard(book.network??book.registry,name);
    const matches=accountService.mailOwners(profile,owner,device,name).filter(m=>!confirmed||m.id===confirmed);
    if(matches.length>1)throw Error("Несколько владельцев имени. Сверьте ключ и укажите полный адрес.");
    const person=matches[0];
    if(!person||person.id===owner)throw Error("Нет проверенного получателя. Обновите полную карточку контакта в этом профиле.");
    const pin=book.pins.find(p=>p.name===name);
    if(pin&&pin.id!==person.id)throw Error("У имени сменился ключ. Отправка остановлена. Сверьте полный адрес.");
    if(book.settings.blocked.includes(person.id)||!helperDevices(profile,[]).some(p=>p.id===person.id))
      throw Error("Нет доступных устройств или контакт заблокирован.");
    return {id:person.id,box,alias:name,display:person.name,pinned:!!pin};
  }
  function pinAddress(value:string,expectedId:string){
    return update(b=>{
      const target=lookup(value);
      if(!target.alias||target.id!==expectedId)throw Error("Владелец изменился. Заново сверьте ключ.");
      return target.pinned?b:{...b,pins:[...b.pins,{name:target.alias,id:expectedId}]};
    });
  }
  function route(d:Draft){
    const target=lookup(d.address);
    if(!target.pinned||(target.alias||d.boundId)&&target.id!==d.boundId)
      throw Error("Сверьте получателя и закрепите ключ короткого адреса.");
    if(!validId(d.device)||d.from&&!book.settings.boxes.includes(d.from))throw Error("Проверьте ящик и устройство.");
    if(book.settings.blocked.includes(target.id))throw Error("Сначала разблокируйте контакт.");
    return {issuer:target.id,via:{from:d.from??"",to:target.box,reply:d.reply??"",auto:false}};
  }
  const append=(row:Row,saved?:Draft,archiveId?:string)=>update(b=>{
    if(known(row.id))return b;
    const r=applyRules(row,b.settings);
    const now=Date.now();
    const next={...b,rows:[r,...b.rows.map(item=>item.id===archiveId?{...item,folder:"archive" as const}:item)]
      .sort((a,b)=>b.expires-a.expires)};
    if(saved){
      const key=(saved as Editing).key;
      next.drafts=b.drafts.filter(d=>d.key!==key||d.updated!==(saved as Editing).updated);
      next.plans=b.plans.filter(p=>p.draft.key!==key);
    }
    if(canRespond(r,b.settings,b.answered[r.issuer],now)&&b.plans.length+b.drafts.length<500){
      const v=b.settings.vacation;
      const reply:Editing={key:uid(),updated:now,subject:v.subject,text:v.text,reply:r.id,from:myBox(r),
        address:address(profile,r.issuer,theirBox(r)),device:r.device};
      next.plans=[...b.plans,{draft:reply,at:now,auto:true,state:"waiting"}];
      next.answered={...Object.fromEntries(Object.entries(b.answered).filter(([,at])=>now-at<4*86400000)),[r.issuer]:now};
    }
    return next;
  });
  const delivery=mailDelivery({profile,self:{id:owner,device},signal,check:archive.check,snapshot:()=>book,update,append,slots});
  async function send(draft:Draft,files:File[],saved?:Draft,archiveId?:string,auto=false){
    budget();
    const {issuer,via}=route(draft),target=draft.device;
    const alias=shortDestination(draft.address)?.name;
    if(alias&&book.network?.period){
      await names.control(alias,issuer);
      if(route(draft).issuer!==issuer)throw Error("Изменился получатель.");
    }
    const mine=book.network?.records.find(r=>r.owner===owner);
    if(mine&&book.network?.period)await names.control(mine.name,owner);
    const chain=book.settings.chainMail&&!auto;
    const api=peer(issuer,target,!chain);
    const verifyDestination=()=>{
      if(route(draft).issuer!==issuer||draft.device!==target)throw Error("Получатель изменился.");
    };
    const {id,letter}=await api.sendLetter(draft.subject,draft.text,files,{...via,auto},
      ...(draft.boundId?[verifyDestination]:[]));
    // Сбой локального архива после записи конверта не разрешает повторную отправку.
    archive.check();
    try{
      const offer=(await api.list("outbox")).find(o=>o.id===id);
      if(!offer)throw Error();
      const row={...letter,id,issuer,device:target,read:true,sent:true,expires:offer.expires};
      await append(row,saved,archiveId);
      let routed=false;
      if(chain)try{routed=await delivery.start(row);}catch{archive.check();}
      return {id,helpers:offer.helpers?.length??0,archived:true,routed};
    }catch{
      archive.check();
      return {id,helpers:0,archived:false};
    }
  }
  async function dispatch(){
    if(slots?.()===0)return;
    let job:Planned|undefined;
    await update(b=>{
      const now=Date.now();
      const p=b.plans.find(p=>p.state==="waiting"&&p.at<=now);
      if(!p)return b;
      if(p.auto){
        const source=b.rows.find(r=>r.id===p.draft.reply);
        const v=b.settings.vacation;
        if(!source||!canRespond(source,b.settings,0,now)||v.text!==p.draft.text||v.subject!==p.draft.subject)
          return {...b,plans:b.plans.filter(x=>x!==p)};
      }
      job=p;
      return {...b,plans:b.plans.map(x=>x===p?{...x,state:"sending" as const}:x)};
    });
    if(!job)return;
    const {draft,auto,archive:archiveId}=job;
    try{
      const result=await send(draft,[],draft,archiveId,auto);
      if(result.archived)return result;
    }catch{archive.check();}
    await update(b=>({...b,plans:b.plans.map(p=>p.draft.key===draft.key?{...p,state:"uncertain"}:p)}));
    throw Error("Статус отправки не подтверждён. Сверьте «Отправленные» и «Запланированные». Автоповтора не будет.");
  }
  return {
    snapshot:()=>book,send,dispatch,lookup,pinAddress,discovery,registry,names,
    syncDevices:()=>update(async b=>{
      if(!accountService.deviceSpace)return b;
      let merged=b;
      await accountService.deviceSpace(profile,(s,by)=>{
        if(pendingEdit)collectMail(s,by,b,pendingEdit);
        collectMail(s,by,b);
        merged=mergeMail(s,b);
        validate(merged,owner,device);
      });
      pendingEdit=undefined;
      return merged;
    },true),
    async configure(settings:Settings,reapply=false){
      const dropped:MailRoute[]=[];
      await update(b=>{
      const rows=b.rows.map(r=>{
        const labels=r.labels?.filter(key=>settings.tags.some(t=>t.key===key));
        const next=labels?{...r,labels}:r;
        return reapply?applyRules(next,settings):next;
      });
      const searches=b.searches.map(r=>!settings.acceptSearch&&r.state==="incoming"||
        r.question.chain&&!settings.chainSearch&&(r.state==="forwarded"||r.state==="incoming")||
        r.back&&settings.blocked.includes(r.back.id)||settings.blocked.includes(r.question.requester.id)||
        !settings.relaySearch&&r.state==="forwarded"||settings.blocked.includes(r.question.via.id)||
        r.peer&&settings.blocked.includes(r.peer.id)?{question:r.question,state:"closed" as const}:r);
      const routes=b.routes.filter(r=>{
        const keep=(r.to?settings.chainMail:settings.forwardMail)&&
          ![r.to,r.back,...r.attempts.map(c=>c.peer)].some(p=>p&&settings.blocked.includes(p.id));
        if(!keep)dropped.push(r);
        return keep;
      });
      return {...b,settings,rows,searches,routes,plans:b.plans.filter(p=>!p.auto||p.state!=="waiting"||
        (settings.vacation.enabled&&settings.vacation.since===b.settings.vacation.since))};
      });
      await delivery.discard(dropped);
    },
    saveDraft:(draft:Editing)=>update(b=>({...b,drafts:[draft,...b.drafts.filter(d=>d.key!==draft.key)]})),
    discard:(key:string)=>update(b=>({...b,drafts:b.drafts.filter(d=>d.key!==key)})),
    schedule:(draft:Editing,at:number,archiveId?:string)=>update(b=>{
      const {issuer}=route(draft);
      if(at<=Date.now())throw Error("Выберите время в будущем.");
      if(!helperDevices(profile,[]).some(p=>p.id===issuer&&p.device===draft.device))
        throw Error("Выберите проверенный контакт.");
      return {...b,drafts:b.drafts.filter(d=>d.key!==draft.key),
        plans:[...b.plans,{draft,at,state:"waiting" as const,archive:archiveId}].sort((a,b)=>a.at-b.at)};
    }),
    unschedule:(key:string,discard=false)=>update(b=>{
      const p=b.plans.find(x=>x.draft.key===key);
      if(!p||p.state==="sending")throw Error("Письмо уже передаётся.");
      return {...b,plans:b.plans.filter(x=>x!==p),drafts:discard?b.drafts:[p.draft,...b.drafts]};
    }),
    change:(ids:string[],patch:Mark&{read?:boolean},toggleLabel?:string)=>update(b=>{
      const chosen=new Set(ids);
      return {...b,rows:b.rows.map(r=>{
        if(!chosen.has(r.id))return r;
        if(!toggleLabel)return {...r,...patch};
        if(!b.settings.tags.some(t=>t.key===toggleLabel))throw Error("Ярлык уже удалён.");
        const labels=new Set(r.labels);
        if(labels.has(toggleLabel))labels.delete(toggleLabel);else labels.add(toggleLabel);
        return {...r,...patch,labels:[...labels]};
      })};
    }),
    mark:(id:string)=>update(b=>({...b,rows:b.rows.map(r=>r.id===id?{...r,read:true}:r)})),
    async remove(row:Row){
      const dropped=book.routes.filter(r=>r.id===row.id);
      await update(b=>({...b,rows:b.rows.filter(r=>r.id!==row.id),routes:b.routes.filter(r=>r.id!==row.id),deleted:{...b.deleted,[row.id]:row.expires}}));
      await delivery.discard(dropped);
      if(row.expires>Date.now()){
        try{await peer(row.issuer,row.device).forget(row.id);}
        catch{throw Error("Удалено из архива. Зашифрованная очередь может сохраниться до конца срока.");}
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
      const incoming=book.settings.blocked.includes(issuer)?[]:await api.list("inbox");
      const outgoing=await api.list("outbox");
      for(const offer of outgoing){
        if(!known(offer.id)){
          const letter=await api.sentLetter(offer);
          await append({...letter,id:offer.id,issuer,device:target,read:true,sent:true,expires:offer.expires});
        }
      }
      if(book.settings.blocked.includes(issuer))return result;
      async function receive(offers:Offer[]){
        for(const entry of offers){
          budget();
          if(book.settings.blocked.includes(issuer))return;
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
      const neighbor={id:issuer,device:target};
      const search=discovery.enabled(neighbor),relay=delivery.enabled(neighbor),names=registry.enabled(neighbor);
      try{direct=search||relay||names?await api.list("list",true,undefined,true):await api.list("list",true);}
      catch{
        archive.check();budget();
        if(names)try{result.failed+=await registry.poll(neighbor,[]);}catch{archive.check();result.failed++;}
        if(relay)result.failed+=(await delivery.poll(neighbor,false,[])).failed;
        return result;
      }
      result.direct=true;
      if(names)try{result.failed+=await registry.poll(neighbor,direct);}catch{archive.check();result.failed++;}
      await receive(direct.filter(o=>o.delivery?.scope!=="mail-registry"&&o.delivery?.scope!=="mail-find"&&o.delivery?.scope!=="mail-route"));
      if(relay){
        const activity=await delivery.poll(neighbor,true,direct);
        result.failed+=activity.failed;
        result.added+=activity.added;
      }
      if(search)try{await discovery.poll(neighbor,direct);}catch{archive.check();result.failed++;}
      return result;
    }
  };
}
export type MailSession=Awaited<ReturnType<typeof openMail>>;
export type MailBook=Book;
