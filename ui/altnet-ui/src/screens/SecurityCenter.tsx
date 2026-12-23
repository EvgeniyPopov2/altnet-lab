import { LockKeyhole, ShieldCheck } from "lucide-react";
import IdentityDevices from "../components/identity/IdentityDevices";
import { accountService, type AccountSnapshot } from "../core/identity/accountService";
import type { PrivacyProfile } from "../core/policy/types";
import { usePanicMode } from "../core/security/usePanicMode";

export default function SecurityCenter({profile,account,openProfile}:{
  profile:PrivacyProfile; account:AccountSnapshot; openProfile:()=>void;
}) {
  const [panic,setPanic]=usePanicMode();
  const persona=account.status==="unlocked" ? account.profiles?.[profile] : undefined;
  return <section className="an-preferences id-workspace" data-security-center={profile} aria-label="Центр безопасности">
    <div className="id-panel">
      <header><ShieldCheck size={20}/><h2>Защита профиля</h2></header>
      <p>{profile==="anon"?"Анонимный профиль":"Быстрый профиль"} · {persona?"Профиль открыт":"Для проверки устройств откройте профиль"}</p>
      <div className="id-actions">
        <button type="button" onClick={openProfile}>{persona?"Профиль и пароль":"Открыть профиль"}</button>
        {persona&&<button type="button" data-security-lock onClick={()=>accountService.lock()}>
          <LockKeyhole size={16}/>Заблокировать AltNet</button>}
      </div>
      <p role="status">{panic?"Включён режим паники. Сетевые действия клиента приостановлены.":"Режим паники выключен."}</p>
      <details open={panic}><summary>Что делать при подозрении на взлом</summary>
        <p>Отключите сеть в системе. На доверенном основном устройстве проверьте список и отзовите неизвестные устройства в каждом профиле.</p>
      </details>
      <div className="id-actions"><button type="button" data-security-panic aria-pressed={panic}
        onClick={()=>setPanic(!panic)}>{panic?"Выключить панику":"Включить панику"}</button></div>
    </div>
    {persona&&!panic&&<IdentityDevices key={persona.id} profile={profile} persona={persona}/>}
  </section>;
}
