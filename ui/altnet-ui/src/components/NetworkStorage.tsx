import { useEffect, useRef, useState } from "react";
import { SITE_MAX_CAR_BYTES } from "../core/sites/ipfsSitePackage";
import { verifyCar } from "../core/sites/ipfsSiteCache";
import { usePrivacyProfile } from "../core/settings/profile";
import TorCopies from "./TorCopies";
import {SpaceMeter,type Space} from "./StorageOverview";
import {fmt} from "./storageFormat";

type Permissions={automatic:boolean;distribute:boolean};
type Usage = Space & {directory?:string;count?:number;contacts?:Permissions;
  stats?:{copies:number;relief:number;published:boolean;stored:number;received:number}};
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
  const [draft,setDraft]=useState<Permissions>();
  const rights=draft??usage?.contacts;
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
  useEffect(()=>{
    if(!open || busy)return;
    let active=true,reading=false;
    const timer=setInterval(async()=>{
      if(document.hidden||reading)return;
      reading=true;
      try{
        const [u]=await window.altNetRecords!.batch("replica-settings",[{op:"status",key:""}]);
        if(active)setUsage(u as Usage);
      }catch{if(active)setUsage(undefined);}
      finally{reading=false;}
    },12000);
    return ()=>{active=false;clearInterval(timer);};
  },[open,busy]);
  function invalidate(){setConfirm(false);revision.current++;setChecked(undefined);setNote("");}
  async function perform(op:"configure"|"pin"|"unpin"|"contacts"){
    setBusy(true);setNote("");setConfirm(false);
    try{
      const value=op==="configure"?{directory,quota:Number(quota),reserve:Number(reserve)}:op==="pin"?checked:op==="contacts"?rights:undefined;
      const [result]=await window.altNetRecords!.batch("replica-settings",[{op,key:cid.trim(),value}]);
      setUsage(result as Usage);setChecked(undefined);
      if(op==="contacts"||op==="configure")setDraft(undefined);
      setNote(op==="contacts"?"Разрешения быстрого профиля сохранены.":op==="configure"?"Квота сохранена.":op==="pin"?"Публичная копия закреплена.":"Публичная копия удалена.");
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
  return <details data-fast-store className="tor-copies tc-fast px-4 py-2 text-sm" onToggle={e=>{setOpen(e.currentTarget.open);setDraft(undefined);}}>
    <summary>Место для сети</summary>
    {open && <div className="grid gap-2 py-2">
      {usage&&<SpaceMeter usage={usage}/>}
      <p>Быстрый профиль · Yggdrasil. Хранилище и выбранный диск используются отдельно от копий Tor.</p>
      {usage?.contacts && rights?<section className="tc-mode" data-fast-contacts>
        <strong className="tc-kicker">Проверенные контакты</strong>
        <fieldset disabled={busy}>
          <label className="tc-choice"><input type="checkbox" data-fast-publish checked={rights.distribute}
            onChange={e=>setDraft({...rights,distribute:e.target.checked})}/>
            <span><b>Распределять мой сайт</b>Только активный сайт из моей подписанной карточки, опубликованный для Yggdrasil. Цель — два разных хранителя.</span>
          </label>
          <label className="tc-choice"><input type="checkbox" data-fast-auto checked={rights.automatic}
            disabled={!usage.quota&&!rights.automatic} onChange={e=>setDraft({...rights,automatic:e.target.checked})}/>
            <span><b>Принимать и раздавать копии</b>{usage.quota?
              "Все закреплённые публичные сайты станут доступны проверенным контактам. При заполнении лимита на 90% или нехватке места приём приостановится.":
              "Сначала укажите каталог и выделите место ниже. Публичные файлы хранятся без шифрования."}</span>
          </label>
          <button type="button" className="tc-primary" data-fast-apply disabled={rights.automatic===usage.contacts.automatic && rights.distribute===usage.contacts.distribute}
            onClick={()=>void perform("contacts")}>Применить разрешения</button>
        </fieldset>
        {usage.contacts.distribute && <div className="tc-report" data-fast-report={usage.stats?.copies??0}>
          {usage.stats?.published?<><b>Копий у контактов · {usage.stats.copies} из 2 целевых</b>
            <p>Допустимо отключений — {Math.max(0,usage.stats.copies-1)}. Просят разгрузки — {usage.stats.relief}.</p>
            <p>По объявлениям за 150 секунд. Несколько устройств владельца считаются вместе.</p></>:
            <p>Ожидаем публикацию для Yggdrasil с CID из вашей карточки.</p>}
        </div>}
        {usage.contacts.automatic && <p data-fast-traffic>Принято за сеанс · {usage.stats?.stored??0} · {fmt(usage.stats?.received??0)}</p>}
        <p>Обмен идёт при открытом быстром профиле. Во время звонка передача копий приостанавливается.</p>
      </section>:<p>Для обмена с контактами разблокируйте быстрый профиль и дождитесь подключения к Yggdrasil.</p>}
      <button disabled={busy} onClick={()=>{invalidate();setDraft(undefined);setRefresh(n=>n+1);}}>Обновить с диска</button>
      {!!usage?.items?.length&&<details>
        <summary>Копий на диске · {usage.count}</summary>
        {(usage.count??0)>64&&<p>Показаны 64 крупнейшие копии.</p>}
        {usage.items.map(item=><div className="tc-item" key={item.cid}>
          <code>{item.cid}</code>
          <button disabled={busy} onClick={()=>{invalidate();setCid(item.cid);}}>Выбрать · {fmt(item.bytes)}</button>
        </div>)}
      </details>}
      <label>Каталог диска или подключённого NAS <input data-fast-directory value={directory} disabled={busy || !!usage?.directory} placeholder="/mnt/altnet" onChange={e=>setDirectory(e.target.value)}/></label>
      <label>Квота, ГиБ <input data-fast-quota type="number" min="0" step="1" value={quota} onChange={e=>setQuota(e.target.value)}/></label>
      <label>Оставлять свободными, ГиБ <input data-fast-reserve type="number" min="0" step="1" value={reserve} onChange={e=>setReserve(e.target.value)}/></label>
      <button data-fast-save disabled={busy || !directory.trim() || !quota || !reserve} onClick={()=>void perform("configure")}>Применить квоту</button>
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
