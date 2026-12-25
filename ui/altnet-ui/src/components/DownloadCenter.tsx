import {useEffect,useMemo,useRef,useState,type ReactNode} from "react";
import {ArrowUpToLine,Check,ChevronDown,Copy,Download,FileVideo2,Globe2,Pause,Play,Plus,RefreshCw,Trash2,X} from "lucide-react";
import {DownloadQueue,rates} from "../core/sites/downloadQueue";
import {fetchMovie,type MoviePlan} from "../core/sites/movieLibrary";
import {parseSiteRoot} from "../core/sites/siteCid";
import {workspaceRecords} from "../core/nativeWorkspaceRecords";
import type {PrivacyProfile} from "../core/policy/types";
import {QueueContext,useDownloads} from "./downloadContext";
import {fmt} from "./storageFormat";
import "./downloads.css";
import NetworkCenter from "./NetworkCenter";
import {resourcePause} from "../core/sites/networkPlan";

export function DownloadScope({children,owner,profile}:{children:ReactNode;owner?:string;profile:PrivacyProfile}){
  const queue=useMemo(()=>owner&&workspaceRecords()?.linuxSites?new DownloadQueue(profile):null,[owner,profile]);
  useEffect(()=>{
    if(!queue)return;
    const stop=queue.start();
    const refresh=()=>void queue.reload();
    window.addEventListener("altnet-downloads-ready",refresh);
    return ()=>{window.removeEventListener("altnet-downloads-ready",refresh);stop();};
  },[queue]);
  return <QueueContext.Provider value={queue}>{children}</QueueContext.Provider>;
}

const speed=(bytes:number)=>fmt(bytes)+"/с";
function eta(bytes:number,rate:number){
  const s=Math.ceil(bytes/rate);
  return s<60?s+" с":s<3600?Math.ceil(s/60)+" мин":Math.ceil(s/3600)+" ч";
}

