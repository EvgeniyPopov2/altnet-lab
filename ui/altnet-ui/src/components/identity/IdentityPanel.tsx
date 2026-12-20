import { useEffect, useState, useSyncExternalStore } from "react";
import { ArrowRight, KeyRound, LockKeyhole, Pencil, Radio, VenetianMask } from "lucide-react";
import { accountService, type AccountSnapshot } from "../../core/identity/accountService";
import type { PrivacyProfile } from "../../core/policy/types";
import QuickAccess from "./QuickAccess";
import IdentityAccess, { BackupNotice, type RecoveryKit } from "./IdentityAccess";
import IdentityContacts from "./IdentityContacts";
import IdentityDevices from "./IdentityDevices";
import { Field, IdentityForm, PasswordPair } from "./IdentityFields";
import {ProfileCard,ProfileEditor,type OpenSite} from "./ProfileCard";
import { nativePanel, torSessionOpen, watchPolicy } from "../../core/security/panelPolicy";
import "./identity.css";

export function IdentityWelcome({ status, open }: {status:AccountSnapshot["status"]; open:()=>void}) {
  if (status!=="absent" && status!=="locked") return null;
  return <aside className="id-welcome"><KeyRound size={22}/><span><b>{status==="absent" ? "Учётная запись AltNet" : "Учётная запись заблокирована"}</b>
    <small>{status==="absent" ? "Создайте профиль или подключите существующий." : "Откройте карточки и проверенные контакты."}</small></span>
    <button data-identity-open="profile" type="button" onClick={open}>{status==="absent" ? "Настроить" : "Войти"}<ArrowRight size={15}/></button></aside>;
}
export default function IdentityPanel({ account, profile, changeProfile, invitation, onInvitationHandled, backup, setBackup, onOpenSite }: {
  onOpenSite?:OpenSite;
  account:AccountSnapshot; profile:PrivacyProfile; changeProfile:(v:PrivacyProfile)=>void; invitation:{value:string;sequence:number}; onInvitationHandled:()=>void; backup:RecoveryKit|null; setBackup:(v:RecoveryKit|null)=>void;
}) {
  const [editing,setEditing] = useState("");
  const torOpen=useSyncExternalStore(watchPolicy,torSessionOpen);
  const [changePassword,setChangePassword] = useState(false);
  const [passwordChanged,setPasswordChanged] = useState(false);
  const [passwordError,setPasswordError] = useState("");
  useEffect(()=>{
    if (account.status==="unlocked" && nativePanel()) {
      setPasswordChanged(false);
      setPasswordError("");
    }
  },[account.status]);
  const persona=account.profiles?.[profile];
  const key=persona?profile+persona.id+":"+persona.revision:"";
  const edit=!!key && editing===key;
  useEffect(()=>{setEditing("");},[key]);
  return <div className="id-workspace" data-identity-state={account.status} data-identity-profile={profile}>
    {account.status==="loading" && <p role="status">Открываем локальное хранилище…</p>}
    {account.status==="error" && <section className="id-panel"><p role="alert">{account.error}</p>
      <button type="button" className="id-primary" onClick={()=>void accountService.initialize()}>Проверить снова</button></section>}
    {(account.status==="absent"||account.status==="locked") && <>
      {account.status==="locked" && passwordChanged && nativePanel() && <p role="status">Пароль изменён. Войдите с новым паролем.</p>}
      {invitation.value && <p className="id-invite-note">Откройте учётную запись, чтобы проверить полученное приглашение.</p>}
      <IdentityAccess locked={account.status==="locked"} saved={setBackup}/></>}
    {account.status==="unlocked" && persona && <>
      {backup && <BackupNotice kit={backup} dismiss={()=>setBackup(null)}/>}
      <section className="id-panel id-self" aria-label="Моя карточка">
        <div className="pc-toolbar"><div className="id-tabs" aria-label="Мои карточки">{(["anon","fast"] as const).map(p=><button type="button" key={p}
          data-identity-mode={p} aria-pressed={p===profile} onClick={()=>{if(p!==profile)changeProfile(p);}}>
          {p==="anon" ? <VenetianMask size={16}/> : <Radio size={16}/>}{p==="anon" ? "Анонимная" : "Быстрая"}</button>)}</div>
          <button type="button" data-identity-action="lock" title="Заблокировать" aria-label="Заблокировать" onClick={()=>{accountService.lock();setBackup(null);}}><LockKeyhole size={15}/><span>Заблокировать</span></button>
        </div>
        {edit && persona.primary?<ProfileEditor key={key} person={persona} profile={profile} done={()=>setEditing("")}/>:
          <ProfileCard key={key} person={persona} mode="self" profile={profile} onOpenSite={onOpenSite}>
            {persona.primary && <button className="pc-edit" type="button" onClick={()=>setEditing(key)}><Pencil size={15}/>Изменить карточку</button>}
          </ProfileCard>}
        {profile==="anon" && torOpen && <p className="id-note" role="status" data-tor-vault="open">Хранилище ключей Tor открыто на этом устройстве.</p>}
      </section>
      <IdentityContacts key={"contacts-"+profile+persona.id+invitation.sequence} profile={profile} persona={persona} initialCard={invitation.value} onInvitationHandled={onInvitationHandled} onOpenSite={onOpenSite}/>
      {(!nativePanel()||profile==="fast")?<QuickAccess setup closed={()=>setBackup(null)}/>:<p className="id-note">Для хранилища Tor нужен полный пароль. Быстрый вход доступен в быстрой карточке.</p>}
      <section className="id-panel" aria-label="Пароль учётной записи">
        <h3>Пароль учётной записи</h3>
        <p>Пароль открывает обе карточки на этом устройстве.</p>
        {nativePanel() ? <>
          <p>AltNet попросит текущий и новый пароли в отдельном окне. Сеанс Tor закроется. После смены пароля войдите заново.</p>
          <div className="id-actions"><button type="button" data-identity-action="password-toggle" onClick={async()=>{
            setPasswordChanged(false);setPasswordError("");
            try {
              if(await accountService.changeNativePassword()){setBackup(null);setPasswordChanged(true);}
            } catch(error) {setPasswordError(error instanceof Error ? error.message : "Не удалось изменить пароль.");}
          }}>Изменить пароль</button></div>
          {passwordError && <p role="alert" className="id-error">{passwordError}</p>}
        </> : <>
        {passwordChanged && <p role="status">Пароль изменён.</p>}
        <div className="id-actions"><button type="button" aria-expanded={changePassword} data-identity-action="password-toggle" onClick={()=>{setChangePassword(!changePassword);setPasswordChanged(false);}}>
          {changePassword ? "Отмена" : "Изменить пароль"}
        </button></div>
        {changePassword && <IdentityForm action="password-change" label="Сохранить пароль" run={async v=>{
          await accountService.changePassword(v.currentPassword,v.password);
          setChangePassword(false); setPasswordChanged(true);
        }}><Field name="currentPassword" label="Текущий пароль" password="current"/><PasswordPair/></IdentityForm>}
        </>}
      </section>
      <IdentityDevices key={"devices-"+profile} profile={profile} persona={persona}/>
    </>}
  </div>;
}
