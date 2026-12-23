import { useCallback, useEffect, useRef, useState } from "react";
import { Mic, MicOff, Radio } from "lucide-react";
import { AirSeal } from "./AirStage";
import {beginAnonymousCall,beginOwnSyncCall,endOwnSyncCall,finishAnonymousCall} from "../../core/identity/deviceSyncAuto";

type State = {phase: string; reserve?: string; muted: boolean; invite?: string; localSpeaking: boolean; remoteSpeaking: boolean};
const captions: Record<string,string> = {
  connecting:"Устанавливаем соединение через Tor…", waiting:"Приглашение действует пять минут.",
  incoming:"Участник открыл приглашение. Принять звонок?", ringing:"Ожидаем ответа пригласившего.",
  accepted:"Подключаем голосовой канал…", connected:"Голосовой канал через Tor установлен.",
  reconnecting:"Связь прервалась. Восстанавливаем звонок через Tor…",
  ended:"Звонок завершён.", error:"Связь через Tor недоступна. Для новой попытки создайте приглашение.",
};

export default function AnonymousAirRoom({allowed}:{allowed:boolean}) {
  const api=window.location.protocol==="resource:" ? window.altNetVoice?.air : undefined;
  const [state,setState]=useState<State|null>(null);
  const [reserve,setReserve]=useState(false);
  const [link,setLink]=useState("");
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const active=useRef(false);
  const lease=useRef<number|undefined>(undefined);
  const revision=useRef(0);
  const invoke=useCallback(async (op:string,arg:unknown=null)=>{
    if (!api) throw new Error();
    const next=await api(op,JSON.stringify(arg)) as State & {airError?:string};
    if (next?.airError) throw new Error(next.airError);
    return next;
  },[api]);
  const hasCall=!!state;
  useEffect(()=>{
    const generation=revision;
    return ()=>{
      generation.current++;
      const currentLease=lease.current;
      if (active.current && currentLease!==undefined && api) {
        // Keep the import gate closed until native cleanup is confirmed.
        // A later room gets another lease and cannot be released by this one.
        void invoke("anonLeave").then(()=>finishAnonymousCall(currentLease)).catch(()=>{});
      }
      active.current=false;
      lease.current=undefined;
    };
  },[api,allowed,invoke]);
  useEffect(()=>{
    if (!hasCall || !allowed || !active.current) return;
    let stopped=false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      const generation=revision.current;
      try {
        const next=await invoke("anonPoll");
        if(!stopped && generation===revision.current) setState(next);
      } catch {
        if(!stopped && generation===revision.current) setError("Служба звонка не отвечает.");
      }
      if(!stopped) timer=setTimeout(poll,550);
    }
    timer=setTimeout(poll,550);
    return ()=>{stopped=true;clearTimeout(timer);};
  },[hasCall,invoke,allowed]);
  async function act(op:string,arg:unknown=null) {
    if (!allowed || !api || busy) return;
    const starting=op==="anonCreate" || op==="anonJoin";
    if(starting && !beginOwnSyncCall()){setError("Сохраняются данные устройств. Повторите вызов через несколько секунд.");return;}
    const generation=++revision.current;
    setBusy(true);setError("");
    if (starting) {active.current=true;lease.current=beginAnonymousCall();}
    try {
      const next=await invoke(op,arg);
      if (generation!==revision.current) return;
      if (op==="anonLeave") {active.current=false;if(lease.current!==undefined)finishAnonymousCall(lease.current);lease.current=undefined;setState(null);setLink("");}
      else {setState(next); if(op==="anonJoin")setLink("");}
    } catch {
      if(generation!==revision.current)return;
      setError("Действие не выполнено. Проверьте приглашение и доступность Tor.");
      if(op==="anonJoin" || op==="anonCreate") {
        active.current=false;
        const currentLease=lease.current;lease.current=undefined;
        if(currentLease!==undefined)void invoke("anonLeave").then(()=>finishAnonymousCall(currentLease)).catch(()=>{});
      }
    } finally {if(starting)endOwnSyncCall();if(generation===revision.current)setBusy(false);}
  }
  return <section className="air-entry" aria-label="Анонимный Эфир">
    <div className="air-entry-paper"><Radio size={19}/><h2>Эфир через Tor</h2><AirSeal callsign="Эфир"/></div>
    <div className="air-entry-body">
      {!api || !allowed ? <p>{!allowed?"Звонок сейчас недоступен.":"Откройте голосовую комнату в приложении AltNet для Ubuntu."}</p>
      : !state ? <>
        <p>Голосовой звонок на двоих. Микрофон каждый включает сам после соединения.</p>
        <p>Для видео и показа экрана оба участника должны выбрать быстрый профиль.</p>
        <label><input type="checkbox" checked={reserve} onChange={e=>setReserve(e.target.checked)}/> Подготовить резерв Tor для этого звонка</label>
        {reserve && <small>Дополнительный процесс Tor использует память и трафик до выхода из комнаты. Доступно для системного Tor.</small>}
        <button disabled={busy} onClick={()=>void act("anonCreate",reserve || null)}>Создать приглашение</button>
        <label>Ссылка собеседника <textarea value={link} maxLength={4200} onChange={e=>setLink(e.target.value)} spellCheck={false} autoComplete="off"/></label>
        <button disabled={busy || !link.trim()} onClick={()=>void act("anonJoin",link.trim())}>Войти по приглашению</button>
      </> : <>
        <p role="status">{captions[state.phase]}</p>
        {state.reserve==="ready" && <small>Резерв Tor готов</small>}
        {state.reserve==="preparing" && <small>Подготовка резерва Tor…</small>}
        {state.reserve==="unavailable" && <small>Резерв недоступен. Звонок использует основной Tor.</small>}
        {state.invite && <label>Одноразовая ссылка <textarea readOnly value={state.invite} onFocus={e=>e.currentTarget.select()}/></label>}
        {state.phase==="incoming" && <button disabled={busy} onClick={()=>void act("anonApprove")}>Принять звонок</button>}
        {state.phase==="connected" && <>
          <p>{state.localSpeaking?"Вы говорите":"Вы"} · {state.remoteSpeaking?"Собеседник говорит":"Собеседник"}</p>
          <button disabled={busy} onClick={()=>void act(state.muted?"anonMicOn":"anonMicOff")}>{state.muted?<Mic/>:<MicOff/>}{state.muted?"Включить микрофон":"Выключить микрофон"}</button>
        </>}
        {state.phase==="reconnecting" && !state.muted &&
          <button disabled={busy} onClick={()=>void act("anonMicOff")}><MicOff/>Выключить микрофон</button>}
        <button disabled={busy} onClick={()=>void act("anonLeave")}>{["ended","error"].includes(state.phase)?"Закрыть":"Выйти"}</button>
      </>}
      {error && <p role="alert">{error}</p>}
    </div>
  </section>;
}
