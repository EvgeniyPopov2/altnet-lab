import {useEffect,useLayoutEffect,useMemo,useSyncExternalStore} from "react";
import {Mic,MicOff,PhoneOff,Radio} from "lucide-react";
import {cinemaAir,type HallPolicy} from "../core/rtc/cinemaAir";
import {airRequest} from "../core/rtc/contactAir";
import AirMediaControls from "../components/rtc/AirMediaControls";
import type {Seat} from "../core/communities/audience";

export function HallSignal({roomKey}:{roomKey:string}){
  const api=useSyncExternalStore(cinemaAir.subscribe,cinemaAir.get);
  if(api?.invitation?.cinema===roomKey)return <span> · Приглашение в Эфир</span>;
  if(api?.status.cinema!==roomKey)return null;
  return api.status.state.muted?<span> · Слушаю</span>:<span> · Микрофон включён</span>;
}

export default function CinemaTalk({mini,visible,host,hostDevice,devices,leader,seats,roomKey,agreed,consent}:{
  mini:boolean;visible:boolean;host:string;hostDevice:string;devices:Record<string,string>;leader:boolean;seats:Seat[];
  roomKey:string;agreed:boolean;consent:(on:boolean)=>void
}){
  const api=useSyncExternalStore(cinemaAir.subscribe,cinemaAir.get);
  const own=api?.book.me.id;
  const policy=useMemo<HallPolicy>(()=>{
    const rights:Record<string,number>={[host]:3};
    for(const s of seats)if(s.air&&s.epoch&&s.until>Date.now())rights[s.air]=Number(s.mic)+2*Number(s.camera);
    return {key:roomKey,host,seats:rights};
  },[host,roomKey,seats]);
  const rights=policy.seats;
  const admitted=!!own&&Object.hasOwn(rights,own)&&(leader?own===host:agreed);
  useLayoutEffect(()=>{
    if(admitted)return cinemaAir.bind(policy);
    if(agreed&&own&&!leader)return cinemaAir.expectRoster(roomKey,host);
  },[admitted,policy,agreed,own,leader,roomKey,host]);
  const listening=api?.status.cinema===roomKey;
  const liveMic=listening&&!api?.status.state.muted;
  useEffect(()=>{
    if(mini&&liveMic)void airRequest("airMute").catch(()=>void airRequest("airLeave").catch(()=>{}));
  },[mini,liveMic]);
  if(!api||!own)return <p>Для обсуждения нужен установленный клиент с работающим «Эфиром».</p>;
  const {status,book,busy,act,invitation}=api;
  const active=status.cinema===roomKey&&status.room&&status.host===host;
  const guests=book.contacts.filter(c=>c.member.id!==host&&Object.hasOwn(rights,c.member.id)&&devices[c.member.id]===c.member.device);
  const offered=admitted&&invitation?.cinema===roomKey&&invitation.sender===host&&invitation.members[0]?.id===host&&
    invitation.members[0]?.device===hostDevice&&invitation.members.every(m=>Object.hasOwn(rights,m.id));
  const others=status.state.participants??[];
  const mask=rights[own]??0;
  return <section className="hall-talk" aria-label="Обсуждение">
    <strong><Radio size={16}/> Эфир</strong>
    {active&&admitted&&status.room?<><p>{others.length?"На связи · "+others.map(p=>(p.speaking?"● ":"")+p.name).join(", "):"Ждём участников…"}</p>
      <button disabled={busy||(!(mask&1)&&status.state.muted)} onClick={()=>void act(status.state.muted?"airUnmute":"airMute")}>
        {status.state.muted?<MicOff size={16}/>:<Mic size={16}/>}{status.state.muted?"Включить микрофон":"Выключить микрофон"}</button>
      <button onClick={()=>void act("airLeave")} disabled={busy}><PhoneOff size={16}/> Выйти из Эфира</button>
      {visible&&<AirMediaControls key={status.room} room={status.room} connected={status.state.phase==="connected"} cinema
        canShow={!!(mask&2)} names={Object.fromEntries(others.map(p=>[p.id,p.name]))}/>}
      <small>При скрытии панели камера выключится. Сворачивание плеера также выключит микрофон.</small>
      {!leader&&<small>Микрофон · {mask&1?"разрешён":"запрещён"} / Камера · {mask&2?"разрешена":"запрещена"}</small>}
    </>:status.room?<p>Сначала завершите текущий разговор.</p>:<>
      <p>Для разговора участники получат быстрые карточки друг друга. Вход с выключенными микрофоном и камерой.</p>
      {leader?<><small>{guests.length?"Пригласить · "+guests.slice(0,7).map(c=>c.member.name).join(", "):"Ждём согласия зрителей с доступными быстрыми карточками."}</small>
        <button disabled={busy||!guests.length||!!invitation} onClick={()=>{
          const group=guests.slice(0,7);
          void act("airCreate",{cinema:policy,contacts:group.map(c=>c.member.id),cards:[book.own,...group.map(c=>c.card)]});
        }}>Начать обсуждение · до 8 человек</button></>:<>
        {invitation?.cinema===roomKey&&!offered&&<button disabled={busy} onClick={()=>void act("airDecline",{room:invitation.room})}>Отклонить устаревшее приглашение</button>}
        <button aria-pressed={agreed} onClick={()=>consent(!agreed)}>{agreed?"Отозвать согласие":"Участвовать в Эфире"}</button>
        {invitation&&offered&&admitted?<><p>Состав · {invitation.members.map(m=>m.name).join(", ")}</p>
          <button disabled={busy} onClick={()=>void act("airAccept",{room:invitation.room,members:invitation.members,cinema:policy})}>Войти без микрофона</button>
          <button disabled={busy} onClick={()=>void act("airDecline",{room:invitation.room})}>Отклонить</button></>:agreed&&<small>Ожидаем приглашения ведущего…</small>}
      </>}
    </>}
    {api.error&&<p role="alert">{api.error}</p>}
  </section>;
}
