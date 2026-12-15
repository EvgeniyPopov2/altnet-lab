import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { accountService } from "../../core/identity/accountService";
import { ArrowUpRight, AudioLines, Mic, MicOff, Pause, Radio, X } from "lucide-react";
import { useMicTest } from "../../core/media/useMicTest";
import type { PrivacyProfile } from "../../core/policy/types";
import { readRtcAudioConfig } from "../../core/rtc/audio";
import { readVoiceVideoSettings } from "../../core/settings/voiceVideo";
import { AirSeal, AirTile } from "./AirStage";
import { roomParticipants } from "./airParticipants";
import type { NativeVoice } from "../../core/rtc/nativeVoice";
import { inviteToAir } from "../../core/rtc/contactAir";
import NativeAirCall from "./NativeAirCall";
import AnonymousAirRoom from "./AnonymousAirRoom";

type Mode = "mic" | "demo";

type VoiceRoomProps = {
  server:string; channel:string; callsign?:string; profile:PrivacyProfile; panic:boolean; allowed:boolean; native?:NativeVoice;
};
export default function VoiceAirRoom(props: VoiceRoomProps) {
  if (props.profile==="anon") return <AnonymousAirRoom allowed={props.allowed && !props.panic}/>;
  return <FastAirRoom {...props}/>;
}

function FastAirRoom({ server, channel, callsign, profile, panic, allowed, native }: VoiceRoomProps) {
  const [mode, setMode] = useState<Mode | null>(null);
  const account=useSyncExternalStore(accountService.subscribe,accountService.getSnapshot);
  useEffect(()=>{void accountService.initialize();},[]);
  const contactMode=account.status==="locked" || account.status==="unlocked";
  const opener = useRef<HTMLButtonElement | null>(null);
  function open(next: Mode, trigger: HTMLButtonElement) {
    opener.current = trigger;
    setMode(next);
  }
  function close() {
    setMode(null);
    opener.current?.focus();
  }
  return <section className="air-entry" aria-label="Эфир голосовой комнаты">
    <div className="air-entry-paper"><Radio size={19}/><h2>Эфир</h2><p>Голосовая комната · {channel}</p><AirSeal callsign={callsign}/></div>
    <div className="air-entry-body"><p>{!allowed ? "Для просмотра комнаты нужна роль участника." : panic ? "Действует режим паники." : contactMode ? (account.status==="unlocked" ? "Пригласите людей из проверенных контактов быстрого профиля." : "Разблокируйте профиль, чтобы пригласить контакты.") : native ? "Войдите в личный звонок с микрофоном, чтобы поговорить с закреплённым собеседником." : "Сетевой звонок пока недоступен. Можно проверить позывной до подключения."}</p>
      <div>{native?.air && account.status==="unlocked" && allowed && !panic && <button type="button" data-air-choose="" onClick={()=>inviteToAir()}><Radio size={16}/>Пригласить из контактов</button>}
        {native && account.status==="absent" && allowed && !panic && <NativeAirCall api={native}/>}
        <button type="button" disabled={!allowed || panic} onClick={event => open("demo", event.currentTarget)}><AudioLines size={16}/>Пример разговора</button>
        <button type="button" disabled={!allowed || panic} onClick={event => open("mic", event.currentTarget)}><Mic size={16}/>Мой микрофон <ArrowUpRight size={14}/></button></div>
    </div>
    {mode && allowed && !panic && <VoiceRoomDialog profile={profile} server={server} channel={channel} startMode={mode} close={close}/>}
  </section>;
}

