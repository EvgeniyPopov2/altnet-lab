import {createPortal} from "react-dom";
import {useEffect,useRef,useState} from "react";
import {LockKeyhole,Mic,Video,UsersRound,X} from "lucide-react";
import {accountService,type RoomDispatch} from "../core/identity/accountService";
import {boardFrom,hosted,streamFor} from "../core/communities/rooms";
import {emptyPresence,reactions,winning,type Audience,type Presence} from "../core/communities/audience";
import type {Watching,WatchRequest} from "../core/communities/cinema";
import type {Communities} from "../core/communities/useCommunities";
import {useMediaEvent} from "./cinemaSession";
import CinemaTalk,{HallSignal} from "./CinemaTalk";

export default function CinemaAudience({overlay,room,hub,audience:h,mini,nextShow}:{
  overlay:HTMLDivElement|null;room:Watching;hub:Communities;audience:Audience;mini:boolean;nextShow:(r:WatchRequest)=>void
}){
  const [open,show]=useState(false),[error,warn]=useState(""),[approval,prepare]=useState<RoomDispatch>();
  const [busy,wait]=useState(false);
  const [now,tick]=useState(Date.now);
  const {tag,session,guest}=room;
  const {profile,owner,channels}=hub;
  const root=hub.rows.find(r=>r.id===room.server)?.person;
  const peer=root&&guest?{id:root.id,device:guest.device}:undefined;
  const state=channels.state;
  const epoch=guest?.epoch??0;
  const ticket=state&&peer?boardFrom(state,tag,peer)?.seq:undefined;
  const ready=!guest||!!(state&&peer&&streamFor(state,tag,peer,false)?.epoch===epoch);
  const seat=h.seats.find(s=>s.epoch===epoch);
  const [mine,change]=useState<Presence>(()=>({...emptyPresence,vote:seat?.vote??-1}));
  const current=useRef(mine);
  const send=useMediaEvent(async(patch:Partial<Presence>,leaving=false)=>{
    if(!owner||!ready||(!guest&&leaving))return;
    if(!leaving)warn("");
    const presence={...current.current,...patch};
    if(!leaving){current.current=presence;change(presence);}
    try{
      await accountService.rooms(profile,owner.id,peer?
        {op:"audience",session,peer,tag,presence}:
        {op:"edit",tag,edit:{op:"attend",session,presence}});
    }catch{if(!leaving)warn("Не удалось обновить участие. Проверьте подключение к каналу.");}
  });
  const enable=useMediaEvent(async()=>{
    if(!owner||!peer)return;
    try{
      const data=await accountService.rooms(profile,owner.id,{op:"prepare",tag,peer,connect:true});
      prepare(()=>data.prepared);
    }catch{warn("Для участия подтвердите доступ к каналу.");}
  });
  useEffect(()=>{
    const clock=window.setInterval(()=>tick(Date.now()),3000);
    return ()=>window.clearInterval(clock);
  },[]);
  useEffect(()=>{
    if(guest&&!ready&&!busy)void enable();
  },[guest,ready,ticket,enable,busy]);
  useEffect(()=>{
    if(!guest||!ready)return;
    const join=window.setTimeout(()=>void send({here:true}),100);
    const pulse=window.setInterval(()=>void send({here:true}),25000);
    return ()=>{clearTimeout(join);clearInterval(pulse);void send({here:false,air:false},true);};
  },[guest,ready,enable,send]);
  if(!owner||!root||!state)return null;
  const local=hosted(state,tag);
  const devices=Object.fromEntries(local.members.map(g=>[g.id,g.device]));
  const seats=h.seats.filter(s=>!s.epoch||s.until>now).sort((a,b)=>a.epoch-b.epoch);
  const winner=winning(h);
  const allow=(who:number,mic:boolean,camera:boolean)=>{
    void accountService.rooms(profile,owner.id,{op:"edit",tag,edit:{op:"allow",session,epoch:who,mic,camera}})
      .catch(()=>warn("Права не изменены. Обновите список зрителей."));
  };
  return <>
    {overlay&&createPortal(seats.filter(s=>s.emote>=0&&now-s.when<20000).sort((a,b)=>a.when-b.when).slice(-8).map((s,i)=>
      <span key={s.epoch+"-"+s.when} style={{left:(9+i*11)+"%"}}>{reactions[s.emote]}<small>{s.name}</small></span>),overlay)}
    <div className="hall-dock" hidden={mini}>
      {!open&&<button className="hall-show" data-hall-open onClick={()=>show(true)}><UsersRound size={17}/>{seats.length} · Зал{!ready?" · Войти":""}{profile==="fast"&&<HallSignal roomKey={tag+":"+session}/>}</button>}
      <aside className="hall-panel" hidden={!open} aria-label="Участники кинозала">
        <header>{h.closed?<LockKeyhole size={17}/>:<UsersRound size={17}/>}<b>{h.closed?"Закрытый":"Открытый"} зал · {seats.length}</b>
          <button aria-label="Скрыть зал" onClick={()=>show(false)}><X size={16}/></button></header>
        {!ready&&<><p>Чтобы ваш позывной появился в зале, подтвердите обмен с ведущим. Видеть фильм можно и без участия.</p>
          <button disabled={busy} data-hall-confirm onClick={()=>{
            if(!approval){void enable();return;}
            wait(true);warn("");
            void approval.send().catch(()=>{warn("Повторите подтверждение для текущего канала.");}).finally(()=>wait(false));
          }}>{approval?"Подтвердить участие":"Подготовить вход"}</button></>}
        <div className="hall-react">{reactions.map((r,i)=><button key={r} data-react={i} disabled={!ready} onClick={()=>{
          const when=Date.now();
          if(when-current.current.when>=1000)void send({emote:i,when});
        }}>{r}</button>)}</div>
        <ul>{seats.map(s=><li data-hall-seat key={s.epoch}><span><bdi>{s.name}</bdi>
          {!s.epoch&&<small>Ведущий</small>}{s.epoch===epoch&&<small>Вы</small>}</span>
          {s.epoch>0&&profile==="fast"&&(!guest&&!h.closed?<><button aria-pressed={s.mic} aria-label={"Микрофон · "+s.name}
            onClick={()=>allow(s.epoch,!s.mic,s.camera)}><Mic size={16}/></button>
            <button aria-pressed={s.camera} aria-label={"Камера · "+s.name} onClick={()=>allow(s.epoch,s.mic,!s.camera)}><Video size={16}/></button></>:
            <>{s.mic&&<Mic size={15}/>}{s.camera&&<Video size={15}/>}</>)}
        </li>)}</ul>
        {!guest&&!h.closed&&profile==="fast"&&<small>Подсветка означает разрешение. Включить устройство может только его владелец.</small>}
        {h.choices.length>0&&<section className="hall-votes"><strong>Что смотрим дальше?</strong>
          {h.choices.map((c,i)=><button key={c.cid} disabled={!ready} title={c.cid} aria-pressed={mine.vote===i}
            data-vote={i} onClick={()=>void send({vote:mine.vote===i?-1:i})}>
            <span>{c.title}</span><b>{h.counts[i]}</b></button>)}
          <small>{winner?"Лидирует «"+winner.title+"»":h.counts.some(Boolean)?"Ничья · голосование продолжается":"У каждого один голос. Выбор можно изменить."}</small>
          {!guest&&winner&&<button onClick={()=>nextShow({server:room.server,tag,scope:room.scope,channel:room.channel,cid:winner.cid,
            party:{closed:h.closed,invited:(h.invited??[]).filter(n=>local.members.some(g=>g.epoch===n)),choices:[]}})}>Завершить показ и начать следующий</button>}
        </section>}
        {error&&<p role="alert">{error}</p>}
        {profile==="fast"&&ready?<CinemaTalk mini={mini} visible={open&&!mini} host={root.id} hostDevice={guest?.device??owner.deviceId}
          devices={devices} leader={!guest} seats={seats} roomKey={tag+":"+session} agreed={mine.air}
          consent={air=>void send({air})}/>:profile==="anon"&&<small>Групповой «Эфир» доступен в быстром профиле. Кинозал остаётся в Tor.</small>}
      </aside>
    </div>
  </>;
}
