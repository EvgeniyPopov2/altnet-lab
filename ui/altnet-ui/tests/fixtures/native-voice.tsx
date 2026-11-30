import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import AirMediaControls from "../../src/components/rtc/AirMediaControls";
import VoiceAirRoom from "../../src/components/rtc/VoiceAirRoom";
import { nativeVoiceRoom } from "../../src/core/rtc/nativeVoice";

export default function TestRoom() {
  const [settings, set] = useState({ fast: true, panic: false, server: "altdev", voice: true, role: true });
  useEffect(() => {
    const update = (event: Event) => set(previous => ({ ...previous, ...(event as CustomEvent).detail }));
    window.addEventListener("fixture-settings", update);
    return () => window.removeEventListener("fixture-settings", update);
  }, []);
  const profile = settings.fast ? "fast" : "anon";
  const api = nativeVoiceRoom(new URL("resource://altnet-workspace/index.html"),
    window.altNetVoice, profile, settings.server, settings.voice ? "voice" : "general");
  return <VoiceAirRoom server="AltNet Dev" channel="voice" profile={profile}
    allowed={settings.role} panic={settings.panic} native={api}/>;
}
createRoot(document.getElementById("root")!).render(<StrictMode>{location.search === "?camera" ?
  <AirMediaControls room="fixture-room" names={{friend:"Маяк"}}/> : <TestRoom/>}</StrictMode>);
