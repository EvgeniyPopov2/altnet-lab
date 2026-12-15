import { useEffect, useRef, useState } from "react";
import { ShieldCheck } from "lucide-react";
import type { ContactPreview } from "../../core/identity/accountService";
import { IdentityForm } from "./IdentityFields";

const INTRO_LIMIT = 256 * 1024;

/** Ручной приём уже полученного конверта; сетевую доставку не запускает. */
type Result={generation:number;revoked:boolean;expires:number};
type Accept=(contactId:string,peerDevice:string,token:string)=>Promise<Result>;

export default function AnonymousMailboxIntroPanel({contact,accept}:{contact:ContactPreview;accept:Accept}) {
  const devices=contact.devices.filter(device=>!device.revoked);
  const [input,setInput]=useState("");
  const [notice,setNotice]=useState("");
  const generation=useRef(0);
  useEffect(()=>()=>{ generation.current++; },[]);

  return <details data-anonymous-mailbox-intro>
    <summary><ShieldCheck size={16}/>Личный адрес Tor контакта</summary>
    <p>Если контакт передал вам зашифрованный конверт для этого устройства, вставьте его здесь и выберите устройство отправителя из проверенной карточки.</p>
    <p>Пока можно только проверить и сохранить чужой адрес. Создание собственного конверта и автоматическая доставка оценок через Tor ещё не подключены.</p>
    {!devices.length && <p>В карточке контакта нет действующих устройств. Попросите обновлённую карточку и проверьте её.</p>}
    <IdentityForm action="anonymous-mailbox-intro" label="Проверить и сохранить" disabled={!devices.length} run={async values=>{
      const token=input.trim(), sender=values.sender, current=generation.current;
      setNotice("");
      if(!token || token.length>INTRO_LIMIT || !devices.some(device=>device.id===sender))
        throw Error("Выберите действующее устройство и вставьте конверт размером до 256 КиБ.");
      let result:Result;
      try { result=await accept(contact.id,sender,token); }
      catch { throw Error("Не удалось проверить конверт. Проверьте устройство отправителя и актуальность карточки контакта."); }
      if(generation.current!==current)return;
      setInput(previous=>previous.trim()===token ? "" : previous);
      setNotice(result.revoked ? "Контакт отозвал свой адрес. Отзыв проверен и сохранён." :
        "Адрес контакта проверен и сохранён. Автоматическая доставка пока не подключена.");
    }}>
      <label className="id-field"><span>Устройство контакта</span><select name="sender" data-anonymous-mailbox-sender required defaultValue="">
        <option value="" disabled>Выберите устройство</option>
        {devices.map(device=><option key={device.id} value={device.id}>{device.label} · {device.id.slice(0,12)}…</option>)}
      </select></label>
      <label className="id-field"><span>Зашифрованный конверт</span>
        <textarea name="introduction" data-anonymous-mailbox-input value={input} onChange={event=>{setInput(event.target.value);setNotice("");}}
          rows={3} maxLength={INTRO_LIMIT} required autoComplete="off" autoCapitalize="none" spellCheck={false}/>
        <small>Передавайте конверт только предполагаемому получателю по доверенному каналу.</small></label>
    </IdentityForm>
    {notice && <p role="status" data-anonymous-mailbox-status>{notice}</p>}
  </details>;
}