export function TransferList({compact=false,onOpen}:{compact?:boolean;onOpen?:(url:string)=>void}){
  const {queue,state:s}=useDownloads();
  const [copied,setCopied]=useState("");
  const [draft,setDraft]=useState<number>();
  if(!queue||!s)return null;
  const {active,items,finished}=s;
  if(compact&&!items.length&&!finished.length&&!s.error)return null;
  return <section className="an-transfers" data-transfer-list aria-label="Очередь загрузок">
    <div className="an-transfer-tools">
      <strong>Очередь · {items.length}</strong>
      <button type="button" disabled={s.busy||!s.online} data-queue-all aria-pressed={s.paused}
        onClick={()=>void queue.control(s.paused?"run-all":"pause-all")}>
        {s.paused?<Play size={14}/>:<Pause size={14}/>}{s.paused?"Запустить":"Пауза"}
      </button>
    </div>
    <div className="an-transfer-tools">
      <label>Скорость загрузки<select data-queue-limit value={draft??s.limit} disabled={!s.online||s.busy}
        onChange={e=>setDraft(Number(e.target.value)===s.limit?undefined:Number(e.target.value))}>
        {rates.map(n=><option key={n} value={n}>{n?speed(n*1024):"Без лимита"}</option>)}
      </select></label>
      {draft!==undefined&&draft!==s.limit&&<button type="button" disabled={s.busy||!s.online} data-queue-apply
        onClick={()=>void queue.control("limit","",draft).then(ok=>{if(ok)setDraft(undefined);})}>Применить лимит</button>}
    </div>
    {!s.online&&<div role="status">Ждём подключения профиля… <button type="button" onClick={()=>void queue.reload()}>Проверить</button></div>}
    {s.error&&<div role="alert">{s.error}</div>}
    {s.paused&&<small>Очередь на паузе. Отдельно остановленные загрузки сохранят свою паузу.</small>}
    {items.map((item,index)=>{
      const {root,paused,damaged}=item,run=active?.root===root?active:undefined;
      const row=run??item,retry=s.retries[root];
      const status=damaged?"Повреждена запись":paused?"Приостановлено":s.paused?"Пауза очереди":s.call?"Приоритет звонка":s.outside?"По расписанию":s.budget?.blocked?"Лимит на месяц":resourcePause(s.resources)?"Автопауза":run?
        (run.speed?"Загрузка":"Подключение…"):retry?"Ждём повторной попытки":"В очереди";
      const progress=row.total?Math.min(100,Math.floor(row.done*100/row.total)):0;
      return <article key={root} data-queue-job={root} data-queue-state={paused||s.paused||s.call||s.outside||s.budget?.blocked||resourcePause(s.resources)?"paused":run?"running":retry?"waiting":"queued"}
        data-queue-present={row.present} data-queue-count={row.count} data-queue-speed={run?.speed??0}>
        <div className="an-transfer-title">{item.stage?<Globe2 size={17}/>:<FileVideo2 size={17}/>}
          <strong title={root}>{row.title||root}</strong><b>{row.total?progress+"%":"…"}</b></div>
        <div className="an-transfer-info"><span>{status}</span>
          {run?.speed?<span>{speed(run.speed)}{row.total>row.done?" · ≈ "+eta(row.total-row.done,run.speed):""}</span>:null}</div>
        <progress aria-label={row.title||"Загрузка"} max={row.total||1} value={row.done}/>
        <div className="an-transfer-info"><span>{row.total?fmt(row.done)+" из "+fmt(row.total):"Сайт офлайн"}</span>
          {row.count>0&&<span>{row.present} из {row.count} {item.stage?"блоков":"томов"}</span>}</div>
        {retry&&!paused&&!s.paused&&!s.budget?.blocked&&<small>Проверьте место и доступность источника. Следующая попытка в {new Date(retry.at).toLocaleTimeString("ru-RU")}.</small>}
        <div className="an-transfer-buttons">
          {!damaged&&<button type="button" data-queue-toggle disabled={!s.online||s.busy}
            onClick={()=>void queue.control(paused?"run":"pause",root)}>
            {paused?<Play size={14}/>:<Pause size={14}/>}{paused?"Продолжить":s.paused?"Оставить на паузе":"Приостановить"}</button>}
          {retry&&!paused&&!damaged&&!run&&<button type="button" disabled={s.busy||!s.online||s.paused||s.call||s.outside||s.budget?.blocked||resourcePause(s.resources)} title="Повторить сейчас" onClick={()=>void queue.control("run",root)}><RefreshCw size={15}/></button>}
          {!run&&index>0&&!damaged&&<button type="button" disabled={!s.online||s.busy} title="В начало очереди" data-queue-first onClick={()=>void queue.control("first",root)}><ArrowUpToLine size={15}/></button>}
          {!run&&<button type="button" disabled={s.busy||!s.online} data-queue-remove title={item.stage?"Удалить временные блоки и задание":"Убрать из очереди, сохранить закреплённые тома"} onClick={()=>void queue.control("remove",root)}><Trash2 size={15}/></button>}
        </div>
      </article>;
    })}
    {!compact&&s.online&&!items.length&&!finished.length&&<div className="an-transfer-empty"><Download size={25}/><strong>Очередь пуста</strong><small>Добавьте ссылку или выберите «Сохранить для просмотра офлайн» в браузере AltNet.</small></div>}
    {finished.length>0&&<details className="an-transfer-history" open={!items.length}>
      <summary>Завершено за сеанс · {finished.length}<ChevronDown size={14}/></summary>
      {finished.map(r=><article key={r.root} data-queue-complete={r.root} data-queue-reused={r.skipped} data-queue-bytes={r.received}>
        <div className="an-transfer-title"><Check size={16}/><strong>{r.title}</strong>
        <button type="button" title="Скопировать адрес" onClick={()=>void navigator.clipboard.writeText("ipfs://"+r.root).then(()=>setCopied(r.root),()=>setCopied(""))}>{copied===r.root?<Check size={14}/>:<Copy size={14}/>}</button></div>
        {onOpen&&<button type="button" onClick={()=>onOpen("ipfs://"+r.root)}>Открыть в браузере</button>}
        <small>{r.stage?"Доступен офлайн":"Закреплено"} · {fmt(r.total)}{r.skipped?" · Уже было "+r.skipped+" из "+r.count:""}</small>
      </article>)}
    </details>}
  </section>;
}

