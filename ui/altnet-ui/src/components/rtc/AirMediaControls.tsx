import { useEffect, useRef, useState } from "react";
import { Camera, CameraOff } from "lucide-react";
import AirTracks from "./AirTracks";
import { airRequest } from "../../core/rtc/contactAir";
import { presetLongTitle, readRtcAudioConfig, writeRtcAudioConfig, type DenoisePreset } from "../../core/rtc/audio";

type Wire = {active:boolean; reconnecting?:boolean; error:string; devices:Record<string,string>; frames:Record<string, {serial:number; jpeg?:string}>};
type Picture = {serial:number; jpeg:string};
const presets: DenoisePreset[] = ["off", "balanced", "strong", "music"];

export default function AirMediaControls({room, names, connected = true,cinema=false,canShow=true}: {cinema?:boolean;canShow?:boolean;room:string; names:Record<string,string>; connected?:boolean}) {
  const [pictures, setPictures] = useState<Record<string,Picture>>({});
  const cache = useRef<Record<string,Picture>>({});
  const revision = useRef(0);
  const [camera, setCamera] = useState(false);
  const [trackActive,setTrackActive]=useState(false);
  const [resume, setResume] = useState(false);
  const [reconnecting, setReconnecting] = useState(false);
  const [devices, setDevices] = useState<Record<string,string>>({});
  const [device, setDevice] = useState("");
  const [switching, setSwitching] = useState(false);
  const [error, setError] = useState("");
  const [preset, setPreset] = useState(readRtcAudioConfig("fast").preset);
  const apply = (result: Wire) => {
    const next: Record<string,Picture> = {};
    for (const [id, frame] of Object.entries(result.frames)) {
      const previous = cache.current[id];
      if (frame.jpeg) next[id] = {serial:frame.serial, jpeg:frame.jpeg};
      else if (previous?.serial === frame.serial) next[id] = previous;
    }
    cache.current = next;
    setPictures(next);
    setCamera(result.active);
    setReconnecting(!!result.reconnecting);
    setDevices(result.devices);
    if (result.error) setError(result.error);
  };
  useEffect(() => {
    let active = true;
    let timer: number;
    async function poll() {
      const at = revision.current, started = performance.now();
      try {
        const known = Object.fromEntries(Object.entries(cache.current).map(([id, frame]) => [id,frame.serial]));
        const status = await airRequest<Wire>("airVideoFrames", {room, known});
        if (active && revision.current === at) apply(status);
      } catch {
        if (active && revision.current === at) { cache.current = {}; setPictures({}); }
      } finally {
        // Один запрос за раз. Время передачи свежего кадра входит в период опроса.
        const interval = cinema ? Math.max(16, 65 - (performance.now() - started)) : 65;
        if (active) timer = window.setTimeout(() => void poll(), document.hidden ? 1000 : Object.keys(cache.current).length ? interval : 650);
      }
    }
    void poll();
    const audioChanged = () => setPreset(readRtcAudioConfig("fast").preset);
    window.addEventListener("altnet-rtc-audio-fast", audioChanged);
    return () => {
      active = false;
      window.clearTimeout(timer);
      window.removeEventListener("altnet-rtc-audio-fast", audioChanged);
      void airRequest("airCameraOff", {room}).catch(() => {});
    };
  }, [room, cinema]);
  async function toggleCamera() {
    if(switching||trackActive&&!camera&&!reconnecting)return;
    const at = ++revision.current;
    setSwitching(true); setError("");
    try {
      const result = await airRequest<Wire>(camera || reconnecting ? "airCameraOff" : "airCameraOn", {room, device, resume});
      if (at === revision.current) apply(result);
    } catch (e) {
      if (at === revision.current) setError(e instanceof Error ? e.message : "Не удалось включить камеру.");
    } finally { if (at === revision.current) setSwitching(false); }
  }
  return <section className="air-media" aria-label="Видео и звук">
    {Object.keys(pictures).length > 0 && <div className="air-cameras">
      {Object.entries(pictures).map(([id,frame]) => <figure key={id}>
        <img src={"data:image/jpeg;base64," + frame.jpeg} alt={id === "self" ? "Изображение вашей камеры" : "Камера " + (names[id] ?? "участника")}/>
        <figcaption>{id === "self" ? "Вы" : names[id] ?? "Участник"}</figcaption>
      </figure>)}
    </div>}
    {reconnecting && <p role="status">Камера выключена. Ждём прежних участников, чтобы вернуть видео.</p>}
    <div className="air-media-tools"><button type="button" aria-pressed={camera} disabled={switching || ((!canShow||trackActive)&&!camera&&!reconnecting) || (!connected && !camera && !reconnecting)} onClick={() => void toggleCamera()}>
      {camera || reconnecting ? <CameraOff size={16}/> : <Camera size={16}/>} {reconnecting ? "Отменить восстановление видео" : camera ? "Выключить камеру" : "Включить камеру"}
    </button>
    {Object.keys(devices).length > 1 && <label>Камера <select aria-label="Устройство камеры" disabled={camera || reconnecting || switching || trackActive} value={device} onChange={e=>setDevice(e.target.value)}>
      <option value="">По умолчанию</option>{Object.entries(devices).map(([id,name])=><option key={id} value={id}>{name} ({id})</option>)}
    </select></label>}
    {!cinema&&<label><input type="checkbox" checked={resume} disabled={camera || reconnecting || switching || trackActive} onChange={e=>setResume(e.target.checked)}/> Возвращать видео после обрыва до 90 секунд</label>}
    <label>Шумоподавление <select value={preset} onChange={e => {
      const choice = e.target.value as DenoisePreset;
      writeRtcAudioConfig("fast", {...readRtcAudioConfig("fast"),preset:choice});
      setPreset(readRtcAudioConfig("fast").preset);
    }}>{presets.map(p => <option key={p} value={p}>{presetLongTitle(p)}</option>)}</select></label></div>
    {!cinema&&<AirTracks room={room} names={names} connected={connected} camera={camera || reconnecting || switching || !canShow} device={device} onCapture={setTrackActive}/> }
    {error && <p role="alert">{error}</p>}
  </section>;
}
