import { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { useSpeakingLevel } from "../../src/core/rtc/useSpeakingLevel";
import { useMicTest } from "../../src/core/media/useMicTest";

const Audio = window.AudioContext || (window as Window & { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;

function UnsupportedAudio() {
  const [active, setActive] = useState(false);
  const state = useMicTest({
    active, inputDeviceId: "default", outputDeviceId: "default", micVolumePct: 100,
    outputVolumePct: 0, inputMode: "vad", vadThresholdPct: 25, pttHotkey: "", monitor: false,
    audioElRef: useRef(null), constraints: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
  });
  return <><button onClick={() => setActive(true)}>Проверить доступность</button><output>{state.error}</output></>;
}

// Две независимые звуковые дорожки. Сигнал идёт в MediaStream, а не в динамики или сеть.
function makeInput(context: AudioContext) {
  const osc = context.createOscillator();
  const gain = context.createGain();
  const destination = context.createMediaStreamDestination();
  gain.gain.value = 0;
  osc.connect(gain).connect(destination);
  osc.start();
  return { osc, gain, stream: destination.stream, track: destination.stream.getAudioTracks()[0] };
}

function Participant({ input, id }: { input: ReturnType<typeof makeInput>; id: string }) {
  const [enabled, setEnabled] = useState(true);
  const { speaking, level } = useSpeakingLevel(input.stream, enabled);
  return <section aria-label={id}>
    <output data-speaking={speaking} data-level={level} data-track={input.track.readyState}/>
    <button onClick={() => { input.gain.gain.value = 0.5; }}>Сигнал</button>
    <button onClick={() => { input.gain.gain.value = 0; }}>Тишина</button>
    <button onClick={() => { input.track.enabled = !input.track.enabled; }}>Микрофон</button>
    <button onClick={() => setEnabled(!enabled)}>Слушатель</button>
    <button onClick={() => input.track.stop()}>Окончание</button>
  </section>;
}

export function Harness() {
  const ctx = useRef<AudioContext | null>(null);
  const [inputs, setInputs] = useState<ReturnType<typeof makeInput>[]>([]);
  useEffect(() => () => {
    if (!inputs.length) return;
    for (const input of inputs) { input.osc.stop(); input.track.stop(); }
    if (ctx.current && ctx.current.state !== "closed") void ctx.current.close();
  }, [inputs]);
  return <>{!inputs.length && <button onClick={() => {
    const context = new Audio();
    void context.resume();
    setInputs([makeInput(context), makeInput(context)]);
    ctx.current = context;
  }}>Начать</button>}{inputs.map((input, i) => <Participant key={i} id={"Участник " + i} input={input}/>)}</>;
}
createRoot(document.getElementById("root")!).render(Audio ? <Harness/> : <UnsupportedAudio/>);
