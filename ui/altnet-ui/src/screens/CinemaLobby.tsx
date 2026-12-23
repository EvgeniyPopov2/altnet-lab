import {useEffect,useState} from "react";
import {Clapperboard,UsersRound,Play} from "lucide-react";
import {parseSiteRoot} from "../core/sites/siteCid";
import {visible} from "../core/communities/server";
import {hosted,streamFor,active,type Channel} from "../core/communities/rooms";
import {receivedBoard} from "../core/communities/useChannels";
import type {Communities} from "../core/communities/useCommunities";
import type {Community} from "../core/communities/directory";
import {live,type WatchRequest} from "../core/communities/cinema";
import {accountService} from "../core/identity/accountService";
import "./cinema.css";
import LiveStudio from "./LiveStudio";

export default function CinemaLobby({hub,row,channel,watch}:{hub:Communities;row:Community;channel:Channel;watch:(r:WatchRequest)=>void}){
  const [cid,choose]=useState(row.movie?row.cid:"");
  const [error,warn]=useState("");
  const [saved,choices]=useState<{cid:string;title:string}[]>([]);
  const [closed,restrict]=useState(false);
  const [invite,select]=useState<number[]>([]);
  const [poll,options]=useState<{title:string;cid:string}[]>([]);
  const [expanded,toggle]=useState(false);
  const [now,tick]=useState(()=>Date.now());
  const {owner,profile,scope}=hub,state=hub.channels.state;
  const room=state&&hosted(state,row.tag),letter=receivedBoard(state,row);
  const board=letter?.packet.kind==="board"?letter.packet:undefined;
  const admin=row.mine&&owner?.primary;
  const film=admin?room?.cinema:board?.cinema;
  const liveFilm=film&&live(film,now)?film:undefined;
  const ownerId=owner?.id;
  useEffect(()=>{
    if(!film)return;
    const t=window.setInterval(()=>tick(Date.now()),3000);
    return ()=>window.clearInterval(t);
  },[film]);
  useEffect(()=>{
    if(!admin||!expanded||!ownerId)return;
    let valid=true;
    void accountService.movieShelf(profile,ownerId).then(s=>{
      if(valid)choices(Array.from(new Map([...s.saved,...s.history,...(s.playlists??[]).flatMap(p=>p.items)]
        .filter(c=>c.kind!=="music").map(c=>[c.cid,c])).values()).slice(0,40));
    }).catch(()=>{});
    return ()=>{valid=false;};
  },[expanded,profile,ownerId,admin]);
  if(!state||!owner||!row.joined)return null;
  const target={scope,server:row.id,tag:row.tag,channel:channel.id};
  const recipients=room?.members.filter(g=>g.chat!==undefined&&visible(room,g,channel)&&
    active(owner.contacts.find(p=>p.id===g.id),g)&&streamFor(state,row.tag,g,true)?.epoch===g.epoch)??[];
  const studio=profile==="fast"&&window.altNetVoice?.air&&
    <LiveStudio key={scope+row.tag+(liveFilm?.session??"setup")} owner={owner} tag={row.tag} channel={channel}
      leader={!!admin} host={row.person} device={letter?.device} members={recipients} film={liveFilm}/>;
  if(liveFilm&&liveFilm.channel===channel.id){
    if(liveFilm.broadcast)return admin||board?.chat!==undefined?studio:null;
    if(!admin&&(!letter||!board||board.chat===undefined))return null;
    return <aside className="cinema-lobby" data-cinema-live>
      <UsersRound/><div><strong>Кинозал · {liveFilm.running?"Идёт показ":"На паузе"}</strong>
      <small>{row.person.callsign} · {liveFilm.cid.slice(0,14)}…{liveFilm.cid.slice(-6)}</small>
      {liveFilm.audience&&<small>{liveFilm.audience.closed?"По приглашению":"Все участники канала"} · В зале видны позывные и реакции.</small>}
      <details><summary>О фильме и подключении</summary><code>{liveFilm.cid}</code>
        <p>При входе плеер запросит фильм через {profile==="fast"?"Yggdrasil":"Tor"}. Показом управляет владелец канала. Можно поставить на паузу у себя или выйти.</p></details>
      </div>
      <button className="cm-btn cm-primary" data-cinema-join onClick={()=>watch({...target,cid:liveFilm.cid,
        ...(admin?{resume:liveFilm.session}:{guest:{session:liveFilm.session,epoch:board!.epoch,device:letter!.device}})})}>
        <Play size={16}/>{admin?"К показу":"Смотреть вместе"}</button>
      {admin&&<button className="cm-btn" onClick={()=>void accountService.rooms(profile,owner.id,
        {op:"edit",tag:row.tag,edit:{op:"finish",session:liveFilm.session}}).catch(()=>warn("Проверьте доступ к каналу."))}>Завершить</button>}
      {error&&<p role="alert">{error}</p>}
    </aside>;
  }
  if(!admin||!room||liveFilm)return null;
  return <>{studio}<details className="cinema-start" onToggle={e=>toggle(e.currentTarget.open)}>
    <summary><Clapperboard size={17}/>Кинозал <small>#{channel.name}</small></summary>
    {recipients.length?<form onSubmit={e=>{e.preventDefault();
      try{
        const root=parseSiteRoot(cid.trim().replace(/^ipfs:\/\//,"").replace(/\/$/,"")).toString();
        const invited=closed?invite.filter(n=>recipients.some(g=>g.epoch===n)):[];
        if(closed&&(!invited.length||invited.length>32))return warn("Выберите от одного до 32 зрителей.");
        const choices=poll.map(item=>({title:item.title.trim(),cid:parseSiteRoot(item.cid.trim().replace(/^ipfs:\/\//,"").replace(/\/$/,"")).toString()}));
        if(choices.some(c=>!c.title)||new Set([root,...choices.map(c=>c.cid)]).size!==choices.length+1)
          return warn("Укажите названия и разные фильмы для голосования.");
        warn("");watch({...target,cid:root,party:{closed,invited,choices}});
      }catch{warn("Укажите CID или ссылку ipfs:// на фильм AltNet.");}
    }}>
      <div className="hall-options">
        <div className="hall-modes">{["Открытый","Закрытый"].map((name,i)=><button type="button" className="cm-btn" key={name}
          aria-pressed={closed===!!i} onClick={()=>restrict(!!i)}>{name}</button>)}</div>
        <p>{closed?"Только по приглашению. Каждый сам управляет микрофоном и камерой.":"Доступен участникам канала с автодоставкой. Микрофон и камеру разрешает ведущий отдельно."}</p>
        {closed&&recipients.map(g=><label key={g.epoch}><input type="checkbox" checked={invite.includes(g.epoch)}
          onChange={e=>select(e.target.checked?[...invite,g.epoch]:invite.filter(n=>n!==g.epoch))}/> {owner.contacts.find(p=>p.id===g.id)?.callsign}</label>)}
        <p>Приглашённые увидят CID и позицию. Передача звука и видео включается вручную.</p>
      </div>
      {!!saved.length&&<select aria-label="Фильм из медиатеки" value={saved.some(v=>v.cid===cid)?cid:""} onChange={e=>choose(e.target.value)}>
        <option value="">Выбрать из медиатеки</option>{saved.map(c=><option key={c.cid} value={c.cid}>{c.title}</option>)}</select>}
      <input aria-label="CID фильма" autoComplete="off" spellCheck={false} value={cid} maxLength={150} placeholder="ipfs://… или CID фильма" onChange={e=>choose(e.target.value)}/>
      <div className="hall-options">
        <label><input type="checkbox" checked={!!poll.length} onChange={e=>options(e.target.checked?[{title:"",cid:""},{title:"",cid:""}]:[])}/> Голосование за следующий фильм</label>
        {poll.map((item,i)=><div className="hall-choice" key={i}>
          <input required aria-label={"Название варианта "+(i+1)} placeholder={"Фильм "+(i+1)} maxLength={54} value={item.title}
            onChange={e=>options(poll.map((x,j)=>j===i?{...x,title:e.target.value}:x))}/>
          <input required aria-label={"CID варианта "+(i+1)} placeholder="ipfs://…" maxLength={150} value={item.cid} spellCheck={false}
            onChange={e=>options(poll.map((x,j)=>j===i?{...x,cid:e.target.value}:x))}/>
          {!!saved.length&&<select aria-label={"Вариант из медиатеки "+(i+1)} value="" onChange={e=>{
            const choice=saved.find(v=>v.cid===e.target.value);
            if(choice)options(poll.map((x,j)=>i===j?{...choice,title:choice.title.slice(0,54)}:x));
          }}><option value="">Из медиатеки</option>{saved.map(c=><option key={c.cid} value={c.cid}>{c.title}</option>)}</select>}
        </div>)}
        {!!poll.length&&poll.length<4&&<button type="button" className="cm-btn" onClick={()=>options([...poll,{title:"",cid:""}])}>+ Вариант</button>}
        {poll.length>2&&<button type="button" className="cm-btn" onClick={()=>options(poll.slice(0,-1))}>Убрать последний</button>}
      </div>
      <button className="cm-btn cm-primary" disabled={!cid.trim()}><Play size={15}/>Начать показ</button>
      {error&&<p role="alert">{error}</p>}
    </form>:<p>Для совместного просмотра включите групповой чат с автодоставкой хотя бы одному участнику этого канала и отправьте приглашение.</p>}
  </details></>;
}
