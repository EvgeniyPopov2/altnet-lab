import { useState } from "react";
import { ArrowLeft, ChevronRight, KeyRound, Laptop, LockKeyhole, ScanLine, ShieldCheck, UserRoundPlus } from "lucide-react";
import { accountService } from "../../core/identity/accountService";
import { Field, IdentityForm, ImportText, Material, PasswordPair } from "./IdentityFields";

export type RecoveryKit = {backup:string; recoveryCode:string};
type Entry = "register"|"restore"|"enroll";

export function BackupNotice({ kit, dismiss }: {kit:RecoveryKit; dismiss:()=>void}) {
  const [ack,setAck] = useState(false);
  return <section className="id-panel id-backup" aria-labelledby="id-save-title">
    <header><ShieldCheck/><h2 id="id-save-title">Сохраните доступ к профилям</h2></header>
    <p>Для восстановления владения обеими карточками сохраните зашифрованный файл и отдельно запишите код. Контакты и переписка хранятся вне этой копии.</p>
    <Material label="Резервная копия" name="backup" value={kit.backup} filename="altnet-backup.altnet"/>
    <details><summary>Показать код восстановления</summary>
      <Material label="Код восстановления" name="recoveryCode" value={kit.recoveryCode} secret/></details>
    <label className="id-check"><input type="checkbox" checked={ack} onChange={event=>setAck(event.target.checked)}/>Я сохранил копию и код отдельно</label>
    <button type="button" data-identity-action="backup-done" className="id-primary" disabled={!ack} onClick={dismiss}>Готово</button>
  </section>;
}
export default function IdentityAccess({ locked, saved }: {locked:boolean; saved:(v:RecoveryKit)=>void}) {
  const [entry,setEntry] = useState<Entry|null>(null);
  const [backup,setBackup] = useState("");
  if (locked) return <section className="id-panel" aria-label="Вход в AltNet">
    <header><LockKeyhole/><h2>Открыть учётную запись</h2></header>
    <p>Один пароль открывает обе карточки на этом устройстве.</p>
    <IdentityForm action="unlock" label="Войти" run={v => accountService.unlock(v.password)}>
      <Field name="password" label="Пароль" password="current"/></IdentityForm>
    <details><summary>Забыли пароль?</summary><p>Откройте AltNet на новом устройстве или в отдельной чистой установке. В разделе «Профиль» выберите «Восстановить из копии». Понадобятся резервный файл и отдельный код. Сохраните текущую установку и локальную переписку.</p></details>
  </section>;
  return <section className="id-panel" aria-label="Учётная запись AltNet">
    {entry && <button type="button" className="id-back" onClick={()=>setEntry(null)}><ArrowLeft size={15}/>К вариантам входа</button>}
    {!entry ? <>
      <header><KeyRound/><h2>Учётная запись AltNet</h2></header>
      <p>Создайте две отдельные карточки для общения. Исходная переписка и публикации остаются доступны.</p>
      <div className="id-entry-options">
        <button type="button" onClick={()=>setEntry("register")} data-identity-open="register"><UserRoundPlus/><span><b>Создать учётную запись</b><small>Анонимный и быстрый профили под одним локальным паролем</small></span><ChevronRight/></button>
        <button type="button" onClick={()=>setEntry("enroll")} data-identity-open="enroll"><Laptop/><span><b>Подключить это устройство</b><small>Основное устройство с открытым профилем под рукой</small></span><ChevronRight/></button>
        <button type="button" onClick={()=>setEntry("restore")} data-identity-open="restore"><ScanLine/><span><b>Восстановить из копии</b><small>Есть резервная копия и отдельный код</small></span><ChevronRight/></button>
      </div></> : null}
    {entry === "register" && <>
      <header><UserRoundPlus/><h2>Новая учётная запись</h2></header>
      <p>Собеседники видят только карточку выбранного профиля. Разные имена и позывные помогут сохранить их независимость.</p>
      <IdentityForm action="register" label="Создать учётную запись" run={async v => saved(await accountService.register({
        name:v.name, callsign:v.callsign, fastName:v.fastName, fastCallsign:v.fastCallsign, deviceName:v.deviceName, password:v.password,
      }))}>
        <fieldset><legend>Анонимная карточка</legend><div className="id-columns">
          <Field name="name" label="Имя в анонимном профиле" maxLength={64}/><Field name="callsign" label="Анонимный позывной" maxLength={32}/></div></fieldset>
        <fieldset><legend>Быстрая карточка</legend><div className="id-columns">
          <Field name="fastName" label="Имя в быстром профиле" maxLength={64}/><Field name="fastCallsign" label="Быстрый позывной" maxLength={32}/></div></fieldset>
        <Field name="deviceName" hint="Это название увидят контакты быстрой карточки. В анонимной карточке у устройства будет отдельный псевдоним." label="Название устройства" maxLength={64} placeholder="Например, домашний ноутбук"/>
        <PasswordPair/>
      </IdentityForm></>}
    {entry === "restore" && <>
      <header><ShieldCheck/><h2>Восстановление из копии</h2></header>
      <p>Вы восстановите владение обеими карточками с прежними идентификаторами. Это устройство получит новые ключи. Все прежние устройства будут отозваны.</p>
      <p>Контактная книга и переписка хранятся отдельно. Старая пара «файл и код» по-прежнему позволяет восстановить владение, даже после выпуска нового кода. Храните её в безопасности.</p>
      <IdentityForm action="restore" label="Восстановить учётную запись" run={async v => saved(await accountService.recover({
        backup:backup.trim(), recoveryCode:v.recoveryCode.trim(), deviceName:v.deviceName, password:v.password,
      }))}>
        <ImportText label="Зашифрованная копия" name="backup" value={backup} onChange={setBackup}/>
        <Field name="recoveryCode" label="Отдельный код восстановления" secret/>
        <Field name="deviceName" hint="Это название увидят контакты быстрой карточки. В анонимной карточке у устройства будет отдельный псевдоним." label="Название этого устройства" maxLength={64}/><PasswordPair/>
        <label className="id-check"><input type="checkbox" required/>Отозвать прежние устройства при восстановлении</label>
      </IdentityForm></>}
    {entry === "enroll" && <Enrollment/>}
  </section>;
}
function Enrollment() {
  const [step,setStep] = useState<"create"|"finish">("create");
  const [issued,setIssued] = useState<{pending:string;request:string;pairingCode:string}>();
  const [pending,setPending] = useState("");
  const [response,setResponse] = useState("");
  return <>
    <header><Laptop/><h2>Подключение устройства</h2></header>
    <div className="id-tabs" aria-label="Этап подключения"><button type="button" onClick={()=>setStep("create")} aria-pressed={step==="create"}>Запрос</button>
      <button type="button" onClick={()=>setStep("finish")} aria-pressed={step==="finish"}>Ответ основного устройства</button></div>
    {step === "create" && !issued && <IdentityForm action="enroll-create" label="Создать запрос" run={async v => {
      const values = await accountService.createEnrollment({deviceName:v.deviceName,password:v.password});
      setIssued(values); setPending(values.pending);
    }}>
      <Field name="deviceName" hint="Это название увидят контакты быстрой карточки. В анонимной карточке у устройства будет отдельный псевдоним." label="Название нового устройства" maxLength={64}/><PasswordPair/>
    </IdentityForm>}
    {step === "create" && issued && <>
      <p>Передайте запрос на основное устройство. Сверьте код через другой канал связи. Закрытую часть сохраните здесь до получения ответа.</p>
      <Material name="request" label="Запрос на подключение" value={issued.request} filename="altnet-device-request.txt"/>
      <Material name="pairingCode" label="Код для независимой сверки" value={issued.pairingCode}/>
      <Material name="pending" label="Закрытая часть для этого устройства" value={issued.pending} filename="altnet-pending.altnet"/>
      <button className="id-primary" type="button" onClick={()=>setStep("finish")}>У меня есть ответ</button></>}
    {step === "finish" && <IdentityForm action="enroll-finish" label="Завершить подключение" run={v =>
      accountService.finishEnrollment(pending.trim(),v.password,response.trim(),v.expectedFastFingerprint.trim())}>
      <ImportText name="pending" label="Закрытая часть запроса" value={pending} onChange={setPending}/>
      <ImportText name="response" label="Подписанный ответ" value={response} onChange={setResponse}/>
      <Field name="expectedFastFingerprint" label="Отпечаток быстрой карточки основного устройства" hint="Получите полный отпечаток независимо от файла ответа."/>
      <Field name="password" label="Пароль нового устройства" password="current"/>
    </IdentityForm>}
  </>;
}
