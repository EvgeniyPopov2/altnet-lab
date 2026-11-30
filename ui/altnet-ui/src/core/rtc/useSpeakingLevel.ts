import { useEffect, useRef, useState } from "react";
import { measureSpeech, meterIntervalMs, vadPctToRms } from "../media/speechMeter";

const quiet = { speaking: false, level: 0 };
let sharedContext: AudioContext | null = null;
let users = 0;

// Участники комнаты делят один Web Audio контекст. Владельцем MediaStream остаётся транспорт.
function acquireContext() {
  const Audio = window.AudioContext || (window as Window & { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!Audio) return null;
  sharedContext ??= new Audio();
  users++;
  return sharedContext;
}

function releaseContext(ctx: AudioContext) {
  if (--users === 0) {
    sharedContext = null;
    if (ctx.state !== "closed") void ctx.close().catch(() => {});
  }
}

export function useSpeakingLevel(stream: MediaStream | undefined, enabled: boolean, thresholdPct = 65) {
  const [reading, setReading] = useState(quiet);
  const threshold = useRef(vadPctToRms(thresholdPct));
  useEffect(() => { threshold.current = vadPctToRms(thresholdPct); }, [thresholdPct]);
  useEffect(() => {
    if (!stream || !enabled) { setReading(quiet); return; }
    let detach: (() => void) | undefined;
    function connect() {
      detach?.();
      detach = undefined;
      setReading(quiet);
      const track = stream?.getAudioTracks().find(item => item.readyState === "live");
      if (!track || document.hidden) return;
      let ctx: AudioContext | null = null;
      let source: MediaStreamAudioSourceNode | undefined;
      let analyser: AnalyserNode | undefined;
      let timer: number | undefined;
      let lastVoice = -Infinity;
      function silence() { lastVoice = -Infinity; setReading(quiet); }
      detach = () => {
        window.clearInterval(timer);
        track?.removeEventListener("mute", silence);
        track?.removeEventListener("ended", connect);
        source?.disconnect();
        analyser?.disconnect();
        if (ctx) releaseContext(ctx);
      };
      try {
        ctx = acquireContext();
        if (!ctx) return;
        source = ctx.createMediaStreamSource(new MediaStream([track]));
        analyser = ctx.createAnalyser();
        analyser.fftSize = 1024;
        source.connect(analyser);
        const samples = new Uint8Array(analyser.fftSize);
        if (ctx.state === "suspended") void ctx.resume().catch(() => {});
        track.addEventListener("ended", connect);
        track.addEventListener("mute", silence);
        timer = window.setInterval(() => {
          if (track.readyState === "ended") { connect(); return; }
          if (!track.enabled || track.muted || ctx?.state !== "running" || !analyser) { silence(); return; }
          analyser.getByteTimeDomainData(samples);
          const result = measureSpeech(samples, threshold.current, performance.now(), lastVoice);
          lastVoice = result.lastVoice;
          const level = Math.round(result.level * 12) / 12;
          setReading(prev => prev.speaking === result.speaking && prev.level === level ? prev : { speaking: result.speaking, level });
        }, meterIntervalMs);
      } catch { detach(); detach = undefined; }
    }
    connect();
    stream.addEventListener("addtrack", connect);
    stream.addEventListener("removetrack", connect);
    document.addEventListener("visibilitychange", connect);
    return () => {
      document.removeEventListener("visibilitychange", connect);
      stream.removeEventListener("addtrack", connect);
      stream.removeEventListener("removetrack", connect);
      detach?.();
    };
  }, [stream, enabled]);
  return enabled && stream ? reading : quiet;
}
