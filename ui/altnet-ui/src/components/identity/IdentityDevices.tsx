import { useState } from "react";
import { Archive, BadgeCheck, Check, Laptop, ShieldMinus } from "lucide-react";
import { accountService, type ProfileView } from "../../core/identity/accountService";
import type { PrivacyProfile } from "../../core/policy/types";
import { Field, IdentityForm, ImportText, Material } from "./IdentityFields";

export default function IdentityDevices({ persona, profile }:{ persona:ProfileView; profile:PrivacyProfile }) {
  const [review,setReview] = useState<string>();
  const [request,setRequest] = useState("");
  const [observed,setObserved] = useState<{deviceName:string;pairingCode:string}>();
  const [response,setResponse] = useState("");
  const [backup,setBackup] = useState("");
  const [notice,setNotice] = useState("");
  return <section className="id-panel" aria-label="Устройства и резервирование">
    <header><Laptop/><h2>Устройства</h2></header>
    {notice && <p role="status">{notice}</p>}
    <div className="id-devices">{persona.devices.map(device=><div key={device.id} data-identity-device={device.id}>
      <span><b>{device.label}</b><small>{device.id===persona.deviceId ? "Это устройство" : device.revoked ? "Отозвано" : "Доверенное устройство"}</small></span>
      {persona.primary && !device.revoked && device.id!==persona.deviceId && <button type="button" onClick={()=>setReview(device.id)} aria-label={"Отозвать " + device.label}><ShieldMinus size={16}/>Отозвать</button>}
      {device.id===persona.deviceId && !device.revoked && <Check size={17}/>}
      {review===device.id && <IdentityForm action="revoke" label="Подтвердить отзыв" run={async()=>{
        await accountService.revokeDevice(profile,device.id); setReview(undefined); setNotice("Устройство отозвано. Отправьте контактам обновлённую карточку.");
      }}><p>Отозвать устройство «{device.label}» в текущем профиле?</p><button className="id-back" type="button" onClick={()=>setReview(undefined)}>Отмена</button></IdentityForm>}
    </div>)}</div>
    {!persona.primary && <p>Устройствами и резервными копиями можно управлять с основного устройства.</p>}
    {persona.primary && profile==="fast" && window.location.protocol==="resource:" && !persona.devices.some(d=>d.id===persona.deviceId && !!d.peerCert) &&
      <IdentityForm action="bind-voice" label="Привязать сертификат звонков" run={async()=>{await accountService.bindFastCertificate(); setNotice("Сертификат добавлен. Передайте собеседнику обновлённую карточку.");}}>
        <p>Для звонков карточке нужен сертификат этого клиента.</p>
      </IdentityForm>}
    {persona.primary && <><details><summary><BadgeCheck size={16}/>Подтвердить новое устройство</summary>
      <IdentityForm action="enroll-preview" label="Посмотреть запрос" run={async()=>setObserved(await accountService.inspectEnrollment(request.trim()))}>
        <ImportText name="request" label="Запрос с нового устройства" value={request} onChange={v=>{setRequest(v);setObserved(undefined);setResponse("");}}/>
      </IdentityForm>
      {observed && !response && <IdentityForm action="enroll-approve" label="Разрешить подключение" run={async v=>{
        setResponse(await accountService.approveEnrollment(request.trim(),v.pairingCode.replace(/[\s:-]/g,"").toLowerCase()));
      }}><p>Устройство «{observed.deviceName}» запрашивает доступ. Получите код с его экрана по независимому каналу.</p>
        <Field name="pairingCode" label="Код с нового устройства" hint="Введите все 64 знака."/>
      </IdentityForm>}
      {response && <><p>Передайте ответ новому устройству и отдельно сообщите отпечаток вашей быстрой карточки.</p>
        <Material name="response" label="Подписанный ответ" value={response} filename="altnet-device-response.txt"/></>}
    </details>
    <details><summary><Archive size={16}/>Сохранить свежую резервную копию</summary>
      <p>В копию входит владение двумя карточками. Контакты и переписка хранятся отдельно. Сохранённые ранее пары файла и кода остаются действительными.</p>
      <IdentityForm action="backup" label="Подготовить копию" run={async v=>setBackup(await accountService.exportBackup(v.recoveryCode.trim()))}>
        <Field name="recoveryCode" label="Действующий код восстановления" secret/>
      </IdentityForm>{backup && <Material name="backup" label="Зашифрованная резервная копия" value={backup} filename="altnet-backup.altnet"/>}
    </details></>}
  </section>;
}
