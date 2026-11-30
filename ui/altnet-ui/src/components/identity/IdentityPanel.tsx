import { useState } from "react";
import { ArrowRight, Fingerprint, KeyRound, LockKeyhole, Pencil, Radio, VenetianMask } from "lucide-react";
import { accountService, type AccountSnapshot } from "../../core/identity/accountService";
import type { PrivacyProfile } from "../../core/policy/types";
import IdentityAccess, { BackupNotice, type RecoveryKit } from "./IdentityAccess";
import IdentityContacts from "./IdentityContacts";
import IdentityDevices from "./IdentityDevices";
import { Field, IdentityForm } from "./IdentityFields";
import { fingerprint } from "./fingerprint";
import "./identity.css";

export function IdentityWelcome({ status, open }: {status:AccountSnapshot["status"]; open:()=>void}) {
  if (status!=="absent" && status!=="locked") return null;
  return <aside className="id-welcome"><KeyRound size={22}/><span><b>{status==="absent" ? "Учётная запись AltNet" : "Учётная запись заблокирована"}</b>
    <small>{status==="absent" ? "Создайте профиль или подключите существующий." : "Откройте карточки и проверенные контакты."}</small></span>
    <button data-identity-open="profile" type="button" onClick={open}>{status==="absent" ? "Настроить" : "Войти"}<ArrowRight size={15}/></button></aside>;
}
export default function IdentityPanel({ account, profile, changeProfile, invitation, onInvitationHandled, backup, setBackup }: {
  account:AccountSnapshot; profile:PrivacyProfile; changeProfile:(v:PrivacyProfile)=>void; invitation:{value:string;sequence:number}; onInvitationHandled:()=>void; backup:RecoveryKit|null; setBackup:(v:RecoveryKit|null)=>void;
}) {
  const [edit,setEdit] = useState(false);
  const persona=account.profiles?.[profile];
  const Icon = profile==="anon" ? VenetianMask : Radio;
  return <div className="id-workspace" data-identity-state={account.status} data-identity-profile={profile}>
    {account.status==="loading" && <p role="status">Открываем локальное хранилище…</p>}
    {account.status==="error" && <section className="id-panel"><p role="alert">{account.error}</p>
      <button type="button" className="id-primary" onClick={()=>void accountService.initialize()}>Проверить снова</button></section>}
    {(account.status==="absent"||account.status==="locked") && <>
      {invitation.value && <p className="id-invite-note">Откройте учётную запись, чтобы проверить полученное приглашение.</p>}
      <IdentityAccess locked={account.status==="locked"} saved={setBackup}/></>}
    {account.status==="unlocked" && persona && <>
      {backup && <BackupNotice kit={backup} dismiss={()=>setBackup(null)}/>}
      <section className="id-panel id-self" aria-label="Моя карточка">
        <div className="id-tabs" aria-label="Мои карточки">{(["anon","fast"] as const).map(p=><button type="button" key={p}
          data-identity-mode={p} aria-pressed={p===profile} onClick={()=>{setEdit(false);changeProfile(p);}}>{p==="anon" ? "Анонимная" : "Быстрая"}</button>)}</div>
        <div className="id-card-heading"><div className="id-seal"><Icon/></div><div><small>{profile==="anon" ? "Анонимная карточка" : "Быстрая карточка"}</small>
          <h2>{persona.displayName}</h2><p>{persona.callsign}</p></div></div>
        <div className="id-print"><Fingerprint size={17}/><code data-identity-value="fingerprint" title={persona.fingerprint}>{fingerprint(persona.fingerprint)}</code></div>
        <div className="id-actions">{persona.primary && <button type="button" aria-expanded={edit} onClick={()=>setEdit(!edit)}><Pencil size={15}/>Изменить карточку</button>}
          <button type="button" data-identity-action="lock" onClick={()=>{accountService.lock();setBackup(null);}}><LockKeyhole size={15}/>Заблокировать</button></div>
        {persona.primary && edit && <IdentityForm key={profile} action="rename" label="Сохранить карточку" run={async v=>{
          await accountService.rename(profile,{name:v.name,callsign:v.callsign}); setEdit(false);
        }}><div className="id-columns"><Field name="name" label="Отображаемое имя" value={persona.displayName} maxLength={64}/>
          <Field name="callsign" label="Позывной" value={persona.callsign} maxLength={32}/></div></IdentityForm>}
      </section>
      <IdentityContacts key={"contacts-"+profile+invitation.sequence} profile={profile} persona={persona} initialCard={invitation.value} onInvitationHandled={onInvitationHandled}/>
      <IdentityDevices key={"devices-"+profile} profile={profile} persona={persona}/>
    </>}
  </div>;
}