function VoiceRoomDialog({ profile, server, channel, startMode, close }: {
  profile:PrivacyProfile; server:string; channel:string; startMode:Mode; close:() => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const audioElRef = useRef<HTMLAudioElement>(null);
  const [mode, setMode] = useState(startMode);
  const [selected, setSelected] = useState<string | null>("alice");
  const [testing, setTesting] = useState(false);
  const [vv] = useState(() => readVoiceVideoSettings(profile));
  const [cfg] = useState(() => readRtcAudioConfig(profile));
  const meter = useMicTest({
    active:mode === "mic" && testing, inputDeviceId:vv.inputDeviceId, outputDeviceId:vv.outputDeviceId,
    micVolumePct:vv.micVolume, outputVolumePct:0, inputMode:vv.inputMode, vadThresholdPct:vv.vadThreshold,
    pttHotkey:vv.pttHotkey, monitor:false, audioElRef,
    constraints:{ echoCancellation:cfg.aec, autoGainControl:cfg.agc, noiseSuppression:cfg.preset !== "off" },
  });
  useLayoutEffect(() => {
    const el = dialog.current;
    if (el && !el.open) el.showModal();
  }, []);
  useEffect(() => {
    function inactive() { if (document.hidden) setTesting(false); }
    document.addEventListener("visibilitychange", inactive);
    return () => document.removeEventListener("visibilitychange", inactive);
  }, []);
  function switchMode(next: Mode) {
    if (mode !== next) { setTesting(false); setMode(next); }
  }
  const example = mode === "demo";
  const speaker = roomParticipants.find(person => person.id === selected);
  const localSpeaking = testing && meter.running && meter.speaking && (vv.inputMode !== "ptt" || meter.pttDown) && !meter.error;
  const report = example ? speaker ? speaker.id === "me" ? "Вы говорите" : "Говорит " + speaker.name : "Все молчат" :
    localSpeaking ? "Вы говорите" : meter.error ? "Проверка недоступна" : testing ? meter.running ? "Тишина" : "Ожидание микрофона" : "Микрофон выключен";
  return <dialog ref={dialog} className="air-dialog" aria-labelledby="air-room-title" onClose={close}>
    <header className="air-head"><span><Radio size={17}/>{server}<i>/</i>{channel}</span>
      <button type="button" autoFocus title="Закрыть Эфир" aria-label="Закрыть Эфир" onClick={() => dialog.current?.close()}><X size={19}/></button></header>
    <div className="air-sheet">
      <div className="air-title"><h2 id="air-room-title">Эфир</h2><div className="air-modes" role="group" aria-label="Режим эфира">
        <button type="button" aria-pressed={!example} onClick={() => switchMode("mic")}><Mic size={15}/>Микрофон</button>
        <button type="button" aria-pressed={example} onClick={() => switchMode("demo")}><AudioLines size={15}/>Пример</button>
      </div></div>
      <div className="air-status"><span role="status"><AudioLines size={18}/>{report}</span><small>{example ? "Демонстрация" : "Локальная проверка"}</small></div>
      <ul className={"air-stage" + (!example ? " air-stage-solo" : "")} aria-label="Участники эфира">
        {example ? roomParticipants.map(person => <AirTile key={person.id} person={person} demoSpeaking={selected === person.id} onChoose={() => setSelected(person.id)}/>)
          : <AirTile person={{...roomParticipants[0], muted:!testing || !!meter.error}} enabled={testing} localSpeaking={Boolean(localSpeaking)} localLevel={meter.level}/>}
      </ul>
      {example ? <footer className="air-foot"><p>Выберите позывной, чтобы увидеть, кто говорит.</p>
        <button type="button" aria-pressed={selected === null} onClick={() => setSelected(null)}><Pause size={15}/>Тишина</button></footer>
        : <footer className="air-foot"><p>{meter.error || (testing && vv.inputMode === "ptt" ? "Режим PTT · " + vv.pttHotkey : "Уровень звука измеряется на этом устройстве.")}</p>
          <button type="button" onClick={() => setTesting(!testing)}>{testing ? <MicOff size={16}/> : <Mic size={16}/>}
            {testing ? "Остановить проверку" : "Проверить микрофон"}</button></footer>}
    </div>
  </dialog>;
}
