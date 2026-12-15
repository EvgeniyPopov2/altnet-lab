import {useState} from "react";
import {CheckCheck,ChevronDown,CircleAlert,Clock3,LockKeyhole,MonitorSmartphone,RefreshCw,Unplug} from "lucide-react";
import {accountService,type ProfileView} from "../../core/identity/accountService";
import {deviceState,deviceLabels} from "../../core/identity/deviceState";
import {useMailboxStatus,type MailboxMonitor} from "./useMailboxStatus";
import "./torDeviceSync.css";

export default function TorDeviceSync({persona,onProtected}:{persona:ProfileView;onProtected:()=>void}){
  const monitor=useMailboxStatus(true);
  return <DeviceExchange key={persona.id+persona.deviceId} persona={persona} monitor={monitor} onProtected={onProtected}/>;
}

export function DeviceExchange({persona,monitor,onProtected}:{
  persona:ProfileView;monitor:MailboxMonitor;onProtected?:()=>void;
}){
  const {status,refresh,supported}=monitor;
  const [busy,setBusy]=useState(""),[error,setError]=useState("");
  const devices=persona.devices.filter(d=>d.id!==persona.deviceId&&!d.revoked);
  if(!devices.length)return null;
  if(!supported)return onProtected?<p>Автообмен через Tor доступен в приложении AltNet с поддержкой защищённого ящика.</p>:null;
  const now=Math.floor(Date.now()/1000);
  const rows=devices.map(d=>{
    const peer=status?.peers.find(x=>x.own && x.device===d.id && x.issuer===persona.id);
    return {d,peer,state:deviceState(status,peer,now)};
  });
  const active=rows.filter(r=>r.peer);
  const done=active.filter(r=>r.state==="synced").length;
  const attention=active.some(r=>["review","invalid","error"].includes(r.state));
  const synced=active.length>0 && done===active.length;
  const title=status===undefined?"Проверяем связь…":!active.length?"Настроить обмен":attention?"Требуется проверка":
    synced?"Синхронизировано":active.length===1?deviceLabels[active[0].state]:"Ожидаем подтверждения";
  async function toggle(device:string,enabled:boolean){
    if(busy || status===undefined)return;
    setBusy(device);setError("");
    try{
      await accountService.mailbox({op:enabled?"deviceOff":"deviceOn",issuer:persona.id,device});
      onProtected?.();
    }catch(e){setError(e instanceof Error?e.message:"Не удалось сохранить разрешение.");}
    finally{refresh();setBusy("");}
  }
  return <details className="own-exchange" data-own-exchange data-confirmed={done} data-enabled={active.length}
      data-tone={attention?"warn":synced?"ready":active.length?"working":"off"} open={onProtected?true:undefined}>
    <summary>
      <span className="own-emblem"><MonitorSmartphone size={20}/></span>
      <span className="own-title">Мои устройства <small><LockKeyhole size={12}/> Tor</small></span>
      <span className="own-summary" role="status"><i aria-hidden="true"/>{title}
        {active.length>1 && <b>{done} / {active.length}</b>}</span>
      <ChevronDown className="own-expand" size={16}/>
    </summary>
    <div className="own-body">
      <p>Разрешите обмен на обоих устройствах. Пока профили открыты, контакты, личные отметки и полученные оценки обновляются автоматически.</p>
      {rows.map(({d,peer,state})=>{
        const Icon=state==="synced"?CheckCheck:state==="off"?Unplug:state==="waiting"?Clock3:
          state==="error"||state==="review"||state==="invalid"?CircleAlert:RefreshCw;
        return <div key={d.id} data-tor-own={d.id} data-tor-enabled={!!peer} data-sync-state={state}>
          <Icon size={18} aria-hidden="true"/>
          <span><b>{d.label}</b><small>{busy===d.id?"Сохраняем…":deviceLabels[state]}</small>
            {!!peer?.lastSeen && peer.lastSeen<=now && <small>Последний обмен · {new Date(peer.lastSeen*1000).toLocaleTimeString("ru-RU")}</small>}
          </span>
          <button type="button" disabled={!!busy || status===undefined} onClick={()=>void toggle(d.id,!!peer)}>
            {peer?"Отключить":"Включить"}
          </button>
        </div>;
      })}
      {active.some(r=>r.state==="review") && <p>В разделе «Профиль» откройте «Обмен изменениями устройств» и нажмите «Проверить конфликты».</p>}
      {status===undefined && !busy && <button type="button" onClick={refresh}>Проверить снова</button>}
      {error && <p role="alert">{error}</p>}
    </div>
  </details>;
}
