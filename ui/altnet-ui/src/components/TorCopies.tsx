import {useEffect,useRef,useState} from "react";
import {HardDrive,ShieldCheck,X,RefreshCw,Network,Layers3,SlidersHorizontal} from "lucide-react";
import {SpaceMeter,CopyGoal,Resilience,type Health,type Item} from "./StorageOverview";
import MovieLibrary from "./MovieLibrary";
import {fmt} from "./storageFormat";
import {workspaceRecords} from "../core/nativeWorkspaceRecords";
import "./torCopies.css";

const mib=2**20;
type Usage={extend?:boolean;assist?:boolean;accept?:boolean;balance?:boolean;relief?:boolean;free?:number|null;health?:(Health & {indirect?:boolean})|null;publication?:{cid:string;bytes:number}|null;inspected?:{cid:string;health:Health|null};suggestedMiB?:number;online:boolean;quota:number;reserve:number;used:number|null;additional:number;items:Item[];striped?:boolean;automatic?:boolean;distribute?:boolean;custodians?:number|null;standby?:number;repair?:boolean;transfers?:{speedChoices?:number;chosenKiBps?:number;alternativeKiBps?:number;copyRetries?:number;copyReadErrors?:number;copyVerifyErrors?:number;copyWriteErrors?:number;viaBytes?:number;repaired:number;placedBytes:number;repairBytes:number}};
type Action="status"|"configure"|"pin"|"unpin";
const valid=(text:string)=>/^\d{1,7}$/.test(text)&&Number(text)<=8388608;

