import {useEffect,useRef,useState} from "react";
import {MonitorSmartphone as DevicesIcon} from "lucide-react";
import {accountService as account,type Profile,type ProfileView} from "../../core/identity/accountService";
import {changeEvent,captureLook,type Looks} from "../../core/identity/deviceSpace";
import "./replica.css";

import {DeviceChannels} from "./DeviceCopies";
import {useReplica} from "./useReplica";
type Props={profile:Profile;persona:ProfileView};
const message=(e:unknown)=>e instanceof Error?e.message:"Не удалось проверить другие устройства.";
const when=(time:number)=>new Date(time).toLocaleString("ru-RU",{dateStyle:"short",timeStyle:"short"});
export function ReplicaSettings({profile,persona}:Props){
  const {data,error}=useReplica(profile);
  const [notice,set]=useState("");
  const devices=persona.devices.filter(d=>!d.revoked&&d.id!==persona.deviceId);
  return <section className="id-replica" data-private-replica="">
    <header><DevicesIcon size={18}/><b>История на моих устройствах</b></header>
    <p>{profile==="fast"?"Быстрый профиль · Yggdrasil":"Анонимный профиль · Tor"}</p>
    <div className="gs-pair">
      <b>{devices.length===0?"Подключите телефон или второй компьютер":!data?.enabled?"Выберите, чем делиться":devices.every(d=>data.peers[d.id]?.want)?"История разрешена с обеих сторон":"Осталось подтвердить обмен"}</b>
      <p>{!devices.length?"На новом устройстве выберите «Подключить это устройство». На основном откройте «Подтвердить новое устройство» ниже и сверьте коды.":
        !data?.enabled?"Начните с переписки, почты и оформления. Остальное можно добавить позже. Выбор действует только в этом профиле.":
        "Выберите тот же профиль на другом устройстве и включите нужные категории с обеих сторон. В разделе «Обмен изменениями устройств» проверьте маршрут."}</p>
      <small>Лимит локальных копий вложений, наборов и архива · {data?.enabled&&data.media?64+(data.library?32:0)+(data.albumSync?64:0):0} МиБ. Место заранее не резервируется.</small>
    </div>
    {devices.length>0&&<button type="button" className="an-text-action" onClick={event=>{
      const details=event.currentTarget.closest(".id-panel")?.querySelector<HTMLDetailsElement>("[data-device-sync-profile]");
      if(details){details.open=true;details.querySelector("summary")?.focus();details.scrollIntoView({block:"start"});}
    }}>Проверить способ обмена и подключение</button>}
    <label className="id-check"><input type="checkbox" data-space-switch="" disabled={!data} checked={data?.enabled??false} onChange={async e=>{
      const enabled=e.currentTarget.checked;
      try{
        await account.deviceSpace(profile,(s,device)=>{
          s.enabled=enabled;
          if(enabled&&!s.records.look){
            const appearance=localStorage.getItem("altnet.appearance.v1")==="folio"?"folio":"pulse";
            const accent=localStorage.getItem("altnet.accent.v1")??"default";
            if(appearance!=="pulse"||accent!=="default")captureLook(s,device,{appearance,accent:accent as Looks["accent"]});
          }
        });set("");
      }catch(e){set(message(e));}
    }}/>Синхронизировать переписку, почту и оформление</label>
    <small>{devices.length?"Включите на обоих устройствах. Уведомления о входах придут при обмене.":"Подключите своё устройство, чтобы видеть его входы."}</small>
    {profile==="fast"&&<>
      <label className="id-check"><input type="checkbox" data-journal-sync disabled={!data?.enabled} checked={!!data?.journalSync}
        onChange={async e=>{
          try{await account.setJournalSync(persona.id,e.currentTarget.checked);set("");}catch(e){set(message(e));}
        }}/>Синхронизировать коллекции фильмов и оценки</label>
      <small>Включите на обоих устройствах. Передаются и уже сохранённые списки, названия, ключи издателей, CID и звёзды. Тексты рецензий остаются здесь. Отключение скрывает записи других устройств.</small>
      <label className="id-check"><input type="checkbox" data-video-sync disabled={!data?.enabled} checked={!!data?.videoSync}
        onChange={async e=>{
          const enabled=e.currentTarget.checked;
          try{await account.deviceSpace(profile,s=>{s.videoSync=enabled;});set("");}catch(e){set(message(e));}
        }}/>Продолжать фильмы и сериалы на других устройствах</label>
      <small>Включите на обоих устройствах. Только новые позиции и удаления, до 40 записей с устройства. Передаются название, CID, длительность и позиция. Файлы остаются на месте. Отключение убирает здесь позиции других устройств.</small>
    </>}
    <label className="id-check"><input type="checkbox" data-media-switch="" disabled={!data?.enabled} checked={!!data?.enabled&&data.media}
      onChange={async e=>{
        const enabled=e.currentTarget.checked;
        try{await account.deviceSpace(profile,s=>{s.media=enabled;});set("");}catch(e){set(message(e));}
      }}/>Добавить каналы и вложения</label>
    <small>Включите на обоих устройствах. Копии небольших файлов занимают до 64 МиБ на профиль. Видео и большие вложения до 3 ГиБ доступны по запросу, пока есть источник или достаточно хранителей.</small>
    <label className="id-check"><input type="checkbox" data-library-switch="" disabled={!data?.enabled||!data.media}
      checked={!!(data?.enabled&&data.media&&data.library)} onChange={async e=>{
        const enabled=e.currentTarget.checked;
        try{await account.deviceSpace(profile,s=>{s.library=enabled;});set("");}catch(e){set(message(e));}
      }}/>Синхронизировать мои стикеры и GIF</label>
    <small>Разрешите на своих устройствах. Передаются личные наборы, названия и отметки избранного. До 32 МиБ для копий. Отключение убирает местные копии других устройств.</small>
    <label className="id-check"><input type="checkbox" data-album-switch="" disabled={!data?.enabled||!data.media}
      checked={!!(data?.enabled&&data.media&&data.albumSync)} onChange={async e=>{
        const enabled=e.currentTarget.checked;
        try{await account.deviceSpace(profile,s=>{s.albumSync=enabled;});set("");}catch(e){set(message(e));}
      }}/>Синхронизировать личный архив историй</label>
    <small>Передаются и старые серии, их музыка и закрепления. Разрешите на обоих устройствах. До 64 МиБ для копий. Отключение удаляет здесь копии с других устройств.</small>
    <DeviceChannels profile={profile} owner={persona}/>
    {devices.map(d=>{
      const p=data?.peers[d.id];
      const sharing=p?.want&&data?.enabled;
      return <div key={d.id} className="id-session"><b>{d.label}</b>
        <small>{p?.login?"Последний вход · "+when(p.login):"Вход ещё не подтверждён"}</small>
        <small className="id-sharing" data-active={!!sharing}>{sharing?"Обмен историей разрешён":!data?.enabled?"История отключена здесь":"Ожидаем подтверждения"}</small>
        {sharing&&data?.media&&<small>{p?.media?"Каналы и файлы подключены":"Ждём разрешения на каналы и вложения"}</small>}
        {sharing&&data?.albumSync&&data.media&&<small>{p?.album?"Архив подключён":"Ждём разрешения на архив"}</small>}
        {sharing&&data?.library&&data.media&&<small>{p?.shelf?"Обмен наборами включён":"Ждём разрешения на медиатеку"}</small>}
      </div>;
    })}
    <footer>
      {devices.length>0&&<button type="button" className="id-link" data-exchange-options="" onClick={e=>{
        const target=e.currentTarget.closest(".id-panel")?.querySelector<HTMLDetailsElement>(".id-device-sync");
        if(target){target.open=true;target.querySelector("summary")?.focus();target.scrollIntoView({block:"start"});}
      }}>Настроить обмен</button>}
      <details><summary>Что передаётся</summary>
        <p>Тексты открытых личных диалогов до истечения срока хранения, письма, черновики, ярлыки, подписи и оформление. По отдельному согласию — история доступных каналов, новые вложения писем, отправленные и проверенные полученные файлы. Срок получения сохраняется. Права и автоматические действия остаются здесь.</p>
        <p>Для трёх и более устройств настройте каждую пару. В ручном режиме сначала передайте пакеты в обе стороны.</p>
        <p>Можно использовать один пароль. Его смена действует только на этом устройстве. AltNet создаёт отдельные ключи автоматически.</p>
      </details>
    </footer>
    {(notice||error)&&<p role="alert">{notice||error}</p>}
  </section>;
}
export function SessionNotice({profile,persona,open}:{open:()=>void}&Props){
  const {data}=useReplica(profile);
  const [error,fail]=useState("");
  const issued=useRef(false);
  useEffect(()=>{
    if(!data?.enabled||!data.media)return;
    const paused=()=>fail("Не удалось сохранить копию. Проверьте свободное место и лимит вложений.");
    window.addEventListener("altnet:copy-paused",paused);
    void account.rooms(profile,persona.id).catch(()=>fail("Проверьте доступ к истории каналов."));
    return ()=>window.removeEventListener("altnet:copy-paused",paused);
  },[profile,persona.id,persona.revision,data?.enabled,data?.media]);
  useEffect(()=>{
    if(issued.current)return;
    issued.current=true;
    void account.deviceSpace(profile,s=>{s.login=account.lastUnlock();}).catch(e=>{issued.current=false;fail(message(e));});
  },[profile]);
  useEffect(()=>{
    const sync=()=>{if(!document.hidden)window.dispatchEvent(new Event(changeEvent));};
    const timer=window.setInterval(sync,12000);
    window.addEventListener("altnet:ratings-changed",sync);
    document.addEventListener("visibilitychange",sync);
    const changed=(e:Event)=>{const look=(e as CustomEvent<Looks>).detail;
      void account.deviceSpace(profile,(s,device)=>captureLook(s,device,look)).catch(e=>fail(message(e)));
    };
    window.addEventListener("altnet:look-edited",changed);
    return ()=>{clearInterval(timer);window.removeEventListener("altnet:look-edited",changed);
      document.removeEventListener("visibilitychange",sync);window.removeEventListener("altnet:ratings-changed",sync);};
  },[profile]);
  const appearance=data?.look?.appearance,accent=data?.look?.accent;
  useEffect(()=>{
    if(appearance&&accent)window.dispatchEvent(new CustomEvent("altnet:look-received",{detail:{appearance,accent}}));
    return ()=>{window.dispatchEvent(new CustomEvent("altnet:look-received"));};
  },[appearance,accent]);
  const device=persona.devices.find(d=>!d.revoked&&(data?.peers[d.id]?.login??0)>(data?.peers[d.id]?.read??0));
  const whenSeen=device&&data?.peers[device.id]?.login;
  if(!device||!whenSeen)return error?<div className="id-session-alert" role="alert">{error}<button onClick={()=>fail("")}>Закрыть</button></div>:null;
  const read=()=>void account.deviceSpace(profile,s=>{
    const p=s.peers[device.id];if(p)p.read=Math.max(p.read,whenSeen);
  }).catch(e=>fail(message(e)));
  return <aside className="id-session-alert" role="status" data-login-alert="">
    <b>Вход на другом устройстве</b><span>{profile==="fast"?"Быстрый":"Анонимный"} профиль · {device.label} · {when(whenSeen)}</span>
    <small>Если это не вы, отзовите доступ в разделе «Устройства».</small>
    <div><button onClick={()=>{read();open();}}>Проверить</button>
    <button onClick={read}>Понятно</button></div>
  </aside>;
}
