import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { accountService, type ProfileView } from "../../core/identity/accountService";
import type { DeviceSyncEntry } from "../../core/identity/deviceSync";
import type { PrivacyProfile } from "../../core/policy/types";
import { IdentityForm, ImportText, Material } from "./IdentityFields";
import {autoDeviceSyncEnabled,setAutoDeviceSyncEnabled} from "../../core/identity/deviceSyncPreferences";
import {airRequest} from "../../core/rtc/contactAir";
import {guardManualDeviceImport,ownFastSyncLastError} from "../../core/identity/deviceSyncAuto";
import {deviceSyncMode} from "../../core/security/panelPolicy";
import TorDeviceSync from "./TorDeviceSync";

/** Protected stores require a foreground transaction with explicit confirmation. */
export default function DeviceSyncPanel({persona,profile}:{persona:ProfileView;profile:PrivacyProfile}) {
  const devices=persona.devices.filter(d=>!d.revoked && d.id!==persona.deviceId);
  const [out,setOut]=useState("");
  const [rosterOut,setRosterOut]=useState("");
  const [input,setInput]=useState("");
  const [result,setResult]=useState<{conflicts:DeviceSyncEntry[];incomplete:DeviceSyncEntry[]}>();
  const [message,setMessage]=useState("");
  const [automatic,setAutomatic]=useState(autoDeviceSyncEnabled);
  const [mode,setMode]=useState<"ordinary"|"confirm"|"failed">();
  const confirm=mode==="confirm",ready=confirm || mode==="ordinary";
  const [delivery,setDelivery]=useState<Record<string,{route:string;state:string;version:string|null;kind?:"data"|"roster"|null}>>({});
  const [currentVersion,setCurrentVersion]=useState("");
  const [transportError,setTransportError]=useState("");
  const [syncError,setSyncError]=useState(ownFastSyncLastError);
  const ids=devices.map(d=>d.id).join(",");
  useEffect(()=>{
    let active=true;
    if(ids)void deviceSyncMode().then(value=>{if(active)setMode(value);},()=>{if(active)setMode("failed");});
    return ()=>{active=false;};
  },[ids,profile,persona]);
  useEffect(()=>{
    const handler=(event:Event)=>setSyncError(String((event as CustomEvent<string>).detail??""));
    window.addEventListener("altnet:device-sync-error",handler);return ()=>window.removeEventListener("altnet:device-sync-error",handler);
  },[]);
  useEffect(()=>{
    if(profile!=="fast" || !automatic || !ids || mode!=="ordinary")return;
    let active=true,timer:number|undefined;
    const poll=async()=>{
      try {
        const [values,version]=await Promise.all([
          Promise.all(ids.split(",").map(id=>airRequest<{device:string;route:string;state:string;version:string|null;kind?:"data"|"roster"|null}>("airOwnSyncStatus",{device:id}))),
          accountService.ownDeviceSyncVersion("fast")]);
        if(active){setDelivery(Object.fromEntries(values.map(v=>[v.device,v])));setCurrentVersion(version);setTransportError("");}
      } catch {if(active)setTransportError("Служба синхронизации недоступна или ещё подключается.");}
      if(active)timer=window.setTimeout(()=>void poll(),10000);
    };
    void poll();return ()=>{active=false;window.clearTimeout(timer);};
  },[automatic,ids,profile,mode]);
  if(!devices.length)return null;
  const label=(entry:DeviceSyncEntry)=>entry.kind==="contact"?"Контакт":entry.kind==="received"?"Полученная оценка":entry.kind==="person"?"Отметка пользователя":"Отметка материала";
  return <details className="id-device-sync" data-device-sync-profile={profile}>
    <summary><RefreshCw size={16}/>Обмен изменениями устройств</summary>
    <p>Здесь можно передать зашифрованный пакет вручную. Обмениваются только данные открытого профиля.</p>
    {mode==="failed" && <p role="alert">Не удалось проверить хранилище. Откройте профиль заново или обновите приложение.</p>}
    {profile==="anon" && <TorDeviceSync persona={persona} onProtected={()=>setMode('confirm')}/>}
    {confirm && <p role="status">{profile==="fast"?"Для быстрой карточки на устройстве с защищённым ящиком доступен ручной обмен. ":""}Ручные изменения подтверждаются паролем в системном окне.</p>}
    {mode==="ordinary" && profile==="fast" && <label className="id-field"><span><input type="checkbox" checked={automatic} onChange={event=>{
      try {setAutoDeviceSyncEnabled(event.target.checked);setAutomatic(event.target.checked);}
      catch(error) {setMessage(error instanceof Error?error.message:"Не удалось сохранить настройку.");}
    }}/> Автоматически обмениваться изменениями через Yggdrasil</span>
      <small>Нужно включить на обоих устройствах. Во время звонка изменение режима и применение входящих пакетов откладывается до его завершения. Пока маршрут не найден, изменения остаются в очереди до подтверждения.</small></label>}
    {profile==="fast" && mode==="ordinary" && automatic && <div aria-live="polite" data-device-sync-network>
      {transportError && <p role="status">{transportError}</p>}
      {syncError && <p role="alert">{syncError}</p>}
      {devices.map(d=><p key={d.id}>{d.label}: {delivery[d.id]?.route==="connected" ? "маршрут найден" : "ищем маршрут"}
        {delivery[d.id]?.kind==="roster" && delivery[d.id]?.state==="accepted" ? " · карточка доставлена, данные не синхронизированы" :
          delivery[d.id]?.kind==="roster" && delivery[d.id]?.state==="pending" ? " · карточка в очереди, данные не синхронизированы" :
          delivery[d.id]?.state==="pending" ? " · изменения в очереди" : delivery[d.id]?.state==="accepted" && delivery[d.id]?.version===currentVersion ? " · текущие изменения доставлены" :
          delivery[d.id]?.state==="accepted" ? " · предыдущий пакет доставлен, текущие изменения ещё не подтверждены" : ""}</p>)}
    </div>}
    <IdentityForm action="device-sync-create" disabled={!ready} label="Подготовить пакет" run={async values=>{
      setOut("");setMessage("");
      if(confirm)await accountService.confirmStoredDeviceEdit(profile,{op:"devicePrepare",id:values.recipient});
      setOut(await accountService.prepareOwnDevicePacket(profile,values.recipient,true));
    }}>
      {profile==="anon" && persona.devices.some(d=>d.revoked) && <label className="id-check"><input type="checkbox" required/>
        Подтвердить ранее сохранённую историю, включая изменения до отзыва устройства</label>}
      <label className="id-field"><span>Кому отправить</span><select name="recipient" data-device-sync-recipient required defaultValue="">
        <option value="" disabled>Выберите устройство</option>
        {devices.map(d=><option key={d.id} value={d.id}>{d.label} · {d.id.slice(0,12)}…</option>)}
      </select></label>
    </IdentityForm>
    {out && <Material name="device-sync-packet" label="Зашифрованный пакет" value={out} filename="altnet-device-sync.altnet"/>}
    <IdentityForm action="device-roster-create" label="Подготовить только карточку устройств" run={async values=>{
      setRosterOut("");setMessage("");setRosterOut(await accountService.prepareOwnRosterPacket(profile,values.recipient));
    }}>
      <label className="id-field"><span>Кому отправить карточку</span><select name="recipient" data-device-roster-recipient required defaultValue="">
        <option value="" disabled>Выберите устройство</option>
        {devices.map(d=><option key={d.id} value={d.id}>{d.label} · {d.id.slice(0,12)}…</option>)}
      </select></label>
    </IdentityForm>
    {rosterOut && <Material name="device-roster-packet" label="Зашифрованная карточка устройств" value={rosterOut} filename="altnet-device-roster.altnet"/>}
    <IdentityForm action="device-sync-receive" disabled={!ready} label="Принять пакет" run={async values=>{
      setResult(undefined);setMessage("");
      const roster=input.trim().startsWith("alt-device-roster-v1.");
      if(confirm)await accountService.confirmStoredDeviceEdit(profile,{op:"deviceReceive",id:values.sender,packet:input.trim()});
      if(roster) {
        if(!confirm)await guardManualDeviceImport(profile,()=>accountService.receiveOwnRosterPacket(profile,values.sender,input.trim()));
        setInput("");
        setMessage("Карточка устройств проверена и сохранена. Другие данные этим пакетом не синхронизируются.");return;
      }
      const received=confirm?await accountService.getOwnDeviceSyncStatus(profile):
        await guardManualDeviceImport(profile,()=>accountService.receiveOwnDevicePacket(profile,values.sender,input.trim()));
      setResult(received);setInput("");
      setMessage(received.conflicts.length || received.incomplete.length ?
        "Пакет сохранён. Некоторым записям нужна проверка ниже." : "Изменения сохранены на этом устройстве.");
    }}>
      <label className="id-field"><span>С какого устройства пакет</span><select name="sender" data-device-sync-sender required defaultValue="">
        <option value="" disabled>Выберите устройство</option>
        {devices.map(d=><option key={d.id} value={d.id}>{d.label} · {d.id.slice(0,12)}…</option>)}
      </select></label>
      <ImportText name="device-sync-input" label="Пакет с другого устройства" value={input} onChange={setInput}/>
    </IdentityForm>
    <IdentityForm action="device-sync-status" label="Проверить конфликты" run={async()=>{
      const current=await accountService.getOwnDeviceSyncStatus(profile);
      setResult(current);
      setMessage(current.conflicts.length || current.incomplete.length ? "Есть записи, требующие проверки ниже." : "Конфликтов и неполной истории нет.");
    }}/>
    {message && <p role="status">{message}</p>}
    {result && result.incomplete.length>0 && <p role="alert">Некоторые записи содержат неполную историю. Получите предыдущие изменения с другого устройства; эти записи не применены.</p>}
    {result && result.conflicts.length>0 && <div role="alert"><p>Эти записи менялись на разных устройствах. Текущие местные варианты сохранены. Чтобы оставить вариант этого устройства, подтвердите его ниже. Чтобы выбрать вариант другого устройства, подтвердите его там и пришлите новый пакет.</p>
      {result.conflicts.map(entry=><div key={entry.kind+entry.target}>
        <p>{label(entry)} · {entry.target.slice(0,16)}…</p>
        <IdentityForm action="device-sync-resolve" disabled={!ready} label="Оставить текущий вариант" run={async()=>{
          if(confirm)await accountService.confirmStoredDeviceEdit(profile,{op:"deviceResolve",kind:entry.kind,id:entry.target});
          else await accountService.resolveOwnDeviceConflict(profile,entry.kind,entry.target);
          setResult(previous=>previous?{...previous,conflicts:previous.conflicts.filter(e=>e.kind!==entry.kind || e.target!==entry.target)}:previous);
          setMessage(automatic && !confirm && profile==="fast"?"Выбор сохранён. Ожидается подтверждение доставки.":"Выбор сохранён. Подготовьте новый пакет для другого устройства.");
        }}/>
      </div>)}
    </div>}
    <p>Пакет может открыть только выбранное устройство. Сохраните его до подтверждения приёма. Если после отзыва не удаётся принять историю, сначала подготовьте свежий пакет на каждом действующем устройстве.</p>
  </details>;
}
