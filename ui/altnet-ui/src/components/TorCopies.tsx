import {useEffect,useRef,useState} from "react";
import {HardDrive,ShieldCheck,X} from "lucide-react";
import {workspaceRecords} from "../core/nativeWorkspaceRecords";
import "./torCopies.css";

const mib=2**20;
type Usage={online:boolean;quota:number;reserve:number;used:number|null;additional:number;items:{cid:string;bytes:number}[]};
type Action="status"|"configure"|"pin"|"unpin";
const fmt=(bytes:number)=>new Intl.NumberFormat("ru-RU",{maximumFractionDigits:1}).format(bytes>=mib?bytes/mib:bytes/1024)+(bytes>=mib?" МиБ":" КиБ");
const valid=(text:string)=>/^\d{1,7}$/.test(text)&&Number(text)<=8388608;

export default function TorCopies({cid}:{cid?:string}){
  const dialog=useRef<HTMLDialogElement>(null);
  const [usage,setUsage]=useState<Usage>(),[busy,setBusy]=useState(false);
  const [quota,setQuota]=useState("0"),[reserve,setReserve]=useState("512");
  const [note,setNote]=useState(""),[error,setError]=useState(""),[remove,setRemove]=useState("");
  useEffect(()=>()=>{dialog.current?.close();},[]);
  const native=workspaceRecords();
  if(!native?.linuxSites)return null;
  const pinned=usage?.items.some(item=>item.cid===cid);
  const dirty=usage && (Number(quota)*mib!==usage.quota || Number(reserve)*mib!==usage.reserve);
  async function act(op:Action,key="",limit=quota){
    if(!native||busy)return;
    setBusy(true);setError("");setNote("");setRemove("");
    try{
      const value=op==="configure"?{quota:Number(limit),reserve:Number(reserve)}:undefined;
      const [row]=await native.batch("tor-replica-settings",[{op,key,value}]);
      const next=row as Usage;
      setUsage(next);setQuota(String(next.quota/mib));setReserve(String(next.reserve/mib));
      if(op==="configure")setNote(next.quota?"Лимит сохранён.":"Раздача остановлена. Закреплённые файлы сохранены.");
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
    }}><HardDrive size={16}/>{cid?(pinned?"Копия закреплена":"Хранить копию для сети"):"Копии через Tor"}</button>
    <dialog ref={dialog} aria-label="Копии через Tor">
      <header><HardDrive size={21}/><h2>Копии через Tor</h2>
        <button type="button" data-copy-close aria-label="Закрыть" onClick={()=>dialog.current?.close()}><X size={18}/></button>
      </header>
      <p>Помогайте открывать сайты, когда автор офлайн. Только выбранные вами публичные сайты доступны проверенным контактам с взаимным обменом карточками, пока ваш профиль открыт.</p>
      {usage && <>
        <div className="tc-usage"><strong>{!usage.online?"Диск недоступен":!usage.quota?"Раздача выключена":"Раздача включена"}</strong>
          <span data-copy-count={usage.items.length}>{usage.items.length} / 256</span>
          <progress max={usage.quota||1} value={usage.quota?Math.min(usage.quota,usage.used??0):0}/>
          <span>Занято {usage.used===null?"—":fmt(usage.used)}</span><span>Доступно {fmt(usage.additional)}</span>
        </div>
        <fieldset disabled={busy}>
          <div className="tc-grid">
            <label>Лимит, МиБ<input type="number" data-copy-quota min="0" max="8388608" value={quota} onChange={e=>setQuota(e.target.value)}/></label>
            <label>Оставить свободными, МиБ<input type="number" data-copy-reserve min="0" max="8388608" value={reserve} onChange={e=>setReserve(e.target.value)}/></label>
          </div>
          <div className="tc-actions">
            {[128,512,1024].map(n=><button type="button" data-copy-preset={n} key={n} onClick={()=>setQuota(String(n))}>{n===1024?"1 ГиБ":n+" МиБ"}</button>)}
            <button type="button" className="tc-primary" data-copy-apply disabled={!dirty||!valid(quota)||!valid(reserve)} onClick={()=>void act("configure")}>Применить</button>
          </div>
          <p>Лимит 0 останавливает раздачу без удаления файлов. Кэш просмотра учитывается отдельно. Копии сохраняются на диске в открытом виде.</p>
          {!!usage.quota && <button type="button" data-copy-pause disabled={!valid(reserve)} onClick={()=>void act("configure","","0")}>Остановить раздачу</button>}
          {cid && !pinned && <section>
            <strong>Этот сайт</strong><code>{cid}</code>
            <p>Контакт, знающий CID, сможет узнать, что у вас есть копия. Она останется доступна и после снятия публикации автором.</p>
            <button type="button" className="tc-primary" data-copy-pin disabled={!usage.additional||dirty||usage.items.length>=256}
              onClick={()=>void act("pin",cid)}><ShieldCheck size={16}/>Закрепить и раздавать</button>
          </section>}
          {!!usage.items.length && <section><strong>Закреплённые копии</strong>
            {usage.items.map(item=><div key={item.cid} className="tc-item">
              <code>{item.cid}</code>
              <div className="tc-actions"><span>{fmt(item.bytes)}</span>
                {remove===item.cid?<><button type="button" onClick={()=>setRemove("")}>Отмена</button>
                  <button type="button" data-copy-confirm onClick={()=>void act("unpin",item.cid)}>Удалить с диска</button></>:
                  <button type="button" data-copy-remove={item.cid} onClick={()=>setRemove(item.cid)}>Удалить копию</button>}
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
