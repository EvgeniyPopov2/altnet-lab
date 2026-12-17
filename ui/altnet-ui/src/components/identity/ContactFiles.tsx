import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { ArrowDownToLine, FileLock2, Paperclip, Pause, RefreshCw, ShieldCheck, Trash2 } from "lucide-react";
import { fileTransfer, type Offer, type Progress, type Stage } from "../../core/identity/fileTransfer";
import { accountService, type ContactPreview, type Profile } from "../../core/identity/accountService";
import { PART } from "../../core/identity/attachmentCrypto";
import { workspaceRecords } from "../../core/nativeWorkspaceRecords";
import { attachmentAccept, attachmentHint, CdrError } from "../../core/security/cdr";
import "./contactFiles.css";

const stages:Record<Stage,string> = {
  prepare:"Подготовка на устройстве", encrypt:"Шифрование для получателя",
  restore:"Проверка сохранённых частей", receive:"Получение", check:"Проверка ClamAV и очистка"
};
type ProgressState = {stage:Stage;current?:number;total?:number};
const size=(n:number)=>n<1024?n+" Б":n<1048576?Math.ceil(n/1024)+" КиБ":(n/1048576).toFixed(1)+" МиБ";

export default function ContactFiles({profile,contact}:{profile:Profile;contact:ContactPreview}) {
  const [picked,choose]=useState("");
  const [open,expand]=useState(false);
  const account=useSyncExternalStore(accountService.subscribe,accountService.getSnapshot,accountService.getSnapshot);
  const devices=contact.devices.filter(d=>!d.revoked);
  const device=devices.find(d=>d.id===picked)??devices[0];
  if(!workspaceRecords()?.linuxSites||!device)return null;
  if(account.reputation?.[profile].some(m=>m.kind==="person"&&m.id===contact.id&&m.mark==="blocked"))
    return <p data-files-blocked="">Обмен вложениями отключён отметкой «Избегать».</p>;
  return <details className="cf" data-contact-files="" onToggle={e=>expand(e.currentTarget.open)}>
    <summary><FileLock2 size={18}/>Защищённые вложения <span>{profile==="anon"?"Tor":"Yggdrasil"}</span></summary>
    {open&&<>
      {devices.length>1&&<label>Устройство контакта <select value={device.id} onChange={e=>choose(e.target.value)}>
        {devices.map(d=><option key={d.id} value={d.id}>{d.label} · {d.id.slice(0,8)}</option>)}</select></label>}
      <TransferList key={profile+contact.id+device.id} profile={profile} issuer={contact.id} device={device.id}/>
    </>}
  </details>;
}

