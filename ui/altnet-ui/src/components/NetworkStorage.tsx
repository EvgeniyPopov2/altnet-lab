import { useEffect, useRef, useState } from "react";
import { SITE_MAX_CAR_BYTES } from "../core/sites/ipfsSitePackage";
import { prepareCarUpload } from "../core/sites/ipfsSiteCache";
import { usePrivacyProfile } from "../core/settings/profile";
import TorCopies from "./TorCopies";
import {CopyGoal,SpaceMeter,type Space} from "./StorageOverview";
import MovieLibrary from "./MovieLibrary";
import {fmt} from "./storageFormat";
import {watchCopies} from "./watchCopies";

type Permissions={automatic:boolean;distribute:boolean;extend?:boolean;assist?:boolean;accept?:boolean};
type Usage = Space & {directory?:string;count?:number;contacts?:Permissions;
  stats?:{copies:number;target?:number;relief:number;published:boolean;stored:number;received:number;indirect?:boolean;viaStored?:number;assisting?:boolean;speedChoices?:number;chosenKiBps?:number;alternativeKiBps?:number}};
const gib=2**30;

export default function NetworkStorage({panic}:{panic:boolean}){
  const [profile]=usePrivacyProfile();
  if(panic)return null;
  if(profile==="anon")return <TorCopies/>;
  return window.altNetRecords?.linuxSites?<Storage/>:null;
}

