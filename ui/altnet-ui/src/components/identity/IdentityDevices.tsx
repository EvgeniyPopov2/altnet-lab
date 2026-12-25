import {CheckQr,CheckInput} from "./PairCamera";
import { DeviceQr, InvitationQrReader } from "./InvitationQr";
import { useState } from "react";
import { Archive, BadgeCheck, Check, Laptop, ShieldMinus } from "lucide-react";
import { accountService, type ProfileView } from "../../core/identity/accountService";
import type { PrivacyProfile } from "../../core/policy/types";
import { Field, IdentityForm, ImportText, Material } from "./IdentityFields";
import {RecoveryTeam} from "./RecoveryTeam";
import {ReplicaSettings} from "./ReplicaSettings";
import DeviceSyncPanel from "./DeviceSyncPanel";

export default function IdentityDevices({ persona, profile }:{ persona:ProfileView; profile:PrivacyProfile }) {
  const [review,setReview] = useState<string>();
  const [request,setRequest] = useState("");
  const [observed,setObserved] = useState<{deviceName:string;pairingCode:string}>();
  const [response,setResponse] = useState("");
  const [backup,setBackup] = useState("");
  const [notice,setNotice] = useState("");
  function replaceRequest(value:string) { setRequest(value);setObserved(undefined);setResponse(""); }
  return <section className="id-panel" aria-label="Устройства и резервирование">
    <header><Laptop/><h2>Устройства</h2></header>
    {notice && <p role="status">{notice}</p>}
    <div className="id-devices">{persona.devices.map(device=><div key={device.id} data-identity-device={device.id}>
      <span><b>{device.label}</b><small>{device.id===persona.deviceId ? "Это устройство" : device.revoked ? "Отозвано" : "Доверенное устройство"}</small></span>
      {persona.primary && !device.revoked && device.id!==persona.deviceId && <button type="button" onClick={()=>setReview(device.id)} aria-label={"Отозвать " + device.label}><ShieldMinus size={16}/>Отозвать</button>}
      {device.id===persona.deviceId && !device.revoked && <Check size={17}/>}
      {review===device.id && <IdentityForm action="revoke" label="Подтвердить отзыв" run={async()=>{
        await accountService.revokeDevice(profile,device.id); setReview(undefined); setNotice("Устройство отозвано. Отправьте контактам обновлённую карточку.");
      }}><p>Отозвать устройство «{device.label}» в {profile==="fast"?"быстром":"анонимном"} профиле? Второй профиль сохранит доступ. Уже сохранённые на устройстве данные останутся у него.</p><button className="id-back" type="button" onClick={()=>setReview(undefined)}>Отмена</button></IdentityForm>}
      {review===device.id&&persona.paired?.includes(device.id)&&<IdentityForm action="revoke-pair" label="Отозвать в обоих профилях" run={async()=>{
        await accountService.revokePair(profile,device.id);setReview(undefined);setNotice("Обе карточки обновлены. Остальные устройства получат отзыв при обмене.");
      }}><label className="id-check"><input type="checkbox" required/>Отключить это устройство и в другой карточке. Локальные копии на нём останутся.</label></IdentityForm>}
    </div>)}</div>
    {persona.primary && profile==="fast" && window.location.protocol==="resource:" && !persona.devices.some(d=>d.id===persona.deviceId && !!d.peerCert) &&
      <IdentityForm action="bind-voice" label="Привязать сертификат звонков" run={async()=>{await accountService.bindFastCertificate(); setNotice("Сертификат добавлен. Передайте собеседнику обновлённую карточку.");}}>
        <p>Для звонков в «Эфире» привяжите сертификат этого устройства к быстрой карточке. После привязки передайте обновлённую карточку собеседнику. Для чтения сообщений этот шаг не требуется.</p>
      </IdentityForm>}
    <ReplicaSettings key={profile+persona.deviceId} persona={persona} profile={profile}/>
    <DeviceSyncPanel key={profile} persona={persona} profile={profile}/>
    <RecoveryTeam key={persona.deviceId} persona={persona} profile={profile}/>
    {!persona.primary && <p>Чтобы восстановить доступ на новом устройстве, откройте сохранённую часть. Настроить такую возможность заранее можно с основного устройства.</p>}
    {persona.primary && <><details><summary><BadgeCheck size={16}/>Подтвердить новое устройство</summary>
      <IdentityForm action="enroll-preview" label="Посмотреть запрос" run={async v=>setObserved(await accountService.inspectEnrollment(request.trim(),v.secretCode?.trim()))}>
        <ImportText name="request" label="Запрос с нового устройства" value={request} onChange={replaceRequest}/>
        <InvitationQrReader step="request" onRead={replaceRequest}/>
        {request.trim().startsWith("alt-enroll-v1.") && <p role="alert">Это старый формат: запрос и ответ раскрывают связь анонимного и быстрого профилей. Используйте защищённый канал или создайте новый запрос на обновлённом устройстве.</p>}
        {request.trim().startsWith("alt-enroll-v2.") && <><p>Получите секретный код с нового устройства по отдельному защищённому каналу. Кто получил запрос и код, может связать оба профиля.</p><CheckInput key={request} step="request" bound={request.trim()} name="secretCode" label="Секретный код с нового устройства"/></>}
      </IdentityForm>
      {observed && !response && <IdentityForm action="enroll-approve" label="Разрешить подключение" run={async v=>{
        setResponse(await accountService.approveEnrollment(request.trim(),v.pairingCode.replace(/[\s:-]/g,"").toLowerCase()));
      }}><p>Устройство «{observed.deviceName}» запрашивает доступ. {request.trim().startsWith("alt-enroll-v2.") ? "Сверьте секретный код с его экраном по защищённому независимому каналу." : "Сверьте открытый отпечаток запроса с экраном устройства по независимому каналу."}</p>
        <p>В ответ войдут обе адресные книги, личные отметки и полученные оценки анонимного и быстрого профилей. Книга зашифрована. {request.trim().startsWith("alt-enroll-v2.") ? "Карточки также защищены секретным кодом." : "В старом формате карточки открыты и раскрывают связь профилей."} Передавайте ответ только своему устройству. Автообмен анонимного профиля через Tor включается отдельно на обоих устройствах. Быстрая карточка использует собственные настройки. Если ответ потерялся, подтвердите тот же запрос повторно. Второй копии устройства не появится.</p>
        {request.trim().startsWith("alt-enroll-v2.")?<><input type="hidden" name="pairingCode" value={observed.pairingCode}/>
          <label className="id-check"><input type="checkbox" required/>Подключаю своё устройство. Сверил код · {observed.pairingCode.slice(0,8)} … {observed.pairingCode.slice(-8)}</label></>:
          <Field name="pairingCode" label="Открытый отпечаток запроса" hint="Введите все 64 знака."/>}
      </IdentityForm>}
      {response && <><p>Передайте ответ новому устройству и отдельно сообщите отпечаток вашей быстрой карточки.</p>
        {response.startsWith("alt-approved-v2.") && <DeviceQr step="response" value={response}/>}
        {response.startsWith("alt-approved-v2.")&&<CheckQr step="response" bound={response} code={accountService.getSnapshot().profiles!.fast.fingerprint}/>}
        <Material name="response" label="Подписанный ответ" value={response} filename="altnet-device-response.txt"/></>}
    </details>
    <details><summary><Archive size={16}/>Сохранить свежую резервную копию</summary>
      <p>В новую копию войдут обе карточки, контакты и отметки этого основного устройства на момент сохранения. Перед сохранением убедитесь, что изменения с других устройств доставлены. В анонимном профиле дождитесь подтверждения обмена через Tor или передайте пакет вручную. Переписка хранится отдельно. Старые копии не содержат последующие изменения и могут содержать устаревшие карточки.</p>
      <p>Переезжаете на другой компьютер? Восстановите эту копию на новом устройстве с отдельным кодом. Сохраните новый комплект, затем подтвердите перенос каждого имени в настройках почты. Старые устройства будут отозваны. Чтобы пользоваться обоими устройствами, подключите дополнительное.</p>
      <IdentityForm action="backup" label="Подготовить копию" run={async v=>setBackup(await accountService.exportBackup(v.recoveryCode.trim()))}>
        <Field name="recoveryCode" label="Действующий код восстановления" secret/>
      </IdentityForm>{backup && <Material name="backup" label="Зашифрованная резервная копия" value={backup} filename="altnet-backup.altnet"/>}
    </details></>}
  </section>;
}