export function AddTransfer(){
  const {queue,state}=useDownloads();
  const [address,setAddress]=useState(""),[plan,setPlan]=useState<MoviePlan>(),[busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const ref=useRef<AbortController|null>(null);
  useEffect(()=>()=>ref.current?.abort(),[]);
  if(!queue||!state)return null;
  async function add(site:boolean){
    if(!queue||ref.current)return;
    const c=ref.current=new AbortController();
    setBusy(true);setMessage("");
    try{
      const root=parseSiteRoot(address.trim().replace(/^ipfs:\/\//,"").replace(/\/$/,"")).toString();
      if(!site&&!plan){
        const found=await fetchMovie(root,queue.profile,c.signal);
        if(!c.signal.aborted)setPlan(found);
        return;
      }
      if(await (site?queue.control("site",root):queue.enqueue(plan!))){
        setAddress("");setPlan(undefined);setMessage("Добавлено в очередь");
      }
    }catch{if(!c.signal.aborted)setMessage("Проверьте ссылку и доступность источника в этом профиле.");}
    finally{ref.current=null;setBusy(false);}
  }
  return <details className="an-transfer-add">
    <summary><Plus size={16}/>Добавить по ссылке</summary>
    <input data-queue-address aria-label="Адрес IPFS или CID" placeholder="ipfs://… или CID" value={address} disabled={busy}
      onChange={e=>{setAddress(e.target.value);setPlan(undefined);setMessage("");}}/>
    {plan&&<p>{plan.title} · {fmt(plan.tracks.reduce((n,t)=>n+t.size,0))}</p>}
    <small>Сайт сохраняется в личном кэше. Для ролика нужна квота в медиатеке. Закреплённые тома будут доступны контактам.</small>
    <div className="an-transfer-buttons">
      {busy?<button type="button" onClick={()=>ref.current?.abort()}>Остановить поиск</button>:<>
        {!plan&&<button type="button" data-queue-site disabled={!state.online||!address.trim()||state.busy} onClick={()=>void add(true)}>Сайт офлайн</button>}
        <button type="button" data-queue-video disabled={!state.online||!address.trim()||state.busy} onClick={()=>void add(false)}>{plan?"Закрепить и раздавать":"Проверить видео"}</button>
      </>}
    </div>
    {message&&<small role="status">{message}</small>}
  </details>;
}

export function DownloadButton({browser=false,storage=false}:{browser?:boolean;storage?:boolean}){
  const {queue,state}=useDownloads();
  const dialog=useRef<HTMLDialogElement>(null);
  const [open,setOpen]=useState(false);
  if(!queue||!state)return null;
  return <>
    <button className={storage?"gs-action":(browser?"browser-icon-button":"altnet-header-tool")+" an-queue-open"} type="button"
      data-download-center={!storage||undefined} aria-label={storage?"Раздача и диск":"Сетевой центр · Загрузки"} title="Сетевой центр" onClick={()=>{
        setOpen(true);dialog.current?.showModal();void queue.reload();
      }}>
      <Download size={17}/>{storage?"Раздача и диск":state.items.length>0&&<b>{state.items.length}</b>}
    </button>
    <dialog ref={dialog} className="an-downloads an-network" aria-label="Сетевой центр" onClose={()=>setOpen(false)}>
      {open&&<>
        <div className="an-download-head"><div><small>{queue.profile==="anon"?"Tor · Анонимный":"Yggdrasil · Быстрый"}</small><h2>Сетевой центр</h2></div>
          <button type="button" title="Закрыть" aria-label="Закрыть загрузки" onClick={()=>dialog.current?.close()}><X size={19}/></button></div>
        <NetworkCenter storage={storage}>
          <small>Очередь · Проверено за сеанс {fmt(state.traffic)}</small>
          <AddTransfer/>
          <TransferList/>
          <small>После входа в профиль активные загрузки продолжатся автоматически. Лимит действует на следующие запросы очереди. Считаем проверенные данные без служебного трафика.</small>
        </NetworkCenter>
      </>}
    </dialog>
  </>;
}
