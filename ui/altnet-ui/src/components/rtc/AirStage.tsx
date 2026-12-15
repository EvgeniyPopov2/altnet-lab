import type { CSSProperties } from "react";
import { AudioLines, Mic, MicOff } from "lucide-react";
import { RoomMark } from "../../design/MotifArt";
import { useSpeakingLevel } from "../../core/rtc/useSpeakingLevel";

import type { AirParticipant } from "./airParticipants";
import "./voiceAir.css";

const silhouettes = Array.from({ length: 4 }, (_, ring) => {
  const points = Array.from({ length: 128 }, (_, i) => {
    const a = i * 2 * Math.PI / 128;
    const r = 40 + ring * 4.4 + (2.3 + ring * .6) * Math.sin(3 * a + ring * .27) + 1.6 * Math.sin(6 * a - ring * .28);
    return [(64 + Math.cos(a) * r).toFixed(2), (64 + Math.sin(a) * r).toFixed(2)].join(" ");
  });
  return "M" + points.join(" L") + "Z";
});

export function AirSeal({ callsign }: { callsign?: string }) {
  return <span className="air-seal" aria-hidden="true">
    <svg viewBox="0 0 128 128" className="air-waves" focusable="false">
      {silhouettes.map((d, i) => <path key={i} d={d}/>)}
    </svg>
    <RoomMark motif="callsign" roomId={callsign ?? "air"}/>
  </span>;
}

export function AirTile({ person, enabled = false, threshold, localSpeaking, localLevel, demoSpeaking, onChoose }: {
  person: AirParticipant; enabled?: boolean; threshold?: number; localSpeaking?: boolean; localLevel?: number;
  demoSpeaking?: boolean; onChoose?: () => void;
}) {
  const measured = useSpeakingLevel(person.audioStream, enabled && !person.muted && demoSpeaking === undefined, threshold);
  const speaking = !person.muted && (demoSpeaking ?? (enabled && (localSpeaking ?? measured.speaking)));
  const level = demoSpeaking === undefined ? localLevel ?? measured.level : .72;
  const hasInput = person.audioStream || localSpeaking !== undefined || demoSpeaking !== undefined;
  let status = hasInput ? "Тишина" : "Нет аудиопотока";
  if (speaking) status = "Говорит";
  if (person.muted) status = "Микрофон выключен";
  const StatusIcon = person.muted ? MicOff : speaking ? AudioLines : Mic;
  const body = <>
    <AirSeal callsign={person.callsign}/>
    <b>{person.name}</b>
    <span className="air-person-status"><StatusIcon size={13} aria-hidden="true"/>{status}</span>
  </>;
  const style = { "--air-volume": speaking ? Math.max(0, Math.min(1, level)) : 0 } as CSSProperties;
  return <li className="air-person" data-person={person.id} data-speaking={speaking} data-muted={Boolean(person.muted)} style={style}>
    {onChoose ? <button type="button" className="air-person-button" aria-label={person.id === "me" ? "Вы говорите" : "Говорит " + person.name} aria-pressed={speaking} disabled={person.muted} onClick={onChoose}>{body}</button>
      : <div className="air-person-body">{body}</div>}
  </li>;
}
