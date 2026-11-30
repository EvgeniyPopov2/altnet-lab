import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Mic, MicOff, Phone, PhoneIncoming, PhoneOff } from "lucide-react";
import { accountService, type Profile } from "../../core/identity/accountService";
import { nativeVoiceReleasing, releaseNativeVoice, type NativeVoiceState } from "../../core/rtc/nativeVoice";
import { AirTile } from "./AirStage";

type Pins = {localCert:string;peerCert:string};
type Call = {timer?:number; lastCheck:number; signed:boolean; checked:boolean};
const captions:Record<NativeVoiceState["phase"],string> = {
  idle:"", waiting:"Ожидание соединения", proving:"Подтверждаем ваше устройство", checking:"Проверяем подпись собеседника",
  ringing:"Вызов отправлен", incoming:"Входящий звонок", connected:"На связи", error:"Связь прервана",
};
let owner:Call|undefined;
const describe = (e:unknown) => e instanceof Error ? e.message : "Не удалось открыть защищённый звонок.";

export default function ContactVoice({contactId,profile}:{contactId:string;profile:Profile}) {
  const snapshot=useSyncExternalStore(accountService.subscribe,accountService.getSnapshot);
  const api=window.location.protocol==="resource:" && window.location.hostname==="altnet-workspace" ? window.altNetVoice : undefined;
  const [pins,setPins]=useState<Pins|null>(null);
  const [state,setState]=useState<NativeVoiceState|null>(null);
  const [notice,setNotice]=useState("");
  const live=useRef<Call|null>(null);
  const self=snapshot.profiles?.fast;
  const peer=self?.contacts.find(c=>c.id===contactId);
  const stop=useCallback(()=>{
    const call=live.current;
    if (!call) return;
    live.current=null;
    clearTimeout(call.timer);
    if (owner===call) {owner=undefined;if (api) releaseNativeVoice(api);}
  },[api]);
  useEffect(()=>{
    let active=true;
    setPins(null);setState(null);setNotice("");
    const close=()=>{stop();setState(null);};
    window.addEventListener("pagehide",close);
    if (profile==="fast" && peer && api?.identity && api.dial && api.listen && api.accept && api.prove && api.verified) {
      void api.identity().then(async pair=>{
        const match=await accountService.verifyVoicePeer(pair.localCert,pair.peerCert);
        if (match.peer.id!==contactId) throw new Error("Для этого контакта требуется другой голосовой маршрут.");
        if (active) setPins(pair);
      }).catch(e=>{if(active)setNotice(describe(e));});
    }
    return ()=>{active=false;window.removeEventListener("pagehide",close);stop();};
  },[api,profile,contactId,snapshot,peer,stop]);

  async function poll(call:Call) {
    if (!api || !pins || live.current!==call) return;
    try {
      const next=await api.status();
      if (live.current!==call) return;
      if (Date.now()-call.lastCheck>3000) {
        const match=await accountService.verifyVoicePeer(pins.localCert,pins.peerCert);
        if (match.peer.id!==contactId) throw new Error("Контакт изменился.");
        call.lastCheck=Date.now();
      }
      if (live.current!==call) return;
      if ((next.phase==="proving" || next.phase==="checking") && next.nonce && next.peerNonce) {
        const expected={...pins,contactId,nonce:next.nonce,peerNonce:next.peerNonce};
        if (next.phase==="proving" && !call.signed) {
          const proof=await accountService.signVoiceProof(expected);
          if (live.current!==call) return;
          await api.prove!(proof);
          call.signed=true;
        }
        if (next.phase==="checking" && !call.checked && next.peerProof) {
          await accountService.verifyVoiceProof(next.peerProof,expected);
          if (live.current!==call) return;
          await api.verified!();
          call.checked=true;
        }
      }
      if (live.current!==call) return;
      setState(next);
      if (next.phase==="error" || next.phase==="idle") {stop();setNotice(next.error ?? "Звонок завершён.");return;}
      call.timer=window.setTimeout(()=>void poll(call),220);
    } catch(e) { if (live.current===call) {stop();setState(null);setNotice(describe(e));} }
  }
  function start(kind:"dial"|"listen") {
    if (!api?.[kind] || !pins || live.current) return;
    if (owner || nativeVoiceReleasing()) {setNotice("Другой звонок ещё открыт.");return;}
    const call:Call={lastCheck:0,signed:false,checked:false};
    owner=live.current=call;
    setNotice("");
    void api[kind]!(pins.localCert,pins.peerCert).then(next=>{
      if(live.current===call) {setState(next);void poll(call);}
    }).catch(e=>{if(live.current===call){stop();setNotice(describe(e));}});
  }
  function control(action:"mute"|"accept") {
    const call=live.current;
    if (!api || !call || (action==="accept" && !call.checked)) return;
    const update=action==="accept" ? api.accept?.() : api.mute(!state?.muted);
    void update?.catch(e=>{if(live.current===call){stop();setState(null);setNotice(describe(e));}});
  }
  if (profile!=="fast") return <p>Голосовая связь доступна в быстром профиле.</p>;
  if (!self || !peer) return null;
  const active=state && state.phase!=="error" && state.phase!=="idle";
  return <section aria-label="Защищённый звонок" data-contact-phase={state?.phase ?? "idle"}>
    {active && <strong role="status">{captions[state.phase]}</strong>}
    {state?.phase==="connected" && <ul className="air-stage air-stage-pair" aria-label="Участники звонка">
      <AirTile person={{id:"local",name:self.displayName+" · Вы",callsign:self.callsign,muted:state.muted}} enabled localSpeaking={state.localSpeaking} localLevel={state.localLevel}/>
      <AirTile person={{id:"remote",name:peer.displayName,callsign:peer.callsign}} enabled localSpeaking={state.remoteSpeaking} localLevel={state.remoteLevel}/>
    </ul>}
    <div className="id-actions">{!active && pins && <>
      <button type="button" data-contact-call="dial" onClick={()=>start("dial")}><Phone size={16}/>Позвонить</button>
      <button type="button" data-contact-call="listen" onClick={()=>start("listen")}><PhoneIncoming size={16}/>Принимать звонок</button></>}
      {state?.phase==="incoming" && <button type="button" data-contact-call="accept" onClick={()=>control("accept")}>Принять звонок</button>}
      {state?.phase==="connected" && <button type="button" data-contact-call="mute" onClick={()=>control("mute")}>
        {state.muted ? <MicOff size={16}/> : <Mic size={16}/>}{state.muted?"Включить микрофон":"Выключить микрофон"}</button>}
      {active && <button type="button" data-contact-call={state.phase==="incoming"?"decline":"leave"} onClick={()=>{stop();setState(null);setNotice("Звонок завершён.");}}><PhoneOff size={16}/>{state.phase==="incoming"?"Отклонить":"Завершить"}</button>}
    </div>{(notice || !api?.dial) && <p role="status">{notice || "Для голосового звонка откройте контакт в клиенте AltNet для Ubuntu."}</p>}
  </section>;
}