export default function TorCopies({cid,embedded=false}:{cid?:string;embedded?:boolean}){
  const dialog=useRef<HTMLDialogElement>(null);
  const [usage,setUsage]=useState<Usage>(),[busy,setBusy]=useState(false);
  const [suggested,setSuggested]=useState(false);
  const [quota,setQuota]=useState("0"),[reserve,setReserve]=useState("512");
  const [automatic,setAutomatic]=useState(false),[distribute,setDistribute]=useState(false);
  const [striped,setStriped]=useState(false),[repair,setRepair]=useState(false);
  const [note,setNote]=useState(""),[error,setError]=useState(""),[remove,setRemove]=useState("");
  useEffect(()=>()=>{dialog.current?.close();},[]);
  const native=workspaceRecords();
  const windows=typeof window!=="undefined" && window.location.protocol==="resource:" ? window.altNetSecurity?.torCopies : undefined;
  const [archive,setArchive]=useState<ArrayBuffer>();
  const [balance,setBalance]=useState(false);
  const [extend,setExtend]=useState(false),[assist,setAssist]=useState(false),[accept,setAccept]=useState(false);
  const [filter,setFilter]=useState(""),[order,setOrder]=useState("size");
  const [inspect,setInspect]=useState(""),[open,setOpen]=useState(embedded);
  const [updated,setUpdated]=useState(0);
  const generation=useRef(0);
  const loaded=!!usage;
  const pinned=usage?.items.find(item=>item.cid===cid);
  const dirty=usage && (Number(quota)*mib!==usage.quota || Number(reserve)*mib!==usage.reserve ||
    extend!==!!usage.extend || assist!==!!usage.assist || accept!==!!usage.accept ||
    balance!==!!usage.balance || automatic!==!!usage.automatic || distribute!==!!usage.distribute || striped!==!!usage.striped || repair!==!!usage.repair);
  useEffect(()=>{
    if(!open || busy || !loaded)return;
    let active=true,reading=false;
    const seq=generation.current;
    const refresh=async()=>{
      if(document.hidden||reading||(!embedded&&!dialog.current?.open)||seq!==generation.current)return;
      reading=true;
      const request={op:"status" as const,key:inspect};
      try{
        const row=windows?await windows(request):(await native!.batch("tor-replica-settings",[request]))[0];
        if(active && seq===generation.current){
          setUsage(row as Usage);setUpdated(Date.now());
        }
      }catch{
        if(active && seq===generation.current){
          setUsage(undefined);setError("Обновление недоступно. Проверьте профиль и откройте хранилище заново.");
        }
      }finally{reading=false;}
    };
    const timer=setInterval(refresh,20000);
    document.addEventListener("visibilitychange",refresh);
    return ()=>{active=false;clearInterval(timer);document.removeEventListener("visibilitychange",refresh);};
  },[open,busy,loaded,inspect,native,windows,embedded]);
  useEffect(()=>{
    if(embedded)void act("status");
    // Последующие обновления статистики сохраняют редактируемые поля.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  },[embedded]);
  if(!native?.linuxSites&&!windows)return null;
  const items=(usage?.items??[]).filter(i=>(order!=="parts"||i.group!==undefined) &&
    (order!=="whole"||i.group===undefined) && i.cid.includes(filter.trim().toLowerCase()))
    .sort((a,b)=>order==="name"?a.cid.localeCompare(b.cid):b.bytes-a.bytes);
  async function act(op:Action,key="",pause=false){
    if((!native&&!windows)||busy)return;
    generation.current++;
    setBusy(true);setError("");setNote("");setRemove("");
    try{
      const value=op==="configure"?{
        balance:!pause&&automatic&&balance&&Number(quota)>0,
        extend:pause?!!usage?.extend:distribute&&!striped&&extend,
        assist:!pause&&automatic&&assist&&Number(quota)>0,
        accept:!pause&&automatic&&accept&&Number(quota)>0,
        quota:pause?0:Number(quota),reserve:pause&&usage?usage.reserve/mib:Number(reserve),
        automatic:!pause&&Number(quota)>0&&automatic,distribute:pause?!!usage?.distribute:distribute,
        striped:pause?!!usage?.striped:distribute&&striped,repair:!pause&&automatic&&repair&&Number(quota)>0
      }:undefined;
      const row=windows?await windows({op,key,value,...(op==="pin"?{archive}:{})}):
        (await native!.batch("tor-replica-settings",[{op,key,value}]))[0];
      const next=row as Usage;
      if(windows && cid && op!=="pin" && !next.items.some(item=>item.cid===cid)){
        const {cachedAnonArchive}=await import("../core/sites/ipfsSiteCache");
        const car=await cachedAnonArchive(cid).catch(()=>undefined);
        if(dialog.current?.open)setArchive(car);
      }else setArchive(undefined);
      setExtend(!!next.extend);setAssist(!!next.assist);setAccept(!!next.accept);
      setUsage(next);setUpdated(Date.now());setBalance(!!next.balance);setInspect(next.inspected?.cid??"");
      setSuggested(false);setQuota(String(next.quota/mib));setReserve(String(next.reserve/mib));
      setAutomatic(!!next.automatic);setDistribute(!!next.distribute);setStriped(!!next.striped);setRepair(!!next.repair);
      if(op==="configure")setNote(next.quota?"Лимит сохранён.":next.distribute?"Распределение своих публикаций включено. Приём чужих копий выключен.":"Раздача копий остановлена. Закреплённые файлы сохранены.");
      if(op==="pin")setNote("Копия закреплена. Контакты увидят её после обновления через Tor.");
      if(op==="unpin")setNote("Раздача этой копии остановлена. Кэш браузера сохранён.");
    }catch{
      setError(op==="status"?"Откройте анонимный профиль и настройте обмен через Tor.":
        "Изменение не подтверждено. Проверьте свободное место, лимит и доступность копии в браузере.");
    }finally{setBusy(false);}
  }
  const controls=<div className="tc-body">
      {usage && <>
        <SpaceMeter usage={usage} tor/>
        {!embedded && native?.linuxSites && open && <MovieLibrary profile="anon" available={usage.additional} refresh={()=>void act("status")}/>}
        <p>Копии доступны проверенным контактам, пока открыт профиль и включён взаимный обмен карточками. Просмотр сайта не включает раздачу.</p>
        <fieldset disabled={busy}>
          {native?.linuxSites&&<div className="tc-kicker"><Network size={15}/>Моя публикация</div>}
          {native?.linuxSites && <label className="tc-choice"><input type="checkbox" data-copy-distribute checked={distribute} onChange={e=>{setDistribute(e.target.checked);if(!e.target.checked){setStriped(false);setExtend(false);}}}/>
            <span><b>Распределять мои публикации</b>Только активный сайт Tor из моей карточки. Снятие публикации не удалит копии у контактов.</span>
          </label>}
          {native?.linuxSites && distribute && <div className="tc-mode">
            <label className="tc-choice"><input type="checkbox" data-copy-striped checked={striped} onChange={e=>{setStriped(e.target.checked);if(e.target.checked)setExtend(false);}}/>
              <span><b>Хранить по частям</b>{striped?
                "Три хранителя получают по две части. Для открытия нужны две разные пары. Для замены без автора хранители включают восстановление.":
                "Две полные копии. Если два разных контакта за пять минут получат сайт от вас, начнётся поиск третьего хранителя."}</span>
            </label>
            {!striped&&<label className="tc-choice"><input type="checkbox" data-copy-extend checked={extend} onChange={e=>setExtend(e.target.checked)}/>
              <span><b>Найти хранителя через знакомого</b>Если прямых копий меньше двух, попросить один проверенный контакт предложить сайт своему знакомому через Tor.</span>
            </label>}
          </div>}
          {usage.distribute && distribute && !!usage.striped===striped && <section data-copy-coverage={usage.custodians??""} className="tc-report">
            {usage.publication&&<details><summary>Активный сайт · {fmt(usage.publication.bytes)}</summary><code>{usage.publication.cid}</code></details>}
            {usage.custodians===undefined?<p>Для распределения опубликуйте сайт AltNet через Tor.</p>:
             usage.custodians===null?<p>Добавьте CID в свою карточку и включите обмен карточками с контактами.</p>:
             <>
               {striped?<><strong>{usage.custodians*2} из 6 частей</strong>
                <div className="tc-stripes">
                 {[0,1,2].map(n=><span key={n} className={(usage.health?usage.health.groups[n]>0:n<usage.custodians!)?"tc-present":""}>
                    {n*2+1} + {n*2+2}
                 </span>)}
                </div></>:<CopyGoal target={usage.health?.target} total={usage.custodians} stable={usage.health?.stableFull??0}/>}
               <Resilience health={usage.health} striped={striped}/>
               {usage.extend&&extend&&!striped&&(usage.health?.indirect||(usage.health?.stableFull??0)<2)&&<p data-copy-indirect={usage.health?.indirect?"yes":"no"}>
                 {usage.health?.indirect?"Знакомый подтвердил ещё одну копию. Она не входит в число прямых.":
                   "Ждём подтверждения от знакомого."}
               </p>}
             </>}
          </section>}
          <div className="tc-kicker tc-sub"><SlidersHorizontal size={15}/>Приём и лимиты</div>
          <label className="tc-choice"><input type="checkbox" data-copy-auto checked={automatic} onChange={e=>{
            setAutomatic(e.target.checked);
            if(e.target.checked && quota==="0" && !usage.quota && usage.suggestedMiB && Number(reserve)*mib===usage.reserve){
              setQuota(String(usage.suggestedMiB));setSuggested(true);
            }
            if(!e.target.checked){
              setRepair(false);setBalance(false);setAssist(false);setAccept(false);
              if(suggested){setQuota("0");setSuggested(false);}
            }
          }}/>
            <span><b>Стать хранителем</b>Принимать целые сайты или пары частей от контактов. Публичные файлы хранятся на диске без шифрования.</span>
          </label>
          {automatic && <div className="tc-mode">
            <label className="tc-choice"><input type="checkbox" data-copy-assist checked={assist} onChange={e=>setAssist(e.target.checked)}/>
              <span><b>Помогать с поиском</b>По просьбе автора предложить одному добровольцу полную копию с этого диска. Список контактов остаётся у вас.</span>
            </label>
            <label className="tc-choice"><input type="checkbox" data-copy-accept checked={accept} onChange={e=>setAccept(e.target.checked)}/>
              <span><b>Принимать по рекомендации</b>Доверять выбору знакомого, даже если вы не знаете автора. Клиент проверит сайт по CID и учтёт его в лимите Tor.</span>
            </label>
            <label className="tc-choice"><input type="checkbox" data-copy-balance checked={balance} onChange={e=>setBalance(e.target.checked)}/>
              <span><b>Перераспределять нагрузку</b>Попросить подстраховку при затяжной отдаче или нехватке места. При заполнении лимита на 90% или приближении к резерву приём остановится. Копии останутся на диске.</span>
            </label>
            <label className="tc-choice"><input type="checkbox" data-copy-repair checked={repair} onChange={e=>setRepair(e.target.checked)}/>
              <span><b>Восстанавливать части без автора</b>После трёх минут без хранителя сообщать CID проверенному добровольцу и принимать такие запросы. Для замены загружаются две пары, сохраняется одна.</span>
            </label>
          </div>}
          {!!usage.transfers?.speedChoices && <p data-copy-speed>
            При последнем выборе скорость хранителей составила {usage.transfers.chosenKiBps} и {usage.transfers.alternativeKiBps} КиБ/с. Вложения загружены с более быстрого узла.
          </p>}
          {!!usage.transfers?.copyRetries && <p data-copy-retries>Повторных попыток записи за сеанс — {usage.transfers.copyRetries}. Для них повторная загрузка не требовалась.</p>}
          {usage.transfers && !!(usage.transfers.copyReadErrors || usage.transfers.copyVerifyErrors || usage.transfers.copyWriteErrors) &&
            <p className="tc-warn" data-copy-errors>Сбои автосохранения за сеанс. Получение — {usage.transfers.copyReadErrors??0}, проверка — {usage.transfers.copyVerifyErrors??0}, запись — {usage.transfers.copyWriteErrors??0}.</p>}
          {!!usage.transfers?.viaBytes && <p data-copy-via>По рекомендации за сеанс получено {fmt(usage.transfers.viaBytes)}.</p>}
          {usage.transfers && (usage.transfers.placedBytes>0 || usage.transfers.repaired>0) && <p data-copy-traffic>
            За сеанс от авторов получено {fmt(usage.transfers.placedBytes)}. Восстановлено пар — {usage.transfers.repaired}, загружено {fmt(usage.transfers.repairBytes)}. Учтены данные успешных размещений.
          </p>}
          {usage.automatic && <p data-copy-standby={usage.standby??0}>В резерве полных копий — {usage.standby??0}. Разрешение автора действует до суток в этом сеансе.</p>}
          {suggested && <p data-copy-suggestion>Предлагаем {fmt(Number(quota)*mib)} с учётом места на диске. Файлы занимают место по мере загрузки. Лимит начнёт действовать после нажатия «Применить».</p>}
          {automatic && !Number(quota) && <p role="status">Для автоматического приёма задайте лимит больше нуля.</p>}
          <div className="tc-grid">
            <label>Лимит, МиБ<input type="number" data-copy-quota min="0" max="8388608" value={quota} onChange={e=>{setSuggested(false);setQuota(e.target.value);if(e.target.value==="0"){setAutomatic(false);setRepair(false);setBalance(false);setAssist(false);setAccept(false);}}}/></label>
            <label>Оставить свободными, МиБ<input type="number" data-copy-reserve min="0" max="8388608" value={reserve} onChange={e=>setReserve(e.target.value)}/></label>
          </div>
          <div className="tc-actions">
            {[128,512,1024,5120,10240].map(n=><button type="button" data-copy-preset={n} key={n} aria-pressed={Number(quota)===n} onClick={()=>{setSuggested(false);setQuota(String(n));}}>{fmt(n*mib)}</button>)}
            <button type="button" className="tc-primary" data-copy-apply disabled={!dirty||!valid(quota)||!valid(reserve)||(automatic&&!Number(quota))} onClick={()=>void act("configure")}>Применить</button>
          </div>
          {dirty&&valid(quota)&&valid(reserve)&&usage.free!=null&&usage.used!==null&&<p data-copy-estimate>
            После применения можно добавить {fmt(Math.max(0,Math.min(Number(quota)*mib-usage.used,usage.free-Number(reserve)*mib)))}.
            {Number(quota)>0 && Number(quota)*mib<usage.used?" Новая квота меньше занятого места. Текущие файлы сохранятся.":""}
          </p>}
          <p>Лимит 0 останавливает приём и раздачу копий без удаления файлов. Кэш просмотра учитывается отдельно. Контакт с известным CID может проверить наличие копии.</p>
          <div className="tc-actions">
            {!!usage.quota && <button type="button" data-copy-pause onClick={()=>void act("configure","",true)}>Остановить раздачу копий</button>}
            <small>Данные на {new Date(updated).toLocaleTimeString("ru-RU")} · обновление каждые 20 с</small>
          </div>
          {cid && !pinned && <section>
            <strong>Этот сайт</strong><code>{cid}</code>
            <p>Контакт, знающий CID, сможет узнать, что у вас есть копия. Она останется доступна и после снятия публикации автором.</p>
            <button type="button" className="tc-primary" data-copy-pin disabled={!!windows&&!archive||!usage.additional||dirty||usage.items.length>=256}
              onClick={()=>void act("pin",cid)}><ShieldCheck size={16}/>Закрепить и раздавать</button>
          </section>}
          {!!usage.items.length && <section><strong>Закреплённые копии</strong>
            <div className="tc-filters">
              <input type="search" aria-label="Найти по CID" placeholder="Найти по CID" value={filter} onChange={e=>{setFilter(e.target.value);setRemove("");}}/>
              <select aria-label="Порядок и тип копий" value={order} onChange={e=>{setOrder(e.target.value);setRemove("");}}>
                <option value="size">По размеру</option><option value="name">По CID</option>
                <option value="parts">Только части</option><option value="whole">Только целые</option>
              </select>
            </div>
            {!items.length&&<p>По этим условиям нет копий.</p>}
            {items.map(item=><div key={item.cid} className="tc-item">
              <code>{item.cid}</code>
              <div className="tc-actions"><span>{item.group!==undefined?`Части ${item.group*2+1} и ${item.group*2+2} из 6 · `:""}{fmt(item.bytes)}</span>
                <button type="button" data-copy-check disabled={dirty} onClick={()=>void act("status",inspect===item.cid?"":item.cid)}>
                {inspect===item.cid?"Скрыть":"Надёжность"}</button>
              {remove===item.cid?<><button type="button" onClick={()=>setRemove("")}>Отмена</button>
                  <button type="button" data-copy-confirm disabled={dirty} onClick={()=>void act("unpin",item.cid)}>Удалить с диска</button></>:
                  <button type="button" disabled={dirty} data-copy-remove={item.cid} onClick={()=>setRemove(item.cid)}>{item.group!==undefined?"Удалить части":"Удалить копию"}</button>}
              </div>
              {inspect===item.cid&&<Resilience stored health={usage.inspected?.health}/>}
              {remove===item.cid&&<p className="tc-warn">Эта копия будет удалена только с вашего диска. Доступность других копий не гарантирована.</p>}
            </div>)}
          </section>}
        </fieldset>
      </>}
      {busy && <p role="status">Проверяем хранилище…</p>}
      {note && <p role="status">{note}</p>}
      {error && <p role="alert">{error}</p>}
      </div>;
  if(embedded)return <section className="tor-copies" data-network-storage="anon">
    <button type="button" disabled={dirty||busy} data-copy-refresh onClick={()=>void act("status",inspect)}><RefreshCw size={15}/>Обновить статистику</button>
    {controls}</section>;
  return <div className="tor-copies">
    <button type="button" className="tc-open" data-tor-copies disabled={busy} onClick={()=>{
      setUsage(undefined);setFilter("");setOrder("size");setOpen(true);
      dialog.current?.showModal();dialog.current?.scrollTo(0,0);void act("status");
    }}><HardDrive size={16}/>{cid?(pinned?.group!==undefined?"Хранятся 2 части":pinned?"Копия закреплена":"Хранить копию для сети"):"Хранилище сети"}</button>
    <dialog ref={dialog} onClose={()=>{setOpen(false);setArchive(undefined);}} aria-label="Хранилище сети">
      <header><div className="tc-badge"><Layers3 size={22}/></div>
        <div className="tc-title"><h2>Хранилище сети</h2><small>Tor · Анонимный профиль</small></div>
        <button type="button" aria-label="Обновить статистику" title="Обновить статистику" data-copy-refresh disabled={dirty||busy} onClick={()=>void act("status",inspect)}><RefreshCw size={16}/></button>
        <button type="button" data-copy-close aria-label="Закрыть" onClick={()=>dialog.current?.close()}><X size={18}/></button>
      </header>
      {controls}
    </dialog>
  </div>;
}
