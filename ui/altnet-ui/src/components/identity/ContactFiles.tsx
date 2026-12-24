import MessagePlayer from "./MessagePlayer";
import MotionLibrary from "./MotionLibrary";
import {mediaNames,isMedia,type MediaKind} from "../../core/identity/messageMedia";
import "./messagesMedia.css";
import MessageRecorder from "./MessageRecorder";
import SharedArt from "./SharedArt";
import PackTransfer from "./PackTransfer";
import PersonalStickers from "./PersonalStickers";
import DirectChat from "./DirectChat";
import {stageHtml} from "../../core/sites/stage";
import {useReplica} from "./useReplica";
import {CopyDownload} from "./DeviceCopies";
import {captureChat} from "../../core/identity/deviceSpace";
import {prioritizeViewing} from "../../core/identity/keeperAvailability";
import LocalSiteFrame from "../LocalSiteFrame";
import type {MediaLoader} from "../../core/sites/ipfsSitePackage";
import {QueueContext} from "../downloadContext";
import { useContext, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { ArrowDownToLine, FileLock2, Paperclip, Pause, RefreshCw, ShieldCheck, Trash2 } from "lucide-react";
import type {Peer} from "../../core/communities/rooms";
import {riskMessage} from "../../core/identity/reserve";
import {trusted} from "../../core/identity/custodians";
import {streamAccept,playable,type LocalSave} from "../../core/identity/largeTransfer";
import {Custody,HelperPicker} from "./FileCustody";
import { fileTransfer,helperDevices, type Offer, type Progress, type Stage } from "../../core/identity/fileTransfer";
import { accountService, type ContactPreview, type Profile } from "../../core/identity/accountService";
import { PART } from "../../core/identity/attachmentCrypto";
import { workspaceRecords } from "../../core/nativeWorkspaceRecords";
import { attachmentAccept, CdrError } from "../../core/security/cdr";
import "./contactFiles.css";

const stages:Record<Stage,string> = {
  prepare:"Подготовка на устройстве", encrypt:"Шифрование для получателя",
  restore:"Проверка сохранённых частей", receive:"Получение", check:"Проверка ClamAV и очистка"
};
type ProgressState = {stage:Stage;current?:number;total?:number};
const size=(n:number)=>n<1024?n+" Б":n<1048576?Math.ceil(n/1024)+" КиБ":(n/1048576).toFixed(1)+" МиБ";

export default function ContactFiles({profile,contact,thread=false}:{profile:Profile;contact:ContactPreview;thread?:boolean}) {
  const [via,route]=useState(()=>helperDevices(profile,[contact.id]).some(p=>trusted(profile,p))?"auto":"");
  const [picked,choose]=useState("");
  const [open,expand]=useState(false);
  const account=useSyncExternalStore(accountService.subscribe,accountService.getSnapshot,accountService.getSnapshot);
  const devices=contact.devices.filter(d=>!d.revoked);
  const device=devices.find(d=>d.id===picked)??devices[0];
  if(!workspaceRecords()?.linuxSites)return null;
  if(!device)return <p role="status">У контакта нет действующих устройств. Попросите обновлённую карточку.</p>;
  if(account.reputation?.[profile].some(m=>m.kind==="person"&&m.id===contact.id&&m.mark==="blocked"))
    return <p data-files-blocked="">{thread?"Переписка и обмен вложениями отключены":"Обмен вложениями отключён"} отметкой «Избегать».</p>;
  const helpers=helperDevices(profile,[contact.id]);
  const helper=helpers.find(p=>p.device===via);
  const selector=devices.length>1&&<label>Устройство контакта <select value={device.id} onChange={e=>choose(e.target.value)}>
        {devices.map(d=><option key={d.id} value={d.id}>{d.label} · {d.id.slice(0,8)}</option>)}</select></label>;
  const panel=<>
      {!thread&&<HelperPicker options={helpers} value={via} change={route}/>}
      {via&&via!=="auto"&&!helper?<p>Хранитель недоступен. Выберите способ доставки.</p>:
        <TransferList key={profile+contact.id+device.id+via} profile={profile} issuer={contact.id} device={device.id} helper={helper} automatic={via==="auto"} thread={thread} record={thread}/>}
      {thread&&<details><summary>Доставка и хранители</summary><HelperPicker options={helpers} value={via} change={route}/>
        <Custody key={device.id} profile={profile} peer={{id:contact.id,device:device.id}}/></details>}
      {!thread&&<Custody key={device.id} profile={profile} peer={{id:contact.id,device:device.id}}/>}
    </>;
  if(thread)return <section className="cf cf-thread" data-dm-thread=""><h2><FileLock2 size={18}/> {contact.callsign}
    <small>{profile==="anon"?"Tor":"Yggdrasil"}</small></h2>
    {selector}
    <DirectChat key={profile+contact.id+device.id} profile={profile} to={{contact:contact.id,device:device.id}} name={contact.callsign}/>
    {panel}
  </section>;
  return <details className="cf" data-contact-files="" onToggle={e=>expand(e.currentTarget.open)}>
    <summary><FileLock2 size={18}/>Защищённые вложения <span>{profile==="anon"?"Tor":"Yggdrasil"}</span></summary>
    {open&&<>{selector}{panel}</>}
  </details>;
}

export function TransferList({profile,issuer,device,helper,scope="dm",automatic=false,thread=false,record=false,incomingEnabled=true}:{profile:Profile;issuer:string;device:string;helper?:Peer;automatic?:boolean;scope?:string;thread?:boolean;record?:boolean;incomingEnabled?:boolean}){
  const [draft,write]=useState(""),[picked,pick]=useState<File>();
  const [media,setMedia]=useState<MediaKind>();
  function attach(file:File,title:string,kind:MediaKind){
    pick(file);write(title);setMedia(kind);enableVod(false);
  }
  const [vod,enableVod]=useState(false);
  const [movie,showMovie]=useState<MediaLoader>();
  const frame=useRef<HTMLIFrameElement>(null);
  const [proof,confirm]=useState("");
  const [renewal,setRenewal]=useState("");
  const [safety,describe]=useState<Record<string,{text:string;at:number}>>({});
  const channel=scope!=="dm";
  const replica=useReplica(profile);
  const [rows,setRows]=useState<Offer[]>([]), [notice,inform]=useState("");
  const sharing=thread&&scope==="dm"&&replica.data?.enabled;
  useEffect(()=>{
    if(!sharing||!rows.length)return;
    const lines=rows.filter(r=>r.delivery?.scope==="dm"&&r.delivery.caption&&(r.sent||r.saved||r.delivery.note))
      .map(r=>({id:r.id,contact:issuer,device,sent:r.sent,expires:r.expires,note:r.delivery!.note,text:r.delivery!.caption}));
    if(lines.length)void accountService.deviceSpace(profile,(s,by)=>captureChat(s,by,lines))
      .catch(()=>inform("Не удалось сохранить историю для других устройств."));
  },[profile,device,issuer,sharing,rows]);
  const mirrored=sharing?replica.data?.lines.filter(x=>x.contact===issuer&&x.device===device&&!rows.some(r=>r.id===x.id))??[]:[];
  const copies=replica.data?.files.filter(f=>f.scope===scope&&f.contact===issuer&&f.device===device&&!rows.some(r=>r.id===f.id))??[];
  const [offline,setOffline]=useState(false), [busy,setBusy]=useState("");
  const [progress,setProgress]=useState<ProgressState>();
  const [local,setLocal]=useState<{id:string;result:LocalSave}>();
  useEffect(()=>{if(local)return ()=>{void local.result.close();};},[local]);
  const [ready,setReady]=useState<{id:string;file:File;url:string}>();
  const input=useRef<HTMLInputElement>(null);
  const task=useRef<AbortController|null>(null);
  const retry=useRef(0);
  const discovery=useRef<Promise<void>|null>(null);
  const active=useRef(true);
  const route=profile==="anon"?"Tor":"Yggdrasil";

  useEffect(()=>{
    if(ready)return ()=>URL.revokeObjectURL(ready.url);
  },[ready]);
  function start(){
    const controller=new AbortController();
    task.current=controller;
    return controller;
  }
  const queue=useContext(QueueContext);
  const transfer=(signal:AbortSignal)=>fileTransfer(profile,issuer,device,signal,scope,helper,automatic,()=>{
    const s=queue?.snapshot();
    const r=s?.resources;
    if(s?.call||s?.budget?.blocked||r?.hold||r?.full)return 0;
    if(s?.active||s?.limit||r?.weak||r?.flags.some(flag=>flag!=="link"))return 1;
    return 2;
  });
  useEffect(()=>busy?prioritizeViewing(profile):undefined,[busy,profile]);
  function stopMovie(){
    task.current?.abort();
    task.current=null;
    showMovie(undefined);
    setBusy("");
  }
  function watch(item:Offer){
    if(busy||!active.current)return;
    task.current?.abort();
    const c=start();
    setBusy(item.id);
    inform("");
    const media:MediaLoader=async()=>[];
    media.privateVideo=async()=>{
      // Отмена останавливает постановку новых запросов. Занятые места
      // освобождаются после ответа транспорта.
      await discovery.current;
      c.signal.throwIfAborted();
      const reader=await transfer(c.signal).watch(item);
      return {...reader,async part(at,quality,state){
        if(!c.signal.aborted)inform("Получаем и проверяем фрагмент…");
        try{
          const data=await reader.part(at,quality,state);
          if(!c.signal.aborted)inform("Проверено · "+(data.music?"Музыка":data.levels?.[data.quality??0]+"p")+" · "+Math.min(Math.ceil(data.end),Math.round(data.duration))+" с из "+Math.round(data.duration)+" с");
          return data;
        }catch(e){
          if(!c.signal.aborted)inform("Просмотр приостановлен. Проверьте соединение и доступность локальной проверки.");
          throw e;
        }
      }};
    };
    showMovie(()=>media);
  }
  async function refresh(remote=true,automatic=false,prepare=false){
    if(task.current||!active.current)return;
    const c=start();
    const release=prioritizeViewing(profile);
    let pending:Offer|undefined;
    try{
      const api=transfer(c.signal);
      const warming=prepare&&incomingEnabled?api.prepareVideoRoutes?.():undefined;
      const incoming=incomingEnabled?await api.list("inbox"):[],outgoing=await api.list("outbox");
      if(c.signal.aborted)return;
      const saved=new Set(incoming.map(x=>x.id));
      pending=incoming.find(x=>!x.delivery?.note&&!x.paused&&x.count*PART<x.size);
      setRows(old=>[...incoming,...old.filter(x=>!x.saved&&!saved.has(x.id)),...outgoing]);
      if(warming&&!api.hasPreparedIndex?.()&&!api.coldIndexBatch?.()){
        // Местные сообщения видны сразу. Можно сменить способ доставки
        // до опроса указателей. Сеть и загрузка баз по видео не запускаются вместе.
        await new Promise(resolve=>setTimeout(resolve,700));
        if(c.signal.aborted||document.hidden)return;
      }
      if(remote&&!pending&&incomingEnabled){
        const listing=api.list("list",false,async films=>{
          if(c.signal.aborted)return true;
          setRows(old=>[...old,...films.filter(f=>!old.some(x=>x.id===f.id))]);
          setOffline(false);
          // Короткое окно для запуска, пока каналы оглавления ещё открыты.
          await new Promise<void>(resolve=>{
            const done=()=>{clearTimeout(timer);c.signal.removeEventListener("abort",done);resolve();};
            const timer=setTimeout(done,2000);
            c.signal.addEventListener("abort",done,{once:true});
          });
          return c.signal.aborted;
        });
        const settled=listing.then(()=>{},()=>{});
        discovery.current=settled;
        const offers=await listing.finally(()=>{if(discovery.current===settled)discovery.current=null;});
        if(c.signal.aborted)return;
        for(const x of offers)if(x.delivery?.note&&!saved.has(x.id)){
          await api.remember(x);
          x.saved=true;
        }
        if(!c.signal.aborted){
          setRows([...incoming,...offers.filter(x=>!saved.has(x.id)),...outgoing]);
          setOffline(false);
        }
      }
    }catch{if(!c.signal.aborted)setOffline(true);}
    finally{
      release();
      if(task.current===c)task.current=null;
    }
    if(!c.signal.aborted&&pending&&automatic&&Date.now()>=retry.current)void run("receive",pending);
  }
  async function run(op:"send"|"receive"|"forget"|"proof"|"renew",item?:Offer,file?:File){
    if(busy||!active.current)return;
    task.current?.abort();
    const c=start();
    const id=item?.id??"send";
    setBusy(id);inform("");setReady(undefined);setLocal(undefined);setProgress(undefined);
    const report:Progress=(stage,current,total)=>{
      if(!c.signal.aborted)setProgress({stage,current,total});
    };
    try{
      const api=transfer(c.signal);
      if(op==="send"){
        const sent=await api.send(file,report,draft.trim(),undefined,vod&&!!file&&playable(file),media);
        pick(undefined);write("");setMedia(undefined);confirm("");
        inform(automatic?"Файл подготовлен. Проверьте, сколько копий принято, прежде чем отключаться.":helper?"Предложение готово. Перед отключением дождитесь копии № "+sent.slice(-8)+" у хранителя.":"Предложение готово. Для получения оставьте профиль открытым.");
      }else if(op==="renew"&&item){
        setRenewal("");
        await api.renew(item,report);
        inform("Создана новая отправка на 7 дней. У старой останется прежний срок. Проверьте копии перед отключением.");
      }else if(op==="proof"&&item){
        confirm("");
        describe(previous=>{const next={...previous};delete next[item.id];return next;});
        let standby=0;
        const count=automatic||item.hashes?await api.proofs(item,n=>{standby=n;}):Number(await api.confirmed(item));
        if(c.signal.aborted)return;
        const required=item.hashes?.length===6?4:2;
        confirm((item.hashes?count>=required:count>0)?item.id:"");
        const text=item.hashes?riskMessage(count,item.hashes.length,standby):"";
        if(text)describe(previous=>({...previous,[item.id]:{text,at:Date.now()}}));
        inform(item.hashes?text:
          automatic?"Подтверждено копий · "+count+" из "+(item.helpers?.length??0):
          count?"Копия подтверждена. Можно отключиться.":"Копия пока не подтверждена выбранным хранителем.");
      }else if(item&&op==="forget"){
        await api.forget(item.id);
        inform(item.sent?"Раздача остановлена. Переданные копии могут остаться у хранителя и получателя.":"Локальная копия удалена.");
      }else if(item){
        const copy=await api.receive(item,report);
        if(c.signal.aborted)return;
        if("save" in copy)setLocal({id,result:copy});
        else setReady({id,file:copy,url:URL.createObjectURL(copy)});
        inform("Файл проверен на этом устройстве.");
      }
      setOffline(false);
    }catch(error){
      if(!c.signal.aborted){
        retry.current=Date.now()+15000;
        const verifying=error instanceof Error && /Проверка отклонила|ClamAV|Контрольная сумма/.test(error.message);
        if(verifying&&item&&!item.sent){
          try{await transfer(c.signal).pause(item.id);}catch{/* профиль уже закрыт */}
        }
        inform(error instanceof CdrError||verifying||(error instanceof Error&&error.message.startsWith("Для больших"))?(error as Error).message:
          op==="receive"?"Загрузка прервана. Сохранённые части будут проверены при продолжении.":
            "Операция недоступна. Проверьте профиль, подключение и свободное место.");
      }
    }finally{
      if(task.current===c){
        task.current=null;setBusy("");setProgress(undefined);
        void refresh(false);
      }
    }
  }
  async function pause(id:string){
    task.current?.abort();
    const c=start();
    try{
      await transfer(c.signal).pause(id);
      inform("Загрузка приостановлена.");
    }catch{inform("Не удалось сохранить паузу.");}
    finally{
      if(task.current===c){
        task.current=null;setBusy("");setProgress(undefined);void refresh(false);
      }
    }
  }
  useEffect(()=>{
    active.current=true;
    const poll=()=>{if(!document.hidden)void refresh(true,true);};
    // Сразу показать локальные файлы и дать выбрать хранителя до первого
    // сетевого запроса к потенциально недоступному отправителю.
    const preconnect=thread&&automatic&&profile==="fast"&&!document.hidden;
    if(!preconnect)void refresh(false);
    const first=window.setTimeout(preconnect?()=>{
      if(!document.hidden)void refresh(true,true,true);
    }:poll,preconnect?150:850);
    const clock=window.setInterval(poll,15000);
    const off=accountService.subscribe(()=>{
      try{accountService.fileContact(profile,issuer,device);if(helper)accountService.fileContact(profile,helper.id,helper.device);}catch{
        task.current?.abort();task.current=null;
        showMovie(undefined);pick(undefined);setMedia(undefined);write("");setReady(undefined);setLocal(undefined);setRows([]);setBusy("");setProgress(undefined);setOffline(true);
      }
    });
    return ()=>{active.current=false;task.current?.abort();task.current=null;clearTimeout(first);clearInterval(clock);off();};
    // Компонент перемонтируется при изменении профиля, контакта или устройства.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  },[profile,issuer,device]);
  return <div className="cf-body" data-file-state={busy?"busy":offline?"offline":"idle"}>
    {record&&!channel&&!picked&&<>
      <div className="dm-clips"><MessageRecorder profile={profile} busy={!!busy} pick={attach}/>
        <MotionLibrary profile={profile} busy={!!busy} pick={attach}/></div>
      <SharedArt profile={profile} busy={!!busy} pick={(file,kind)=>{
        if(kind==="png"){pick(file);setMedia(undefined);write("Стикер");}
        else attach(file,mediaNames[kind],kind);
      }}/>
      <PackTransfer profile={profile} issuer={issuer} device={device} busy={!!busy}/>
      <PersonalStickers busy={!!busy} profile={profile} pick={file=>{pick(file);write("Стикер");}}/>
    </>}
    <details className="dm-extra" open={!record||undefined}><summary>Условия передачи и потоковое видео</summary>
    {automatic&&<p>Автодоставка между доверенными контактами. Для получения нужны четыре из шести частей или две из трёх в малой группе. Перед отключением проверьте доступность.</p>}
    {!channel&&<p>{automatic?"":helper?"Хранитель должен подтвердить копию. Он видит объём и отпечаток адресата.":"Напрямую, пока отправитель в сети."} Срок — 7 дней. Текст, MP4, WebM, MKV, AVI и музыка до 3 ГиБ, документы и ZIP до 64 МиБ, изображения до 10 МиБ. Большие файлы временно обрабатываются на диске. Видео пересобирается в WebM.</p>}
    </details>
    <div className="cf-actions">
      <input hidden ref={input} type="file" accept={attachmentAccept()+streamAccept} onChange={e=>{
        const file=e.target.files?.[0];e.target.value="";
        if(file&&!channel){if(thread)pick(file);else void run("send",undefined,file);}
      }}/>
      {!channel&&<button type="button" disabled={!!busy||!!picked} data-file-send="" title="Выбрать файл" onClick={()=>input.current?.click()}><Paperclip size={15}/>{thread?"Прикрепить":"Предложить файл"}</button>}
      <button type="button" disabled={!!busy} onClick={()=>void refresh()}><RefreshCw size={14}/>Обновить</button>
    </div>
    {!channel&&!media&&<label className="cf-view-option"><input type="checkbox" checked={vod} disabled={!!busy}
      onChange={e=>enableVod(e.currentTarget.checked)} data-film-send=""/> Добавить потоковый просмотр видео
      {vod&&<small>Автокачество от 120p до 4K по исходнику и запасу места. Музыка, MKV и AVI готовятся автоматически. Нужны дополнительное время и место. Получателю нужен обновлённый клиент. Общий предел с копиями — 3 ГиБ.</small>}</label>}
    {movie&&<section aria-label="Защищённое видео" className="cf-screen">
      <div className="cf-actions"><strong>Видео · {route}</strong><button type="button" onClick={stopMovie}>Закрыть просмотр</button></div>
      <LocalSiteFrame frameRef={frame} title="Защищённый просмотр" fragment="" paths={[]} assetCount={1} loadMedia={movie}
        className="cf-movie" html={stageHtml}/>
      <small>Проверяем каждый фрагмент. Для сохранения закройте просмотр и получите весь файл.</small>
    </section>}
    {thread&&picked&&<form className="cf-compose" onSubmit={e=>{e.preventDefault();if(!busy&&picked)void run("send",undefined,picked);}}>
      {picked&&<button disabled={!!busy} type="button" onClick={()=>{pick(undefined);write("");setMedia(undefined);}}>{size(picked.size)} · убрать</button>}
      <input data-dm-caption="" aria-label="Подпись к файлу" disabled={!!busy} maxLength={280} value={draft} onChange={e=>write(e.target.value)}
        placeholder={picked?"Подпись к файлу":"Сообщение"}/>
      <button type="submit" data-dm-send-file="" disabled={!!busy||!picked}>Отправить</button>
    </form>}
    {offline&&<small>Ожидание {route}. {profile==="anon"?"Проверьте парное соединение Tor и обмен карточками.":"Проверьте быстрый маршрут контакта."}</small>}
    {progress&&<div className="cf-progress" role="status" data-file-stage={progress.stage} data-file-done={progress.current}>
      {stages[progress.stage]} {progress.total&&progress.stage!=="check"&&<span>{progress.current} / {progress.total}</span>}
      <progress value={progress.stage==="check"?undefined:progress.current} max={progress.total}/>
    </div>}
    {notice&&<p role="status">{notice}</p>}
    {mirrored.length>0&&<div className="cf-history" aria-label="На других устройствах">
      {mirrored.sort((a,b)=>a.expires-b.expires).map(item=><div key={item.id} className="cf-row" data-synced-message="">
        <div><strong>{item.sent?"От вас":"Для вас"}</strong>
          <p dir="auto">{item.text}</p><small>С другого устройства{item.note||copies.some(f=>f.id===item.id)?"":" · вложение ещё не получено"}</small></div>
      </div>)}
    </div>}
    {copies.map(f=><div className="cf-row" key={f.by+f.id}>
      <div><small>{f.sent?"От вас":"Для вас"} · с другого устройства</small>
        {!!f.caption&&!mirrored.some(m=>m.id===f.id)&&<p dir="auto">{f.caption}</p>}
        <CopyDownload profile={profile} file={f}/></div></div>)}
    {!copies.length&&!rows.length&&!mirrored.length&&!busy&&!offline&&<small>Вложений пока нет</small>}
    <div className="cf-history">{[...rows].sort((a,b)=>a.expires-b.expires).map(item=>{
      const done=item.count*PART>=item.size;
      const receiving=busy===item.id&&progress?.stage==="receive";
      return <div className="cf-row" data-file-row={item.sent?"sent":"incoming"} key={item.id} data-file-count={item.count} data-file-paused={item.paused}>
        <div><strong>{item.sent?"От вас":"Для вас"}{!item.delivery?.note&&" · "+(isMedia(item.kind)?mediaNames[item.kind]:item.kind==="film"?"Медиа":item.kind.toUpperCase())+" · "+size(item.size)}</strong>
          {item.sent&&item.hashes&&<small data-file-safety="">{safety[item.id]?safety[item.id].text+" · "+new Date(safety[item.id].at).toLocaleTimeString("ru-RU"):"Доступность не проверена"} · до {new Date(item.expires).toLocaleString("ru-RU")}</small>}
          {ready?.id===item.id&&isMedia(item.kind)&&<MessagePlayer key={ready.id} kind={item.kind} url={ready.url} file={ready.file}/>}
          {ready?.id===item.id&&item.kind==="png"&&<img className="dm-checked-image" src={ready.url} alt="Проверенное изображение"/>}
          {item.delivery?.caption&&(!isMedia(item.kind)||mediaNames[item.kind]!==item.delivery.caption)&&<p dir="auto" data-file-caption="">{item.delivery.caption}</p>}
          <small title={item.cid}>№ {item.id.slice(-8)} · {item.sent?item.hashes?(item.hashes.length===6?(proof===item.id?"Проверено · от четырёх частей":"Шесть частей"+((item.helpers?.length??0)>6?" и резерв":"")):(proof===item.id?"Доступны две или три части":"Три части"+(item.helpers?.length===4?" и резерв":""))):proof===item.id?"Копия подтверждена":automatic?item.helpers?.length?"Назначено · "+item.helpers.length:"Без копий":"Раздаётся":item.delivery?.note?"Проверено":item.paused?"Пауза":done?"Зашифровано":item.saved?size(item.count*PART):"Новое"}</small></div>
        <div className="cf-actions">
          {receiving?<button type="button" data-file-pause="" onClick={()=>void pause(item.id)}><Pause size={15}/>Пауза</button>:
           local?.id===item.id?<button type="button" data-stream-save="" onClick={async()=>{
             try{const name=await local.result.save();inform("Сохранено в Downloads · "+name);}
             catch{inform("Не удалось сохранить. Повторите проверку файла.");}
             setLocal(undefined);
           }}>Сохранить в загрузки</button>:
           ready?.id===item.id?<a download={ready.file.name} href={ready.url}><ShieldCheck size={15}/>Сохранить</a>:
           (!item.sent||isMedia(item.kind))&&!item.delivery?.note&&<button type="button" disabled={!!busy} data-file-receive="" onClick={()=>void run("receive",item)}>
            <ArrowDownToLine size={15}/>{done||item.sent?isMedia(item.kind)?"Открыть":"Проверить":item.saved?"Продолжить":"Получить"}</button>}
          {!item.sent&&item.kind==="film"&&<button type="button" data-film-watch="" disabled={!!busy||!!local} onClick={()=>watch(item)}>▶ Смотреть</button>}
          {item.sent&&item.helper&&(automatic||helper)&&<button type="button" data-file-proof={proof===item.id} disabled={!!busy} onClick={()=>void run("proof",item)}>{item.hashes?"Проверить части":"Проверить копию"}</button>}
          {item.sent&&!item.delivery?.note&&<button type="button" disabled={!!busy} data-file-renew=""
            onClick={()=>renewal===item.id?void run("renew",item):setRenewal(item.id)}>
            {renewal===item.id?"Повторно отправить на 7 дней":"Продлить"}</button>}
          {renewal===item.id&&<><small>Потребуются место для второй копии и трафик. Получатель увидит новую отправку.</small>
            <button type="button" onClick={()=>setRenewal("")}>Отмена</button></>}
          {item.saved&&<button type="button" disabled={!!busy} aria-label={item.sent?"Остановить раздачу":"Удалить локальную копию"} onClick={()=>void run("forget",item)}><Trash2 size={14}/></button>}
        </div>
      </div>;
    })}</div>
  </div>;
}
