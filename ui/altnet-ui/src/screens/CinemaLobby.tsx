import {useEffect,useState} from "react";
import {Clapperboard,UsersRound,Play} from "lucide-react";
import {parseSiteRoot} from "../core/sites/siteCid";
import {canRead,hosted,streamFor,active,type Channel} from "../core/communities/rooms";
import {receivedBoard} from "../core/communities/useChannels";
import type {Communities} from "../core/communities/useCommunities";
import type {Community} from "../core/communities/directory";
import {live,type WatchRequest} from "../core/communities/cinema";
import {accountService} from "../core/identity/accountService";
import "./cinema.css";

export default function CinemaLobby({hub,row,channel,watch}:{hub:Communities;row:Community;channel:Channel;watch:(r:WatchRequest)=>void}){
  const [cid,choose]=useState(row.movie?row.cid:"");
  const [error,warn]=useState("");
  const [saved,choices]=useState<{cid:string;title:string}[]>([]);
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
  if(liveFilm&&liveFilm.channel===channel.id){
    if(!admin&&(!letter||!board||board.chat===undefined))return null;
    return <aside className="cinema-lobby" data-cinema-live>
      <UsersRound/><div><strong>Кинозал · {liveFilm.running?"Идёт показ":"На паузе"}</strong>
      <small>{row.person.callsign} · {liveFilm.cid.slice(0,14)}…{liveFilm.cid.slice(-6)}</small>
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
  const recipients=room.members.filter(g=>g.chat!==undefined&&canRead(g.role,channel)&&
    active(owner.contacts.find(p=>p.id===g.id),g)&&streamFor(state,row.tag,g,true)?.epoch===g.epoch);
  return <details className="cinema-start" onToggle={e=>toggle(e.currentTarget.open)}>
    <summary><Clapperboard size={17}/>Кинозал <small>#{channel.name}</small></summary>
    {recipients.length?<form onSubmit={e=>{e.preventDefault();
      try{
        const root=parseSiteRoot(cid.trim().replace(/^ipfs:\/\//,"").replace(/\/$/,"")).toString();
        warn("");watch({...target,cid:root});
      }catch{warn("Укажите CID или ссылку ipfs:// на фильм AltNet.");}
    }}>
      <p>Получателей с автодоставкой · {recipients.length}. Им будут видны CID фильма и позиция просмотра. Зрители подключаются сами.</p>
      {!!saved.length&&<select aria-label="Фильм из медиатеки" value={saved.some(v=>v.cid===cid)?cid:""} onChange={e=>choose(e.target.value)}>
        <option value="">Выбрать из медиатеки</option>{saved.map(c=><option key={c.cid} value={c.cid}>{c.title}</option>)}</select>}
      <input aria-label="CID фильма" autoComplete="off" spellCheck={false} value={cid} maxLength={150} placeholder="ipfs://… или CID фильма" onChange={e=>choose(e.target.value)}/>
      <button className="cm-btn cm-primary" disabled={!cid.trim()}><Play size={15}/>Начать показ</button>
      {error&&<p role="alert">{error}</p>}
    </form>:<p>Для совместного просмотра включите групповой чат с автодоставкой хотя бы одному участнику этого канала и отправьте приглашение.</p>}
  </details>;
}
