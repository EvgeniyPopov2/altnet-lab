import {useEffect,useRef,useState} from "react";
import {HardDrive,RefreshCw,ShieldCheck,Trash2} from "lucide-react";
import {fileTransfer,type ContactDevice,type Deposit,type Held} from "../../core/identity/fileTransfer";
import {type Profile} from "../../core/identity/accountService";
import type {Peer} from "../../core/communities/rooms";

export function HelperPicker({options,value,change}:{options:ContactDevice[];value:string;change:(id:string)=>void}){
  if(!options.length)return null;
  return <label className="cf-route"><HardDrive size={15}/> Доставка
    <select data-attachment-route="" value={value} onChange={e=>change(e.target.value)}>
      <option value="">Напрямую</option>
      <option value="auto">Авто · доверенные хранители</option>
      {options.map(p=><option key={p.device} value={p.device}>Через {p.label}</option>)}
    </select>
  </label>;
}

export function Custody({profile,peer}:{profile:Profile;peer:Peer}){
  const [offers,setOffers]=useState<Deposit[]>([]);
  const [held,setHeld]=useState<Held[]>([]);
  const [notice,setNotice]=useState("");
  const [busy,setBusy]=useState(false);
  const current=useRef<AbortController|null>(null);
  useEffect(()=>()=>{current.current?.abort();},[]);
  async function run(op:"refresh"|"keep"|"drop",row?:Deposit|Held){
    if(current.current)return;
    const c=new AbortController();
    current.current=c;
    setBusy(true);setNotice("");
    if(op==="refresh")setOffers([]);
    try{
      const api=fileTransfer(profile,peer.id,peer.device,c.signal);
      if(op==="drop"&&row)await api.drop(row.id);
      if(op==="keep"&&row&&"header" in row){
        await api.keep(row,(_,part,total)=>setNotice("Сохранение · "+part+" / "+total));
        setNotice("Копия сверена. Получатель может забрать её, пока вы в сети.");
      }
      setHeld(await api.held());
      if(op==="refresh"){
        setOffers(await api.offers());
      }
    }catch{if(!c.signal.aborted)setNotice("Не удалось завершить. Проверьте соединение и место на диске.");}
    finally{current.current=null;setBusy(false);}
  }
  return <details className="cf-keeper" data-custody="" onToggle={e=>{if(e.currentTarget.open)void run("refresh");}}>
    <summary><HardDrive size={16}/> Хранить для этого контакта</summary>
    <p>Содержимое зашифровано. Видны объём, срок и отпечаток адресата. Восстановление частей выполняется у назначенных хранителей. Квота задаётся в сетевом центре, в разделе «Раздача и диск».</p>
    <button type="button" disabled={busy} onClick={()=>void run("refresh")}><RefreshCw size={14}/> Проверить поручения</button>
    {offers.filter(x=>!x.plan&&!held.some(h=>h.id===x.id&&h.complete)).map(x=>
      <div className="cf-row" key={x.id}><span>№ {x.id.slice(-8)} · {Math.ceil(x.size/1024)} КиБ</span>
      <button type="button" disabled={busy} data-keep-file="" onClick={()=>void run("keep",x)}>
        {held.some(h=>h.id===x.id)?"Продолжить":"Сохранить копию"}</button></div>)}
    {held.map(h=><div key={h.id} className="cf-row" data-held-file={h.complete}>
      <span><ShieldCheck size={14}/> {h.complete?h.lane!==undefined?"Фрагмент "+(h.lane+1)+" из "+(h.lanes??3):"Храню":h.lane!==undefined&&h.lane>=(h.lanes??3)?"Резерв · ждёт":"Частично"} · {h.id.slice(-8)} · до {new Date(h.until*1000).toLocaleDateString("ru-RU")}</span>
      <button disabled={busy} type="button" aria-label="Удалить копию" onClick={()=>void run("drop",h)}><Trash2 size={14}/></button>
    </div>)}
    {busy&&<progress/>}
    {notice&&<p role="status">{notice}</p>}
    {!notice&&!busy&&!held.length&&!offers.length&&<p>Поручений нет</p>}
  </details>;
}
