import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { AudioLines, Mic, MicOff, Phone, PhoneOff, Radio, X } from "lucide-react";
import { nativeVoiceReleasing, releaseNativeVoice, type NativeVoice, type NativeVoiceState } from "../../core/rtc/nativeVoice";
import { voiceSign } from "../../core/rtc/contactAir";
import { AirTile } from "./AirStage";

type Session = { pending?: Promise<unknown>; timer?: number; sequence: number };
const empty: NativeVoiceState = { phase: "idle", self: "", peer: "", muted: false,
  localLevel: 0, remoteLevel: 0, localSpeaking: false, remoteSpeaking: false };

function errorText(e: unknown) {
  return e instanceof Error && e.message ? e.message : "Не удалось связаться с голосовой службой.";
}

export default function NativeAirCall({ api }: { api: NativeVoice }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const live = useRef<Session | null>(null);
  const [open, setOpen] = useState(false);
  const [state, setState] = useState<NativeVoiceState>(empty);
  const [mutePending, setMutePending] = useState<boolean | null>(null);

  const release = useCallback(() => {
    const session = live.current;
    if (!session) return;
    live.current = null;
    window.clearTimeout(session.timer);
    releaseNativeVoice(api, session.pending);
  }, [api]);
  useEffect(() => {
    function hide() {
      release();
      setOpen(false);
      setState(empty);
      setMutePending(null);
    }
    window.addEventListener("pagehide", hide);
    return () => { window.removeEventListener("pagehide", hide); release(); };
  }, [release]);
  useLayoutEffect(() => {
    if (open && dialog.current && !dialog.current.open) dialog.current.showModal();
  }, [open]);

  function finishError(session: Session, error: string) {
    if (live.current !== session) return;
    release();
    setMutePending(null);
    setState({ ...empty, phase: "error", error });
  }
  async function poll(session: Session) {
    if (live.current !== session) return;
    const sequence = session.sequence;
    try {
      const next = await api.status();
      if (live.current !== session || sequence !== session.sequence) return;
      if (next.phase === "error") { finishError(session, next.error || "Голосовая связь прервана."); return; }
      if (next.phase === "idle") release();
      setState(next);
      setMutePending(null);
      if (live.current === session) session.timer = window.setTimeout(() => void poll(session), 200);
    } catch (e) { if (session.sequence === sequence) finishError(session, errorText(e)); }
  }
  async function join() {
    if (live.current) return;
    setOpen(true);
    if (nativeVoiceReleasing()) {
      setState({ ...empty, phase: "error", error: "Предыдущий звонок завершается. Повторите вход через секунду." });
      return;
    }
    const session: Session = { sequence: 0 };
    live.current = session;
    setState({ ...empty, phase: "waiting" });
    setMutePending(null);
    try {
      session.pending = api.join();
      await session.pending;
      session.pending = undefined;
      await poll(session);
    } catch (e) { finishError(session, errorText(e)); }
  }
  async function mute() {
    const session = live.current;
    if (!session || session.pending || mutePending !== null) return;
    const value = !state.muted;
    setMutePending(value);
    window.clearTimeout(session.timer);
    session.sequence++;
    try {
      session.pending = api.mute(value);
      await session.pending;
      session.pending = undefined;
      await poll(session);
    } catch (e) { finishError(session, errorText(e)); }
  }
  function close() {
    release();
    setOpen(false);
    setState(empty);
    setMutePending(null);
    opener.current?.focus();
  }
  const connected = state.phase === "connected";
  const muted = mutePending === true || state.muted;
  const local = connected && !muted && state.localSpeaking;
  const remote = connected && state.remoteSpeaking;
  let status = "Звонок завершён";
  if (state.phase === "waiting") status = "Ожидаем собеседника";
  if (state.phase === "error") status = "Связь недоступна";
  if (connected) {
    status = "На связи";
    if (local) status = "Вы говорите";
    if (remote) status = local ? "Вы говорите одновременно" : "Говорит " + state.peer;
  }
  const participants = state.participants;
  if (participants) {
    const talking = [...(local ? ["вы"] : []), ...participants.filter(p => p.speaking).map(p => p.name)];
    if (!connected) status = "Ожидаем участников";
    else if (talking.length > 1) status = "Говорят " + talking.join(", ");
    else if (talking.length === 1) status = local ? "Вы говорите" : "Говорит " + talking[0];
  }
  return <>
    <button type="button" ref={opener} data-air-join="" onClick={join}><Phone size={16}/>Войти в Эфир</button>
    {open && <dialog ref={dialog} className="air-dialog" data-air-phase={state.phase} aria-labelledby="native-air-title" onClose={close}>
      <header className="air-head"><span><Radio size={17}/>AltNet Dev<i>/</i>voice</span>
        <button type="button" aria-label="Закрыть Эфир" onClick={() => dialog.current?.close()}><X size={19}/></button></header>
      <div className="air-sheet">
        <div className="air-title"><h2 id="native-air-title">Эфир</h2></div>
        <div className="air-status"><span role="status"><AudioLines size={18}/>{status}</span><small>{participants ? "Групповой эфир" : "Личный звонок"} · Быстрый профиль</small></div>
        <ul className={"air-stage " + (participants ? "air-stage-room" : "air-stage-pair")} aria-label="Участники звонка">
          <AirTile person={{ id:"local", name:state.self ? state.self + " · Вы" : "Вы", callsign:voiceSign(state.self), muted }}
            enabled={connected} localSpeaking={connected ? local : undefined} localLevel={state.localLevel}/>
          {participants ? participants.map(p => <AirTile key={p.id}
            person={{id:p.id, name:p.name, callsign:voiceSign(p.name)}} enabled={connected}
            localSpeaking={p.speaking} localLevel={p.level}/>) : <AirTile person={{ id:"remote", name:state.peer || "Собеседник", callsign:voiceSign(state.peer) }}
            enabled={connected} localSpeaking={connected ? remote : undefined} localLevel={state.remoteLevel}/>}
        </ul>
        <footer className="air-foot">
          {state.error && <p role="alert">{state.error}</p>}
          {state.phase === "waiting" && <p>{participants ? "Участники появятся, когда войдут в комнату." : "Собеседник может войти в эту комнату со своего клиента."}</p>}
          {(connected || (state.phase === "waiting" && Boolean(state.self))) &&
            <button type="button" aria-pressed={muted} disabled={mutePending !== null} onClick={mute}>
              {muted ? <MicOff size={16}/> : <Mic size={16}/>}{muted ? "Включить микрофон" : "Выключить микрофон"}</button>}
          {state.phase === "error" || state.phase === "idle"
            ? <button type="button" onClick={join}><Phone size={16}/>Войти снова</button>
            : <button type="button" className="air-end" onClick={() => dialog.current?.close()}><PhoneOff size={16}/>Завершить звонок</button>}
        </footer>
      </div>
    </dialog>}
  </>;
}
