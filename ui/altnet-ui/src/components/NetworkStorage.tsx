import { useEffect, useRef, useState } from "react";
import { SITE_MAX_CAR_BYTES } from "../core/sites/ipfsSitePackage";
import { verifyCar } from "../core/sites/ipfsSiteCache";
import { usePrivacyProfile } from "../core/settings/profile";
import TorCopies from "./TorCopies";
import {SpaceMeter,type Space} from "./StorageOverview";
import {fmt} from "./storageFormat";

type Usage = Space & {directory?:string;count?:number};
const gib=2**30;

export default function NetworkStorage({panic}:{panic:boolean}){
  const [profile]=usePrivacyProfile();
  if(panic)return null;
  if(profile==="anon")return <TorCopies/>;
  return window.altNetRecords?.linuxSites?<Storage/>:null;
}

function Storage(){
  const [open,setOpen]=useState(false),[usage,setUsage]=useState<Usage>();
  const [directory,setDirectory]=useState(""),[quota,setQuota]=useState("0"),[reserve,setReserve]=useState("10");
  const [file,setFile]=useState<File>(),[cid,setCid]=useState("");
  const [checked,setChecked]=useState<ArrayBuffer>(),[note,setNote]=useState(""),[busy,setBusy]=useState(false);
  const revision=useRef(0);
  const [confirm,setConfirm]=useState(false);
  const [refresh,setRefresh]=useState(0);
  useEffect(()=>{
    if(!open)return;
    let active=true;
    window.altNetRecords!.batch("replica-settings",[{op:"status",key:""}]).then(([result])=>{
      if(!active)return;
      const u=result as Usage;setUsage(u);setDirectory(u.directory??"");setQuota(String(u.quota/gib));setReserve(String((u.reserve??10*gib)/gib));
    }).catch(()=>{if(active)setNote("Выбранный том недоступен.");});
    return ()=>{active=false;};
  },[open,refresh]);
  function invalidate(){setConfirm(false);revision.current++;setChecked(undefined);setNote("");}
  async function perform(op:"configure"|"pin"|"unpin"){
    setBusy(true);setNote("");setConfirm(false);
    try{
      const value=op==="configure"?{directory,quota:Number(quota),reserve:Number(reserve)}:op==="pin"?checked:undefined;
      const [result]=await window.altNetRecords!.batch("replica-settings",[{op,key:cid.trim(),value}]);
      setUsage(result as Usage);setChecked(undefined);
      setNote(op==="configure"?"Квота сохранена.":op==="pin"?"Публичная копия закреплена.":"Публичная копия удалена.");
    }catch{setNote("Операция отклонена. Проверьте том, CID, квоту и свободный остаток.");}
    finally{setBusy(false);}
  }
  async function checkFile(){
    if(!file)return;
    const run=++revision.current;setBusy(true);setChecked(undefined);setNote("");
    try{
      if(file.size>SITE_MAX_CAR_BYTES)throw Error();
      const bytes=await file.arrayBuffer();
      await verifyCar(new Uint8Array(bytes),cid.trim());
      if(run===revision.current){setChecked(bytes);setNote("Содержимое сайта и CID проверены.");}
    }catch{if(run===revision.current)setNote("Не удалось проверить CAR и корневой CID.");}
    finally{setBusy(false);}
  }
  return <details className="tor-copies tc-fast px-4 py-2 text-sm" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>Место для сети</summary>
    {open && <div className="grid gap-2 py-2">
      {usage&&<SpaceMeter usage={usage}/>}
      <p>Быстрый профиль · Yggdrasil. Хранилище и выбранный диск используются отдельно от копий Tor.</p>
      <button disabled={busy} onClick={()=>{invalidate();setRefresh(n=>n+1);}}>Обновить с диска</button>
      {!!usage?.items?.length&&<details>
        <summary>Копий на диске · {usage.count}</summary>
        {(usage.count??0)>64&&<p>Показаны 64 крупнейшие копии.</p>}
        {usage.items.map(item=><div className="tc-item" key={item.cid}>
          <code>{item.cid}</code>
          <button disabled={busy} onClick={()=>{invalidate();setCid(item.cid);}}>Выбрать · {fmt(item.bytes)}</button>
        </div>)}
      </details>}
      <label>Каталог диска или подключённого NAS <input value={directory} disabled={busy || !!usage?.directory} placeholder="/mnt/altnet" onChange={e=>setDirectory(e.target.value)}/></label>
      <label>Квота, ГиБ <input type="number" min="0" step="1" value={quota} onChange={e=>setQuota(e.target.value)}/></label>
      <label>Оставлять свободными, ГиБ <input type="number" min="0" step="1" value={reserve} onChange={e=>setReserve(e.target.value)}/></label>
      <button disabled={busy || !directory.trim() || !quota || !reserve} onClick={()=>void perform("configure")}>Применить квоту</button>
      <p>При нулевой квоте раздача копий выключена. Закрепляйте только публичные сайты. Их сможет запросить разрешённый пир через службу публикации Yggdrasil.</p>
      <label>Корневой CID <input value={cid} onChange={e=>{invalidate();setCid(e.target.value);}}/></label>
      <label>Файл сайта CAR <input type="file" accept=".car" onChange={e=>{invalidate();setFile(e.target.files?.[0]);}}/></label>
      <div><button disabled={busy || !file || !cid.trim() || !usage?.quota} onClick={()=>void checkFile()}>Проверить сайт</button>
      <button disabled={busy || !checked || !usage?.quota} onClick={()=>void perform("pin")}>Закрепить для сети</button>
      {!confirm?<button disabled={busy || !cid.trim()} onClick={()=>setConfirm(true)}>Удалить копию по CID</button>:
        <><code>{cid.trim()}</code><button onClick={()=>setConfirm(false)}>Отмена</button>
        <button data-copy-confirm disabled={busy} onClick={()=>void perform("unpin")}>Удалить с диска</button></>}</div>
      {note && <p role="status">{note}</p>}
    </div>}
  </details>;
}
