import {useEffect,useRef,useState} from "react";
import {HardDrive,ShieldCheck,X} from "lucide-react";
import {workspaceRecords} from "../core/nativeWorkspaceRecords";
import "./torCopies.css";

const mib=2**20;
type Usage={suggestedMiB?:number;online:boolean;quota:number;reserve:number;used:number|null;additional:number;items:{cid:string;bytes:number;group?:number}[];striped?:boolean;automatic?:boolean;distribute?:boolean;custodians?:number|null;standby?:number;repair?:boolean;transfers?:{repaired:number;placedBytes:number;repairBytes:number}};
type Action="status"|"configure"|"pin"|"unpin";
const fmt=(bytes:number)=>new Intl.NumberFormat("ru-RU",{maximumFractionDigits:1}).format(bytes>=1024*mib?bytes/(1024*mib):bytes>=mib?bytes/mib:bytes/1024)+(bytes>=1024*mib?" ГиБ":bytes>=mib?" МиБ":" КиБ");
const valid=(text:string)=>/^\d{1,7}$/.test(text)&&Number(text)<=8388608;

export default function TorCopies({cid}:{cid?:string}){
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
  if(!native?.linuxSites&&!windows)return null;
  const pinned=usage?.items.find(item=>item.cid===cid);
  const dirty=usage && (Number(quota)*mib!==usage.quota || Number(reserve)*mib!==usage.reserve ||
    automatic!==!!usage.automatic || distribute!==!!usage.distribute || striped!==!!usage.striped || repair!==!!usage.repair);
  async function act(op:Action,key="",pause=false){
    if((!native&&!windows)||busy)return;
    setBusy(true);setError("");setNote("");setRemove("");
    try{
      const value=op==="configure"?{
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
      setUsage(next);setSuggested(false);setQuota(String(next.quota/mib));setReserve(String(next.reserve/mib));
      setAutomatic(!!next.automatic);setDistribute(!!next.distribute);setStriped(!!next.striped);setRepair(!!next.repair);
      if(op==="configure")setNote(next.quota?"Лимит сохранён.":next.distribute?"Распределение своих публикаций включено. Приём чужих копий выключен.":"Раздача копий остановлена. Закреплённые файлы сохранены.");
      if(op==="pin")setNote("Копия закреплена. Контакты увидят её после обновления через Tor.");
      if(op==="unpin")setNote("Раздача этой копии остановлена. Кэш браузера сохранён.");
    }catch{
      setError(op==="status"?"Откройте анонимный профиль и настройте обмен через Tor.":
        "Изменение не подтверждено. Проверьте свободное место, лимит и доступность копии в браузере.");
    }finally{setBusy(false);}
  }
  return <div className="tor-copies">
    <button type="button" className="tc-open" data-tor-copies disabled={busy} onClick={()=>{
      setUsage(undefined);dialog.current?.showModal();void act("status");
    }}><HardDrive size={16}/>{cid?(pinned?.group!==undefined?"Хранятся 2 части":pinned?"Копия закреплена":"Хранить копию для сети"):"Копии через Tor"}</button>
    <dialog ref={dialog} onClose={()=>setArchive(undefined)} aria-label="Копии через Tor">
      <header><HardDrive size={21}/><h2>Копии через Tor</h2>
        <button type="button" data-copy-close aria-label="Закрыть" onClick={()=>dialog.current?.close()}><X size={18}/></button>
      </header>
      <p>Пока профиль открыт, копии доступны проверенным контактам с взаимным обменом карточками. Просмотр сайта сам по себе не включает раздачу.</p>
      {usage && <>
        <div className="tc-usage"><strong>{!usage.online?"Диск недоступен":!usage.quota?"Раздача копий выключена":"Раздача копий включена"}</strong>
          <span data-copy-count={usage.items.length}>{usage.items.length} / 256</span>
          <progress max={usage.quota||1} value={usage.quota?Math.min(usage.quota,usage.used??0):0}/>
          <span>Занято {usage.used===null?"—":fmt(usage.used)}</span><span>Доступно {fmt(usage.additional)}</span>
        </div>
        <fieldset disabled={busy}>
          {native?.linuxSites && <label className="tc-choice"><input type="checkbox" data-copy-distribute checked={distribute} onChange={e=>{setDistribute(e.target.checked);if(!e.target.checked)setStriped(false);}}/>
            <span><b>Распределять мои публикации</b>Только активный сайт Tor из моей карточки. Снятие публикации не удалит копии у контактов.</span>
          </label>}
          {native?.linuxSites && distribute && <div className="tc-mode">
            <label className="tc-choice"><input type="checkbox" data-copy-striped checked={striped} onChange={e=>setStriped(e.target.checked)}/>
              <span><b>Хранить по частям</b>{striped?
                "Три хранителя получают по две части. Для открытия нужны две разные пары. Для замены без автора хранители включают восстановление.":
                "Сейчас каждый из двух хранителей получает весь сайт. Если один уйдёт, его сможет заменить запасной контакт."}</span>
            </label>
            {striped && usage.striped && typeof usage.custodians==="number" && <div className="tc-stripes" aria-hidden="true">
              {[0,1,2].map(n=><span key={n} className={n<usage.custodians!?"tc-present":""}/>)}
            </div>}
          </div>}
          {usage.distribute && distribute && !!usage.striped===striped && <p data-copy-coverage={usage.custodians??""} role="status">
            {usage.custodians===undefined?"Для распределения опубликуйте сайт AltNet через Tor.":
             usage.custodians===null?"Добавьте CID в свою карточку и включите обмен карточками с контактами.":
             striped?<><strong>{usage.custodians*2} из 6 частей</strong> · {usage.custodians===3?"Есть запас на отказ одного хранителя.":usage.custodians===2?"Можно собрать сайт. Ждём третью пару для резерва.":"Для сборки пока не хватает частей."} По объявлениям контактов.</>:
             <>Хранителей с копией — <strong>{usage.custodians}</strong>. Желаемое число — 2. Сведения обновляются через Tor примерно раз в минуту.</>}
          </p>}
          <label className="tc-choice"><input type="checkbox" data-copy-auto checked={automatic} onChange={e=>{
            setAutomatic(e.target.checked);
            if(e.target.checked && quota==="0" && !usage.quota && usage.suggestedMiB && Number(reserve)*mib===usage.reserve){
              setQuota(String(usage.suggestedMiB));setSuggested(true);
            }
            if(!e.target.checked){
              setRepair(false);
              if(suggested){setQuota("0");setSuggested(false);}
            }
          }}/>
            <span><b>Стать хранителем</b>Хранить публичные сайты контактов без шифрования в пределах лимита. Принимаем копию или две подписанные части.</span>
          </label>
          {automatic && <div className="tc-mode">
            <label className="tc-choice"><input type="checkbox" data-copy-repair checked={repair} onChange={e=>setRepair(e.target.checked)}/>
              <span><b>Восстанавливать части без автора</b>После трёх минут без хранителя сообщать CID проверенному добровольцу и принимать такие запросы. Для замены загружаются две пары, сохраняется одна.</span>
            </label>
          </div>}
          {usage.transfers && (usage.transfers.placedBytes>0 || usage.transfers.repaired>0) && <p data-copy-traffic>
            За сеанс от авторов получено {fmt(usage.transfers.placedBytes)}. Восстановлено пар — {usage.transfers.repaired}, загружено {fmt(usage.transfers.repairBytes)}. Учтены данные успешных размещений.
          </p>}
          {usage.automatic && <p data-copy-standby={usage.standby??0}>В резерве полных копий — {usage.standby??0}. Разрешение автора действует до суток в этом сеансе.</p>}
          {suggested && <p data-copy-suggestion>Предлагаем {fmt(Number(quota)*mib)} с учётом места на диске. Файлы занимают место по мере загрузки. Лимит начнёт действовать после нажатия «Применить».</p>}
          {automatic && !Number(quota) && <p role="status">Для автоматического приёма задайте лимит больше нуля.</p>}
          <div className="tc-grid">
            <label>Лимит, МиБ<input type="number" data-copy-quota min="0" max="8388608" value={quota} onChange={e=>{setSuggested(false);setQuota(e.target.value);if(e.target.value==="0"){setAutomatic(false);setRepair(false);}}}/></label>
            <label>Оставить свободными, МиБ<input type="number" data-copy-reserve min="0" max="8388608" value={reserve} onChange={e=>setReserve(e.target.value)}/></label>
          </div>
          <div className="tc-actions">
            {[128,512,1024,5120,10240].map(n=><button type="button" data-copy-preset={n} key={n} aria-pressed={Number(quota)===n} onClick={()=>{setSuggested(false);setQuota(String(n));}}>{fmt(n*mib)}</button>)}
            <button type="button" className="tc-primary" data-copy-apply disabled={!dirty||!valid(quota)||!valid(reserve)||(automatic&&!Number(quota))} onClick={()=>void act("configure")}>Применить</button>
          </div>
          <p>Лимит 0 останавливает приём и раздачу копий без удаления файлов. Кэш просмотра учитывается отдельно. Контакт с известным CID может проверить наличие копии.</p>
          <div className="tc-actions">
            {!!usage.quota && <button type="button" data-copy-pause onClick={()=>void act("configure","",true)}>Остановить раздачу копий</button>}
            <button type="button" data-copy-refresh disabled={dirty} onClick={()=>void act("status")}>Обновить список</button>
          </div>
          {cid && !pinned && <section>
            <strong>Этот сайт</strong><code>{cid}</code>
            <p>Контакт, знающий CID, сможет узнать, что у вас есть копия. Она останется доступна и после снятия публикации автором.</p>
            <button type="button" className="tc-primary" data-copy-pin disabled={!!windows&&!archive||!usage.additional||dirty||usage.items.length>=256}
              onClick={()=>void act("pin",cid)}><ShieldCheck size={16}/>Закрепить и раздавать</button>
          </section>}
          {!!usage.items.length && <section><strong>Закреплённые копии</strong>
            {usage.items.map(item=><div key={item.cid} className="tc-item">
              <code>{item.cid}</code>
              <div className="tc-actions"><span>{item.group!==undefined?`Части ${item.group*2+1} и ${item.group*2+2} из 6 · `:""}{fmt(item.bytes)}</span>
                {remove===item.cid?<><button type="button" onClick={()=>setRemove("")}>Отмена</button>
                  <button type="button" data-copy-confirm onClick={()=>void act("unpin",item.cid)}>Удалить с диска</button></>:
                  <button type="button" data-copy-remove={item.cid} onClick={()=>setRemove(item.cid)}>{item.group!==undefined?"Удалить части":"Удалить копию"}</button>}
              </div></div>)}
          </section>}
        </fieldset>
      </>}
      {busy && <p role="status">Проверяем хранилище…</p>}
      {note && <p role="status">{note}</p>}
      {error && <p role="alert">{error}</p>}
    </dialog>
  </div>;
}
