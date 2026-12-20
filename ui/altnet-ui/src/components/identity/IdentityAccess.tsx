import QuickAccess from "./QuickAccess";
import {CheckQr,CheckInput} from "./PairCamera";
import {HelpEntry,RecentCards} from "./RecoveryTeam";
import { DeviceQr, InvitationQrReader } from "./InvitationQr";
import { useState } from "react";
import { ArrowLeft, ChevronRight, KeyRound, Laptop, LockKeyhole, ScanLine, ShieldCheck, UserRoundPlus } from "lucide-react";
import { accountService } from "../../core/identity/accountService";
import { Field, IdentityForm, ImportText, Material, PasswordPair } from "./IdentityFields";

export type RecoveryKit = {backup:string; recoveryCode:string};
type Entry = "register"|"restore"|"enroll"|"help";

export function BackupNotice({ kit, dismiss }: {kit:RecoveryKit; dismiss:()=>void}) {
  const [ack,setAck] = useState(false);
  return <section className="id-panel id-backup" aria-labelledby="id-save-title">
    <header><ShieldCheck/><h2 id="id-save-title">Сохраните доступ к профилям</h2></header>
    <p>Сохраните зашифрованный файл и отдельно запишите код. Новые копии содержат контакты и личные отметки на момент создания. Переписка хранится отдельно.</p>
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
    <QuickAccess/>
    <IdentityForm action="unlock" label="Войти" run={v => accountService.unlock(v.password)}>
      <Field name="password" label="Пароль" password="current"/></IdentityForm>
    <details><summary>Забыли пароль?</summary><p>Откройте AltNet на новом устройстве или в отдельной чистой установке. В разделе «Профиль» выберите «Восстановить из копии». Понадобятся резервный файл и отдельный код. Если помощь настроена заранее, выберите «Восстановить с помощью». Сохраните текущую установку и локальную переписку.</p></details>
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
        <button type="button" onClick={()=>setEntry("help")} data-identity-open="help"><ShieldCheck/><span><b>Восстановить с помощью</b><small>Другое своё устройство или два доверенных контакта</small></span><ChevronRight/></button>
      </div></> : null}
    {entry==="help"&&<HelpEntry saved={saved}/>}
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
      <p>Вы восстановите владение обеими карточками с прежними идентификаторами. Это устройство получит новые ключи. В новой истории все прежние устройства будут отмечены как отозванные. Другие участники и устройства узнают об этом только после получения обновлённой карточки.</p>
      <p>Свежие копии восстанавливают контакты и личные отметки на момент сохранения. В старых копиях их может не быть. Переписка хранится отдельно. Старая пара «файл и код» сохраняет возможность восстановления, поэтому храните её в безопасности.</p>
      <p>Если у вас было имя @mail.alt, сохраните новую копию и код. В настройках почты откройте «Ящики», проверьте прежнее имя и подтвердите перенос новым кодом. Повторите отдельно для второго профиля, если в нём тоже было имя.</p>
      <IdentityForm action="restore" label="Восстановить учётную запись" run={async v => saved(await accountService.recover({
        backup:backup.trim(), recoveryCode:v.recoveryCode.trim(), deviceName:v.deviceName, password:v.password,
        latestCards:{fast:v.latestFast.trim(),anon:v.latestAnon.trim()},
      }))}>
        <ImportText label="Зашифрованная копия" name="backup" value={backup} onChange={setBackup}/>
        <Field name="recoveryCode" label="Отдельный код восстановления" secret/>
        <RecentCards/>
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
    <p>Передайте запрос, затем получите ответ с контактами и отметками. После подключения откройте «Устройства» на обеих копиях и включите обмен для нужной карточки. Анонимная карточка синхронизируется через Tor.</p>
    <div className="id-tabs" aria-label="Этап подключения"><button type="button" onClick={()=>setStep("create")} aria-pressed={step==="create"}>Запрос</button>
      <button type="button" onClick={()=>setStep("finish")} aria-pressed={step==="finish"}>Ответ основного устройства</button></div>
    {step === "create" && !issued && <IdentityForm action="enroll-create" label="Создать запрос" run={async v => {
      const values = await accountService.createEnrollment({deviceName:v.deviceName,password:v.password});
      setIssued(values); setPending(values.pending);
    }}>
      <p>Можно ввести тот же пароль, что и на основном устройстве. Он останется здесь. Ключи AltNet создаст автоматически. Изменение пароля действует только на этом устройстве.</p>
      <Field name="deviceName" hint="Это название увидят контакты быстрой карточки. В анонимной карточке у устройства будет отдельный псевдоним." label="Название нового устройства" maxLength={64}/><PasswordPair/>
    </IdentityForm>}
    {step === "create" && issued && <>
      <p>Передайте запрос на основное устройство. Секретный код отправьте отдельно по защищённому каналу и никому больше не показывайте. Кто получит и запрос, и код, сможет связать оба профиля. Закрытую часть сохраните здесь до получения ответа.</p>
      <DeviceQr step="request" value={issued.request}/>
      <Material name="request" label="Запрос на подключение" value={issued.request} filename="altnet-device-request.txt"/>
      <details name="pair-material"><summary>Показать секретный код</summary><Material name="pairingCode" label="Секретный код для передачи отдельно" value={issued.pairingCode} secret/><CheckQr step="request" bound={issued.request} code={issued.pairingCode}/></details>
      <Material name="pending" label="Закрытая часть для этого устройства" value={issued.pending} filename="altnet-pending.altnet"/>
      <button className="id-primary" type="button" onClick={()=>setStep("finish")}>У меня есть ответ</button></>}
    {step === "finish" && <><p>Если запрос создан старой версией AltNet, запрос и ответ раскрывают связь обоих профилей: передавайте их только по защищённому каналу. Для нового запроса обновите оба устройства.</p><IdentityForm action="enroll-finish" label="Завершить подключение" run={v =>
      accountService.finishEnrollment(pending.trim(),v.password,response.trim(),v.expectedFastFingerprint.trim())}>
      <ImportText name="pending" label="Закрытая часть запроса" value={pending} onChange={setPending}/>
      <ImportText name="response" label="Подписанный ответ" value={response} onChange={setResponse}/>
      <InvitationQrReader step="response" onRead={setResponse}/>
      <CheckInput key={response} name="expectedFastFingerprint" label="Отпечаток быстрой карточки с основного устройства" step="response" bound={response.trim()}/>
      <Field name="password" label="Пароль нового устройства" password="current"/>
    </IdentityForm></>}
  </>;
}
