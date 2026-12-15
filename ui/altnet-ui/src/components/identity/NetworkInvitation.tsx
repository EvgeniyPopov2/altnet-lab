import { useEffect, useRef, useState } from "react";
import { RadioTower } from "lucide-react";
import { airRequest } from "../../core/rtc/contactAir";
import InvitationQr from "./InvitationQr";
import { IdentityForm, Material } from "./IdentityFields";

const labels = {
  off: "Выключена", starting: "Ожидаем соединения с Tor…", ready: "Готова к приглашениям",
  stopping: "Выключается…", failed: "Не удалось запустить", unavailable: "Управление недоступно",
};
type Entry = {state:keyof typeof labels; canControl:boolean; generation:string|null};
type Link = {link:string; until:number; generation?:string};

export default function NetworkInvitation() {
  const [entry, setEntry] = useState<Entry>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [link, setLink] = useState<Link>();
  const command = useRef(false);
  const revision = useRef(0);
  function accept(next:Entry) {
    setEntry(next);
    setLink(old => old?.generation && old.generation !== next.generation ? undefined : old);
  }
  useEffect(() => {
    let live = true, reading = false;
    let timer:ReturnType<typeof setTimeout>;
    async function read() {
      clearTimeout(timer);
      if (!live || document.hidden || reading) return;
      const version = revision.current;
      let delay = 4000;
      if (!command.current) {
        reading = true;
        try {
          const next = await airRequest<Entry>("airEntryStatus");
          if (live && version === revision.current) accept(next);
          if (next.state === "starting" || next.state === "stopping") delay = 900;
        } catch {
          if (live && version === revision.current) accept({state:"unavailable", canControl:false, generation:null});
        } finally { reading = false; }
      }
      if (live && !document.hidden) timer = setTimeout(read, delay);
    }
    void read();
    document.addEventListener("visibilitychange", read);
    return () => { live = false; clearTimeout(timer); document.removeEventListener("visibilitychange", read); };
  }, []);
  async function toggle(start:boolean) {
    if (command.current) return;
    command.current = true;
    revision.current++;
    setBusy(true); setError("");
    try {
      const next = await airRequest<Entry>(start ? "airEntryStart" : "airEntryStop");
      accept(next);
      if (!start) setLink(undefined);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Не удалось изменить состояние."); }
    finally { command.current = false; setBusy(false); }
  }
  const start = entry?.state === "off" || entry?.state === "failed";
  const waiting = entry?.state === "starting" || entry?.state === "stopping";
  return <>
    <section className="id-entry" aria-label="Точка входа через Tor">
      <div className="id-card-heading"><RadioTower size={20}/><div><strong>Точка входа через Tor</strong>
        <p role="status" data-entry-state={entry?.state ?? "loading"}>{entry ? labels[entry.state] : "Проверяем состояние…"}</p></div></div>
      <p>Включите её, чтобы пригласить человека из другой сети. Она работает и после закрытия AltNet, до выключения или перезагрузки устройства.</p>
      {entry?.canControl && entry.state !== "unavailable" ? <button type="button" className="id-link" data-entry-action={start ? "start" : "stop"}
        disabled={busy || entry.state === "stopping"} onClick={()=>void toggle(start)}>
        {start ? "Включить точку входа" : "Выключить точку входа"}</button>
        : entry && <p>Для управления нужны системные службы Ubuntu и право на управление точкой входа.</p>}
      {entry?.state === "ready" && <p>Выключение прервёт подключения, которые сейчас идут через эту точку.</p>}
      {error && <p className="id-error" role="alert">{error}</p>}
    </section>
    <IdentityForm action="network-link" disabled={!entry || busy || waiting} label={link ? "Заменить ссылку" : "Создать одноразовую ссылку"} run={async()=>{
      const generation = entry?.generation ?? undefined;
      setLink(undefined);
      const created = await airRequest<Link>("airLinkCreate", generation ? {generation} : {});
      setLink({...created, generation});
    }}>
      <p>Передайте ссылку лично и подтвердите код собеседника в течение 15 минут.</p>
    </IdentityForm>
    {link && (!link.generation || link.generation === entry?.generation) && <>
      <Material name="join-link" label={"Одноразовая ссылка до "+new Date(link.until*1000).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"})} value={link.link} secret/>
      <p>{link.link.startsWith("alt://join/v3/") ? "Ссылка и QR содержат точку входа через Tor."
        : link.link.startsWith("alt://join/v2/") ? "В ссылке и QR есть адреса для первого подключения к сети."
        : "Ссылка сработает, если собеседник уже в вашей сети Yggdrasil или может подключиться по локальной сети."}</p>
      <details className="id-qr" data-link-qr=""><summary>Показать QR для входа</summary><InvitationQr key={link.link} value={link.link}/></details>
      <IdentityForm action="revoke-link" label="Отозвать ссылку" run={async()=>{await airRequest("airLinkCancel",{side:"host"});setLink(undefined);}}/>
    </>}
  </>;
}