function TransferList({profile,issuer,device}:{profile:Profile;issuer:string;device:string}){
  const [rows,setRows]=useState<Offer[]>([]), [notice,inform]=useState("");
  const [offline,setOffline]=useState(false), [busy,setBusy]=useState("");
  const [progress,setProgress]=useState<ProgressState>();
  const [ready,setReady]=useState<{id:string;file:File;url:string}>();
  const input=useRef<HTMLInputElement>(null);
  const task=useRef<AbortController|null>(null);
  const retry=useRef(0);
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
  const transfer=(signal:AbortSignal)=>fileTransfer(profile,issuer,device,signal);
  async function refresh(remote=true,automatic=false){
    if(task.current||!active.current)return;
    const c=start();
    let pending:Offer|undefined;
    try{
      const api=transfer(c.signal);
      const incoming=await api.list("inbox"),outgoing=await api.list("outbox");
      if(c.signal.aborted)return;
      const saved=new Set(incoming.map(x=>x.id));
      pending=incoming.find(x=>!x.paused&&x.count*PART<x.size);
      setRows(old=>[...incoming,...old.filter(x=>!x.saved&&!saved.has(x.id)),...outgoing]);
      if(remote&&!pending){
        const offers=await api.list("list");
        if(!c.signal.aborted){
          setRows([...incoming,...offers.filter(x=>!saved.has(x.id)),...outgoing]);
          setOffline(false);
        }
      }
    }catch{if(!c.signal.aborted)setOffline(true);}
    finally{
      if(task.current===c)task.current=null;
    }
    if(!c.signal.aborted&&pending&&automatic&&Date.now()>=retry.current)void run("receive",pending);
  }
  async function run(op:"send"|"receive"|"forget",item?:Offer,file?:File){
    if(busy||!active.current)return;
    task.current?.abort();
    const c=start();
    const id=item?.id??"send";
    setBusy(id);inform("");setReady(undefined);setProgress(undefined);
    const report:Progress=(stage,current,total)=>{
      if(!c.signal.aborted)setProgress({stage,current,total});
    };
    try{
      const api=transfer(c.signal);
      if(op==="send"&&file){
        await api.send(file,report);
        inform("Предложение готово. Для получения файла оставьте профиль открытым.");
      }else if(item&&op==="forget"){
        await api.forget(item.id);
        inform(item.sent?"Раздача остановлена. Уже полученные части останутся у контакта.":"Локальная копия удалена.");
      }else if(item){
        const copy=await api.receive(item,report);
        if(c.signal.aborted)return;
        setReady({id,file:copy,url:URL.createObjectURL(copy)});
        inform("Файл проверен на этом устройстве.");
      }
      setOffline(false);
    }catch(error){
      if(!c.signal.aborted){
        retry.current=Date.now()+15000;
        const verifying=error instanceof Error && /Проверка отклонила|ClamAV|Контрольная сумма/.test(error.message);
        if(verifying&&item){
          try{await transfer(c.signal).pause(item.id);}catch{/* профиль уже закрыт */}
        }
        inform(error instanceof CdrError||verifying?(error as Error).message:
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
    poll();
    const clock=window.setInterval(poll,15000);
    const off=accountService.subscribe(()=>{
      try{accountService.fileContact(profile,issuer,device);}catch{
        task.current?.abort();task.current=null;
        setReady(undefined);setRows([]);setBusy("");setProgress(undefined);setOffline(true);
      }
    });
    return ()=>{active.current=false;task.current?.abort();task.current=null;clearInterval(clock);off();};
    // Компонент перемонтируется при изменении профиля, контакта или устройства.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  },[profile,issuer,device]);
  return <div className="cf-body" data-file-state={busy?"busy":offline?"offline":"idle"}>
    <p>Только для выбранного устройства. Файлы до 10 МиБ доступны 7 дней, пока отправитель в сети.</p>
    <div className="cf-actions">
      <input hidden ref={input} type="file" accept={attachmentAccept()} onChange={e=>{
        const file=e.target.files?.[0];e.target.value="";
        if(file)void run("send",undefined,file);
      }}/>
      <button type="button" disabled={!!busy} data-file-send="" title={attachmentHint()} onClick={()=>input.current?.click()}><Paperclip size={15}/>Предложить файл</button>
      <button type="button" disabled={!!busy} onClick={()=>void refresh()}><RefreshCw size={14}/>Обновить</button>
    </div>
    {offline&&<small>Ожидание {route}. {profile==="anon"?"Проверьте парное соединение Tor и обмен карточками.":"Проверьте быстрый маршрут контакта."}</small>}
    {progress&&<div className="cf-progress" role="status" data-file-stage={progress.stage} data-file-done={progress.current}>
      {stages[progress.stage]} {progress.total&&progress.stage!=="check"&&<span>{progress.current} / {progress.total}</span>}
      <progress value={progress.stage==="check"?undefined:progress.current} max={progress.total}/>
    </div>}
    {notice&&<p role="status">{notice}</p>}
    {!rows.length&&!busy&&!offline&&<small>Вложений пока нет</small>}
    {rows.map(item=>{
      const done=item.count*PART>=item.size;
      const receiving=busy===item.id&&progress?.stage==="receive";
      return <div className="cf-row" data-file-row={item.sent?"sent":"incoming"} key={item.id} data-file-count={item.count} data-file-paused={item.paused}>
        <div><strong>{item.sent?"От вас":"Для вас"} · {item.kind.toUpperCase()} · {size(item.size)}</strong>
          <small title={item.cid}>{item.cid.slice(-10)} · {item.sent?"Раздаётся":item.paused?"Пауза":done?"Зашифровано":item.saved?size(item.count*PART):"Новое"}</small></div>
        <div className="cf-actions">
          {receiving?<button type="button" data-file-pause="" onClick={()=>void pause(item.id)}><Pause size={15}/>Пауза</button>:
           ready?.id===item.id?<a download={ready.file.name} href={ready.url}><ShieldCheck size={15}/>Сохранить</a>:
           !item.sent&&<button type="button" disabled={!!busy} data-file-receive="" onClick={()=>void run("receive",item)}>
            <ArrowDownToLine size={15}/>{done?"Проверить":item.saved?"Продолжить":"Получить"}</button>}
          {item.saved&&<button type="button" disabled={!!busy} aria-label={item.sent?"Остановить раздачу":"Удалить локальную копию"} onClick={()=>void run("forget",item)}><Trash2 size={14}/></button>}
        </div>
      </div>;
    })}
  </div>;
}
