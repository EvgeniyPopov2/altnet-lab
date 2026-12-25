import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { cinemaAir } from "../../core/rtc/cinemaAir";
import {useMediaEvent} from "../../screens/cinemaSession";
import { AudioLines, Mic, MicOff, PhoneOff, Radio, UserRoundPlus, X } from "lucide-react";
import { accountService } from "../../core/identity/accountService";
import { airRequest, voiceSign, type AirMember, type AirStatus, type LinkCandidate } from "../../core/rtc/contactAir";
import AirMediaControls from "./AirMediaControls";
import FastConnection from "./FastConnection";
import { readRtcAudioConfig } from "../../core/rtc/audio";
import { AirTile } from "./AirStage";
import "./voiceAir.css";
import {autoDeviceSyncEnabled,onAutoDeviceSyncChange} from "../../core/identity/deviceSyncPreferences";
import {deviceSyncMode} from "../../core/security/panelPolicy";
import {beginOwnSyncCall,endOwnSyncCall,pumpOwnFastSync} from "../../core/identity/deviceSyncAuto";

type Book=Omit<Awaited<ReturnType<typeof accountService.airBook>>,"sync"|"versions">;
const describe=(e:unknown)=>e instanceof Error ? e.message : "Не удалось подключиться к Эфиру.";
export default function ContactAirWindow({enabled}:{enabled:boolean}) {
  const account=useSyncExternalStore(accountService.subscribe,accountService.getSnapshot);
  const [book,setBook]=useState<Book>(), [status,setStatus]=useState<AirStatus>();
  const [incoming,setIncoming]=useState<{room:string;members:AirMember[];sender:string;cinema?:string}>();
  const [open,setOpen]=useState(false),[chosen,choose]=useState<string[]>([]);
  const [error,setError]=useState(""),[attempt,retry]=useState(0),[busy,setBusy]=useState(false);
  const [adding,setAdding]=useState(false);
  const [autoDevices,setAutoDevices]=useState(false);
  const [desiredAutoDevices,setDesiredAutoDevices]=useState(autoDeviceSyncEnabled);
  const [claim,setClaim]=useState<{candidate:LinkCandidate;id:string;name:string}>();
  const [joined,setJoined]=useState<{id:string;name:string}>();
  const dialog=useRef<HTMLDialogElement>(null), version=useRef(0), pending=useRef(false);
  const probe=useRef<string[]>([]);
  useEffect(()=>{
    probe.current=open && !incoming && !status?.room && !status?.liveActive ? chosen : [];
  },[open,incoming,status?.room,status?.liveActive,chosen]);
  const [measured,setMeasured]=useState<string[]>([]);
  const api=typeof window!=="undefined" && !!window.altNetVoice?.air;
  useEffect(()=>onAutoDeviceSyncChange(setDesiredAutoDevices),[]);
  useEffect(()=>{
    let active=true;
    if(!status?.room && !status?.liveActive && !pending.current) {
      if(!enabled || !api || account.status!=="unlocked" || !desiredAutoDevices)setAutoDevices(false);
      else void deviceSyncMode().then(mode=>{if(active)setAutoDevices(mode==="ordinary");},()=>{if(active)setAutoDevices(false);});
    }
    return ()=>{active=false;};
  },[enabled,api,account.status,desiredAutoDevices,status?.room,status?.liveActive,busy]);
  useEffect(()=>{if(api) void accountService.initialize();},[api]);
  useEffect(()=>{
    function show(event:Event) {
      const id=(event as CustomEvent<string>).detail;
      if (!status?.room) choose(id ? [id] : []);
      setOpen(true);
    }
    window.addEventListener("altnet-open-contact-air",show);
    return ()=>window.removeEventListener("altnet-open-contact-air",show);
  },[status?.room]);
  useEffect(()=>{
    const token=++version.current;
    let alive=true, timer:number|undefined, seen="", awaiting="", waitUntil=0, checkedClaim="";
    pending.current=false; setClaim(undefined); setBusy(false); setAdding(false); setBook(undefined); setStatus(undefined); setIncoming(undefined); setError("");
    if (!enabled || !api || account.status!=="unlocked") {setOpen(false);setJoined(undefined);return;}
    async function poll() {
      let failed=false;
      try {
        if(pending.current) return;
        const selection=document.hidden ? [] : probe.current;
        const data=await airRequest<AirStatus>("airPoll",{probe:selection});
        if(!alive || pending.current)return;
        setMeasured(selection);
        setStatus(data);
        // The inbox is durable. A failed or unsupported operation is retried
        // on a later poll without interrupting an active call.
        void accountService.receiveFastReputation().catch(()=>{});
        if(autoDevices)void pumpOwnFastSync(!!(data.room||data.liveActive));
        if(data.links?.request && data.links.request.card!==checkedClaim) {
          const candidate=data.links.request;
          checkedClaim=candidate.card;
          try {
            const person=await accountService.inspectLink(candidate);
            if(alive)setClaim({candidate,id:person.id,name:person.callsign});
          } catch {if(alive)setClaim(undefined);}
        } else if(!data.links?.request && checkedClaim){checkedClaim="";setClaim(undefined);}
        if(!alive)return;
        if(data.links?.ready && !data.room) {
          try { await accountService.acceptLink(data.links.ready); }
          catch(e) {if(alive)setError(describe(e));}
        }
        if(!alive)return;
        if(data.links?.joined && !data.room) {
          const person=accountService.getSnapshot().profiles?.fast.contacts.find(p=>p.id===data.links?.joined);
          if(person)setJoined({id:person.id,name:person.callsign});
        }
        if(data.invite && data.invite.room!==seen) {
          const invite=data.invite;
          try {
            const members=await accountService.checkAirInvite(invite);
            if(!alive)return;
            const policy=cinemaAir.policy();
            // The voice offer can beat the next signed roster to this device.
            if(invite.cinema&&(cinemaAir.waitingFor(invite.cinema,invite.sender)||
                (policy?.key===invite.cinema&&policy.host===invite.sender&&
                  members.some(m=>!Object.hasOwn(policy.seats,m.id))))){
              if(awaiting!==invite.room){awaiting=invite.room;waitUntil=Date.now()+8000;}
              if(Date.now()<waitUntil)return;
            }
            if(invite.cinema&&(policy?.key!==invite.cinema||policy.host!==invite.sender||
                members.some(m=>!Object.hasOwn(policy.seats,m.id))))throw Error("Этот зал недоступен.");
            setIncoming({room:invite.room,members,sender:invite.sender,cinema:invite.cinema});setOpen(!invite.cinema);
            await airRequest("airPresented",{offer:invite.room}).catch(()=>{});
          } catch(e) {
            if(!alive)return;
            await airRequest("airDecline",{room:invite.room});setError(describe(e));
          }
          seen=invite.room;
        } else if(!data.invite) {if(seen && !data.room)setOpen(false);setIncoming(undefined);seen="";}
        if(data.update && !data.invite && !pending.current) {
          pending.current=true;setBusy(true);
          const {sender,device,card,hash}=data.update;
          try {
            const decision=await accountService.applyFastUpdate(sender,device,card,!!(data.room||data.liveActive));
            if(alive)await airRequest("airSkipUpdate",{device,hash,defer:decision==="defer"});
          }
          catch {if(alive)await airRequest("airSkipUpdate",{device,hash});}
          finally {if(alive){pending.current=false;setBusy(false);}}
        }
      } catch(e) {if(alive) {failed=true;setError(describe(e));setStatus(undefined);setIncoming(undefined);setBook(undefined);timer=window.setTimeout(()=>retry(v=>v+1),5000);return;}}
      finally {if(alive && !failed) timer=window.setTimeout(()=>void poll(),document.hidden?2000:700);}
    }
    const updateNoise=()=>{void airRequest("airNoise",{preset:readRtcAudioConfig("fast").preset}).catch(e=>{if(alive)setError(describe(e));});};
    void (async()=>{
      try {
        const next=await accountService.airBook(autoDevices);
        if(!alive)return;
        const {me,own,sync,versions,contacts}=next;
        const {available}=await airRequest<{available:string[]}>("airEnable",{me,own,sync,versions,noise:readRtcAudioConfig("fast").preset,contacts:contacts.map(c=>c.member)});
        if(alive) {window.addEventListener("altnet-rtc-audio-fast",updateNoise);setBook({me,own,contacts:contacts.filter(c=>available.includes(c.member.id))});void poll();}
      } catch(e) {if(alive){setError(describe(e));timer=window.setTimeout(()=>retry(v=>v+1),6000);}}
    })();
    return ()=>{alive=false;window.removeEventListener("altnet-rtc-audio-fast",updateNoise);version.current=token+1;window.clearTimeout(timer);void airRequest("airClose").catch(()=>{});};
  },[enabled,api,account.status,account.airRevision,attempt,autoDevices]);
  useEffect(()=>{if(open && dialog.current && !dialog.current.open)dialog.current.showModal();},[open]);
  async function act(op:string,arg:unknown={}, joinedContact?:{id:string;name:string}) {
    if(pending.current)return;
    const starting=op==="airCreate" || op==="airAccept" || op==="airAdd";
    if(starting && !beginOwnSyncCall()){setError("Сохраняются изменения устройств. Повторите вызов через несколько секунд.");return;}
    const generation=version.current;
    pending.current=true;setBusy(true);setError("");
    try {
      const data=await airRequest<AirStatus>(op,arg);
      if(generation!==version.current)return;
      setStatus(data);
      if(!data.invite)setIncoming(undefined);
      if(op==="airNetworkJoin")setJoined(joinedContact);
      if(op==="airAdd")setAdding(false);
      if(op==="airLeave" || (op==="airDecline" && !data.room))setOpen(false);
    } catch(e) {if(generation===version.current)setError(describe(e));}
    finally {if(starting)endOwnSyncCall();if(generation===version.current){pending.current=false;setBusy(false);}}
  }
  const control=useMediaEvent((op:string,arg?:unknown)=>act(op,arg));
  useEffect(()=>{
    cinemaAir.publish(enabled&&book&&status?{book,status,invitation:incoming,busy,error,act:control}:undefined);
  },[enabled,book,status,incoming,busy,error,control]);
  useEffect(()=>()=>cinemaAir.publish(),[]);
  function dismiss(){
    if(adding)setAdding(false);
    else if(status?.room)void act("airLeave");
    else if(incoming)void act("airDecline",{room:incoming.room});
    else setOpen(false);
  }
  if(!enabled || !api || account.status!=="unlocked"||status?.cinema||incoming?.cinema)return null;
  if(!open) {
    if(claim || status?.links?.waiting || status?.links?.ready) {
      const cancel=()=>void act("airLinkCancel",{side:claim?"host":"guest"});
      return <aside className="air-missed" data-link-state={claim?"request":"waiting"} aria-live="polite">
        <strong><Radio size={16}/>{claim?"Запрос на вход в вашу сеть":"Вход в сеть"}</strong>
        <p>{claim?claim.name+" просит подтвердить вход. Сверьте с ним код.":status?.links?.ready?"Проверяем профиль пригласившего…":"Передайте код пригласившему и дождитесь подтверждения. Оба клиента должны быть в сети."}</p>
        <b data-link-code="">{claim?.candidate.code??status?.links?.waiting}</b>
        {status?.links?.transportError && <p role="status">Локальная служба быстрого профиля недоступна. Повторяем подключение.</p>}
        {status?.links?.entryRoute==="tor" && <p>{status.links.entryConnected ? "Входной пир Yggdrasil подтвердил соединение через Tor." : "Подключаемся к пиру Yggdrasil через Tor."}</p>}
        <div className="id-actions">{claim && <button data-link-approve="" disabled={busy} onClick={async()=>{
          if(pending.current)return;
          pending.current=true;setBusy(true);
          try {await airRequest("airLinkApprove",{pin:claim.candidate.pin,owner:claim.id});await accountService.acceptLink(claim.candidate);}
          catch(e){setError(describe(e));}finally{pending.current=false;setBusy(false);}
        }}>Подтвердить участника</button>}
        <button disabled={busy} onClick={cancel}>Отменить</button></div>{error && <p role="alert">{error}</p>}
      </aside>;
    }
    const notices=status?.missed??[];
    const network=status?.networkInvites?.find(invite=>account.profiles?.fast.contacts.some(c=>c.id===invite.sender));
    if(network) {
      const name=account.profiles!.fast.contacts.find(c=>c.id===network.sender)!.callsign;
      return <aside className="air-missed" data-network-offer={network.sender} aria-label="Приглашение в сеть AltNet">
        <strong><Radio size={16}/>Приглашение в сеть AltNet</strong>
        <p>{name} приглашает вас в свою сеть. При входе быстрый профиль сохранит ключ её каталога.</p>
        <details><summary>Ключ издателя каталога</summary><code className="network-issuer">{network.issuer}</code></details>
        <div className="id-actions"><button disabled={busy} data-network-join="" onClick={()=>void act("airNetworkJoin",{offer:network.id},{id:network.sender,name})}>Войти в сеть</button>
          <button disabled={busy} data-network-decline="" onClick={()=>void act("airNetworkDecline",{offer:network.id})}>Отклонить</button></div>
        {error && <p role="alert">{error}</p>}
      </aside>;
    }
    if(joined && account.profiles?.fast.contacts.some(c=>c.id===joined.id))return <aside className="air-missed" data-network-joined="" aria-label="Вход в сеть завершён">
      <strong><Radio size={16}/>Вы вошли в сеть</strong><p>Вас пригласил контакт «{joined.name}».</p>
      {status?.links?.entryRoute==="tor" && !status.links.entryConnected && <p role="status">Ожидаем соединения через Tor. После подключения можно будет позвонить.</p>}
      <div className="id-actions"><button data-network-call="" disabled={busy || !!status?.room || (status?.links?.entryRoute==="tor" && !status.links.entryConnected) || !book?.contacts.some(c=>c.member.id===joined.id)} onClick={()=>{
        const peer=book?.contacts.find(c=>c.member.id===joined.id);
        if(!book || !peer)return;
        if(status?.links?.joined)void airRequest("airLinkCancel",{side:"guest"}).catch(()=>{});
        choose([joined.id]);setOpen(true);setJoined(undefined);
        void act("airCreate",{contacts:[joined.id],cards:[book.own,peer.card]});
      }}>Позвонить в «Эфир»</button>
        <button onClick={()=>{if(status?.links?.joined)void act("airLinkCancel",{side:"guest"});setJoined(undefined);}}>Закрыть</button></div>
    </aside>;
    if(!notices.length)return null;
    return <aside className="air-missed" aria-label="Пропущенные приглашения" data-air-missed="">
      <strong><Radio size={16}/> Пропущенные приглашения в Эфир</strong>
      <ul>{notices.map(n=><li key={n.offer}><span>{account.profiles?.fast.contacts.find(c=>c.id===n.sender)?.callsign} · <time dateTime={new Date(n.at*1000).toISOString()}>{new Date(n.at*1000).toLocaleString("ru-RU",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"})}</time></span>
        <button disabled={busy} aria-label="Отметить прочитанным" data-air-read="" onClick={()=>void act("airReadMissed",{offer:n.offer})}><X size={15}/></button></li>)}</ul>
      {error && <p role="alert">{error}</p>}
    </aside>;
  }
  const me=book?.me, state=status?.state, room=!!status?.room;
  const participants=state?.participants??[];
  const speaking=[...(state?.localSpeaking && !state.muted && me?[me.name]:[]),...participants.filter(p=>p.speaking).map(p=>p.name)];
  const selected=book?.contacts.filter(c=>chosen.includes(c.member.id))??[];
  const existing=status?.roster.filter(id=>id!==me?.id).map(id=>book?.contacts.find(c=>c.member.id===id)).filter(c=>!!c)??[];
  const canAdd=room && me?.id===status.host && existing.length<7 && existing.every(c=>status.delivery[c.member.id]==="accepted");
  const sender=incoming?.members.find(m=>m.id===incoming.sender)?.name;
  return <dialog ref={dialog} className="air-dialog" data-air-contacts="" data-contact-air-phase={incoming?"invited":room && !adding?state?.phase:"choose"}
    aria-labelledby="contact-air-title" onCancel={e=>{e.preventDefault();dismiss();}}>
    <header className="air-head"><span><Radio size={17}/>Быстрый профиль{status?.links?.entryRoute==="tor" && " · Вход в Yggdrasil через Tor"}</span><button aria-label="Закрыть Эфир" disabled={busy} onClick={dismiss}><X size={18}/></button></header>
    <div className="air-sheet"><div className="air-title"><h2 id="contact-air-title">Эфир</h2></div>
    {status?.links?.entryRoute!=="tor" && <FastConnection peers={status?.links?.peers} recommendations={status?.links?.recommendations}
      disabled={busy || !!room || !!incoming} changeExchange={recommendations=>void act("airLinkRoute",{recommendations})}
      survey={measured===chosen ? status?.survey : null} selected={room || incoming ? 0 : selected.length}
      waiting={room && state?.phase==="waiting" && Object.values(status.delivery).includes("accepted")}/>}
    {status?.links?.mixedAccess && <button className="id-link" type="button" disabled={busy || !!room} onClick={()=>void act("airLinkRoute",{enable:status.links?.mixedAccess==="blocked"})}>{status.links.mixedAccess==="blocked"?"Разрешить вход в Yggdrasil через Tor для сохранённых точек":"Отключить вход в Yggdrasil через Tor"}</button>}
    {incoming ? <>
      <h3>{sender} {room ? "предлагает добавить участников" : "приглашает в Эфир"}</h3>
      <p>Участники: {incoming.members.map(m=>m.name).join(", ")}.</p>
      <footer className="air-foot"><button data-air-action="accept" disabled={busy} onClick={()=>void act("airAccept",{room:incoming.room,members:incoming.members})}><Mic size={16}/>{room?"Подтвердить состав":"Принять и войти"}</button>
        <button data-air-action="decline" disabled={busy} onClick={()=>void act("airDecline",{room:incoming.room})}>Отклонить</button></footer>
    </> : room && me && state && !adding ? <>
      <div className="air-status"><span role="status"><AudioLines size={18}/>{speaking.length?(speaking.length===1?"Говорит ":"Говорят ")+speaking.join(", "):participants.length?"На связи":"Ждём участников"}</span></div>
      <ul className="air-stage air-stage-room" aria-label="Участники эфира">
        <AirTile person={{id:"local",name:me.name+" · Вы",callsign:voiceSign(me.id),muted:state.muted}} enabled localSpeaking={state.localSpeaking} localLevel={state.localLevel}/>
        {participants.map(p=><AirTile key={p.id} person={{id:p.id,name:p.name,callsign:voiceSign(p.id)}} enabled localSpeaking={p.speaking} localLevel={p.level}/>)}
      </ul>
      {Object.entries(status.delivery).filter(([id])=>!participants.some(p=>p.id===id)).map(([id,v])=><p key={id}>
        {book?.contacts.find(c=>c.member.id===id)?.member.name} · {v==="sending"?"Отправляем приглашение":v==="delivered"?"Приглашение доставлено":v==="accepted"?"Приглашение принято":v==="declined"?"Приглашение отклонено":v==="queued"?"Участник недоступен · приглашение в очереди":"Участник недоступен"}</p>)}
      {status.room && <AirMediaControls key={status.room} room={status.room} connected={state.phase==="connected"} names={Object.fromEntries(participants.map(p=>[p.id,p.name]))}/>}
      {state.error && <p role="alert">{state.error}</p>}
      {canAdd && book && book.contacts.some(c=>!status.roster.includes(c.member.id)) && <button className="id-link" data-air-action="more" onClick={()=>{choose([]);setAdding(true);}}><UserRoundPlus size={15}/>Добавить из контактов</button>}
      <footer className="air-foot"><button disabled={busy} onClick={()=>void act(state.muted?"airUnmute":"airMute")}>{state.muted?<MicOff size={16}/>:<Mic size={16}/>} {state.muted?"Включить микрофон":"Выключить микрофон"}</button>
        <button className="air-end" data-air-action="leave" disabled={busy} onClick={()=>void act("airLeave")}><PhoneOff size={16}/>Выйти</button></footer>
    </> : <>
      <h3>Пригласить из контактов</h3>
      <div className="id-contact-list">{account.profiles?.fast.contacts.filter(c=>!adding || !status?.roster.includes(c.id)).map(c=>{
        const ready=!!book?.contacts.some(v=>v.member.id===c.id);
        return <label className="air-choice" key={c.id}><input type="checkbox" data-air-contact={c.id} disabled={!ready || (!chosen.includes(c.id) && chosen.length+(adding?existing.length:0)>=7)} checked={chosen.includes(c.id)}
          onChange={e=>choose(prev=>e.target.checked?[...prev,c.id]:prev.filter(v=>v!==c.id))}/><span><b>{c.callsign}</b><small>{ready?c.displayName:"Ожидаем обновления карточки от контакта"}</small></span></label>;
      })}</div>
      <p>{account.profiles?.fast.contacts.length ? "Участники получат быстрые карточки друг друга. Микрофон приглашённого включится после принятия." : "Добавьте проверенный контакт в быстром профиле."}</p>
      <footer className="air-foot"><button data-air-action="create" disabled={busy || !book || !selected.length} onClick={()=>{
        const guests=adding?[...existing,...selected]:selected;
        void act(adding?"airAdd":"airCreate",{contacts:guests.map(c=>c.member.id),cards:[book!.own,...guests.map(c=>c.card)]});
      }}><UserRoundPlus size={16}/>Пригласить в Эфир</button></footer>
    </>}
    {error && <p role="alert">{error} {!room && !book && <button onClick={()=>retry(v=>v+1)}>Повторить</button>}</p>}
    </div></dialog>;
}