export function Storage({embedded=false}:{embedded?:boolean}){
  const [open,setOpen]=useState(embedded),[usage,setUsage]=useState<Usage>();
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
    let active=true;
    const read=async()=>{
      if(document.hidden)return;
      try{
        const [u]=await window.altNetRecords!.batch("replica-settings",[{op:"status",key:""}]);
        if(active)setUsage(u as Usage);
      }catch{if(active)setUsage(undefined);}
    };
    return watchCopies(read,12000,()=>{active=false;});
  },[open,busy]);
  function invalidate(){setConfirm(false);revision.current++;setChecked(undefined);setNote("");}
  const validSpace=[quota,reserve].every(n=>/^\d+$/.test(n)&&Number.isSafeInteger(Number(n)*gib));
  async function perform(op:"configure"|"pin"|"unpin"|"contacts"){
    if(op==="configure"&&!validSpace)return;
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
      const fresh=await prepareCarUpload(await file.arrayBuffer(),cid.trim());
      if(run===revision.current){
        setChecked(new Uint8Array(fresh.car).buffer);
        setCid(fresh.root);
        setNote(fresh.root===cid.trim()?"Сайт очищен. CID подтверждён.":
          "После очистки CID изменился. Проверьте новый адрес перед раздачей.");
      }
    }catch{if(run===revision.current)setNote("Не удалось проверить CID и очистить сайт. Выберите CAR из конструктора AltNet со встроенными файлами.");}
    finally{setBusy(false);}
  }
  const controls=open&&<div className="grid gap-2 py-2">
      {usage&&<SpaceMeter usage={usage}/>}
        {!embedded&&usage&&<MovieLibrary profile="fast" available={usage.additional} refresh={()=>setRefresh(x=>x+1)}/>}
      <p>Быстрый профиль · Yggdrasil. Хранилище и выбранный диск используются отдельно от копий Tor.</p>
      {usage?.contacts && rights?<section className="tc-mode" data-fast-contacts>
        <strong className="tc-kicker">Проверенные контакты</strong>
        <fieldset disabled={busy}>
          <label className="tc-choice"><input type="checkbox" data-fast-publish checked={rights.distribute}
            onChange={e=>setDraft({...rights,distribute:e.target.checked,extend:e.target.checked&&rights.extend})}/>
            <span><b>Распределять мой сайт</b>Только активный сайт из моей подписанной карточки, опубликованный для Yggdrasil. Обычно нужны два хранителя. Если два разных контакта за пять минут получат сайт от вас, начнётся поиск третьего.</span>
          </label>
          <label className="tc-choice"><input type="checkbox" data-fast-auto checked={rights.automatic}
            disabled={!usage.quota&&!rights.automatic} onChange={e=>setDraft({...rights,automatic:e.target.checked,assist:e.target.checked&&rights.assist,accept:e.target.checked&&rights.accept})}/>
            <span><b>Принимать и раздавать копии</b>{usage.quota?
              "Все закреплённые публичные сайты станут доступны проверенным контактам. При заполнении лимита на 90% или нехватке места приём приостановится.":
              "Сначала укажите каталог и выделите место ниже. Публичные файлы хранятся без шифрования."}</span>
          </label>
          <details className="tc-neighbors" data-fast-neighbors>
            <summary>Через общих знакомых</summary>
            <p>Один посредник. Новые контакты не добавляются. Адреса и карточки участников остаются у знакомого.</p>
            <label className="tc-choice"><input type="checkbox" data-fast-extend disabled={!rights.distribute}
              checked={!!rights.extend} onChange={e=>setDraft({...rights,extend:e.target.checked})}/>
              <span><b>Найти хранителя для моего сайта</b>{rights.distribute?
                "Если прямых копий мало, знакомый может предложить мой сайт своему контакту.":"Сначала включите распределение своего сайта."}</span>
            </label>
            <label className="tc-choice"><input type="checkbox" data-fast-assist disabled={!rights.automatic}
              checked={!!rights.assist} onChange={e=>setDraft({...rights,assist:e.target.checked})}/>
              <span><b>Помогать с поиском</b>{rights.automatic?
                "Передавать по просьбе автора проверенную копию с этого диска одному добровольцу за раз.":"Для помощи включите приём и раздачу копий."}</span>
            </label>
            <label className="tc-choice"><input type="checkbox" data-fast-accept disabled={!rights.automatic}
              checked={!!rights.accept} onChange={e=>setDraft({...rights,accept:e.target.checked})}/>
              <span><b>Принимать по рекомендации</b>{rights.automatic?
                "Доверять выбору знакомого, даже если вы не знаете автора. Сайт проверяется по CID и занимает место из общей квоты быстрого профиля.":"Для получения включите приём и раздачу копий."}</span>
            </label>
          </details>
          <button type="button" className="tc-primary" data-fast-apply disabled={!(["automatic","distribute","extend","assist","accept"] as const)
            .some(k=>!!rights[k]!==!!usage.contacts?.[k])}
            onClick={()=>void perform("contacts")}>Применить разрешения</button>
        </fieldset>
        {usage.contacts.distribute && <div className="tc-report" data-fast-report={usage.stats?.copies??0}>
          {usage.stats?.published?<><CopyGoal target={usage.stats.target} stable={usage.stats.copies-usage.stats.relief} total={usage.stats.copies}/>
            <p>Допустимо отключений — {Math.max(0,usage.stats.copies-1)}. Просят разгрузки — {usage.stats.relief}.</p>
            <p>По объявлениям за 150 секунд. Несколько устройств владельца считаются вместе.</p>
            {usage.contacts.extend&&(usage.stats.indirect||usage.stats.copies-usage.stats.relief<2)&&<p data-fast-indirect={usage.stats.indirect?"yes":"no"}>{usage.stats.indirect?
              "Знакомый подтвердил копию у своего контакта. В число прямых копий она не входит.":
              "Ждём подтверждения от знакомого."}</p>}</>:
            <p>Ожидаем публикацию для Yggdrasil с CID из вашей карточки.</p>}
        </div>}
        {!!usage.stats?.speedChoices&&<p data-fast-speed>Выбор по скорости · {usage.stats.speedChoices}. Последнее сравнение · {usage.stats.chosenKiBps} и {usage.stats.alternativeKiBps} КиБ/с.</p>}
        {usage.contacts.automatic && <p data-fast-traffic>Принято за сеанс · {usage.stats?.stored??0} · {fmt(usage.stats?.received??0)}</p>}
        {usage.contacts.assist&&usage.stats?.assisting&&<p data-fast-help>Копия предложена добровольцу.</p>}
        {usage.contacts.accept&&<p data-fast-received>По рекомендации за сеанс · {usage.stats?.viaStored??0}</p>}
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
      <button data-fast-save disabled={busy || !directory.trim() || !validSpace} onClick={()=>void perform("configure")}>Применить квоту</button>
      {!validSpace&&<small role="alert">Укажите целое неотрицательное число ГиБ для квоты и резерва.</small>}
    <p>При нулевой квоте раздача копий выключена. Закрепляйте только публичные сайты. Их сможет запросить разрешённый пир через службу публикации Yggdrasil.</p>
      <label>Корневой CID <input value={cid} onChange={e=>{invalidate();setCid(e.target.value);}}/></label>
      <label>Файл сайта CAR <input type="file" accept=".car" onChange={e=>{invalidate();setFile(e.target.files?.[0]);}}/></label>
      <div><button disabled={busy || !file || !cid.trim() || !usage?.quota} onClick={()=>void checkFile()}>Проверить сайт</button>
      <button disabled={busy || !checked || !usage?.quota} onClick={()=>void perform("pin")}>Закрепить для сети</button>
      {!confirm?<button disabled={busy || !cid.trim()} onClick={()=>setConfirm(true)}>Удалить копию по CID</button>:
        <><code>{cid.trim()}</code><button onClick={()=>setConfirm(false)}>Отмена</button>
        <button data-copy-confirm disabled={busy} onClick={()=>void perform("unpin")}>Удалить с диска</button></>}</div>
      {note && <p role="status">{note}</p>}
    </div>;
  if(embedded)return <section className="tor-copies tc-fast" data-network-storage="fast">{controls}</section>;
  return <details data-fast-store className="tor-copies tc-fast px-4 py-2 text-sm" onToggle={e=>{if(e.target===e.currentTarget){setOpen(e.currentTarget.open);setDraft(undefined);}}}>
    <summary>Место для сети</summary>
    {controls}
  </details>;
}
