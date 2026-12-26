import {useEffect,useState} from "react";
import {Clapperboard,UsersRound,Play} from "lucide-react";
import {parseSiteRoot} from "../core/sites/siteCid";
import ScreeningPlans from "./ScreeningPlans";
import {jointFilms} from "../core/communities/jointFilms";
import {visible,type ServerChange,type ServerRequest} from "../core/communities/server";
import {hosted,streamFor,active,type Channel} from "../core/communities/rooms";
import {receivedBoard} from "../core/communities/useChannels";
import type {Communities} from "../core/communities/useCommunities";
import type {Community} from "../core/communities/directory";
import {live,type WatchRequest} from "../core/communities/cinema";
import {accountService} from "../core/identity/accountService";
import "./cinema.css";
import LiveStudio from "./LiveStudio";

type Props={hub:Communities;row:Community;channel:Channel;watch:(r:WatchRequest)=>void;
  save:(change:ServerChange,done?:()=>void)=>void;send:(channel:number,r:ServerRequest)=>void;
  connect?:()=>void;now:number;pending:number[];busy:boolean;connected:boolean};
export default function CinemaLobby({hub,row,channel,watch,save,send,busy,connected,pending,now,connect}:Props){
  const [cid,choose]=useState(row.movie?row.cid:"");
  const [error,warn]=useState("");
  const [library,choices]=useState<{cid:string;title:string}[]>([]);
  const [closed,restrict]=useState(false);
  const [invite,select]=useState<number[]>([]);
  const [poll,options]=useState<{title:string;cid:string}[]>([]);
  const [expanded,toggle]=useState(false);
  const [planned,plan]=useState(false);
  const [name,title]=useState("");
  const [filmName,rename]=useState("");
  const [start,time]=useState("");
  const [duration,minutes]=useState(120);
  const {owner,profile,scope}=hub,state=hub.channels.state;
  const room=state&&hosted(state,row.tag),letter=receivedBoard(state,row);
  const board=letter?.packet.kind==="board"?letter.packet:undefined;
  const admin=row.mine&&owner?.primary;
  const film=admin?room?.cinema:board?.cinema;
  const liveFilm=film&&live(film,now)?film:undefined;
  const ownerId=owner?.id;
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
  const shared=expanded&&admin&&room?jointFilms(room.posts,channel.id).flatMap(l=>l.items.map(i=>i.film)).slice(0,40):[];
  const saved=[...new Map([...shared,...library].map(f=>[f.cid,f])).values()];
  const recipients=room?.members.filter(g=>g.chat!==undefined&&visible(room,g,channel)&&
    active(owner.contacts.find(p=>p.id===g.id),g)&&streamFor(state,row.tag,g,true)?.epoch===g.epoch)??[];
  const studio=profile==="fast"&&window.altNetVoice?.air&&
    <LiveStudio key={scope+row.tag+(liveFilm?.session??"setup")} owner={owner} tag={row.tag} channel={channel}
      leader={!!admin} host={row.person} device={letter?.device} members={recipients} film={liveFilm}/>;
  const plans=<ScreeningPlans host={admin?room?.server:undefined} portal={admin?undefined:board?.portal} channel={channel.id}
    busy={busy} connected={connected} now={now} connect={connect} pending={pending} occupied={!!liveFilm}
    request={request=>admin?save({type:"event",channel:channel.id,request}):send(channel.id,request)}
    start={(cid,planned)=>watch({...target,cid,planned})}/>;
  if(liveFilm&&liveFilm.channel===channel.id){
    if(liveFilm.broadcast)return <>{(admin||board?.chat!==undefined)&&studio}{plans}</>;
    if(!admin&&(!letter||!board||board.chat===undefined))return null;
    const session=(admin?room?.server?.events:board?.portal?.events)?.find(e=>e.programme?.started===liveFilm.session);
    const chosen=session?.programme?.films.find(f=>f.cid===liveFilm.cid);
    return <><aside className="cinema-lobby" data-cinema-live>
      <UsersRound/><div><strong>Кинозал · {liveFilm.running?"Идёт показ":"На паузе"}</strong>
      {chosen&&<div data-show-selected><bdi>{session!.title}</bdi> · <bdi>{chosen.title}</bdi></div>}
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
    </aside>{plans}</>;
  }
  if(!admin||!room||liveFilm)return plans;
  return <>{plans}{studio}<details className="cinema-start" onToggle={e=>toggle(e.currentTarget.open)}>
    <summary><Clapperboard size={17}/>Кинозал <small>#{channel.name}</small></summary>
    {recipients.length?<form onSubmit={e=>{e.preventDefault();
      try{
        const root=parseSiteRoot(cid.trim().replace(/^ipfs:\/\//,"").replace(/\/$/,"")).toString();
        const invited=planned||closed?invite.filter(n=>recipients.some(g=>g.epoch===n)):[];
        if((planned||closed)&&(!invited.length||invited.length>32||invited.length!==invite.length))return warn("Выберите от одного до 32 зрителей.");
        const choices=poll.map(item=>({title:item.title.trim(),cid:parseSiteRoot(item.cid.trim().replace(/^ipfs:\/\//,"").replace(/\/$/,"")).toString()}));
        if(choices.some(c=>!c.title)||new Set([root,...choices.map(c=>c.cid)]).size!==choices.length+1)
          return warn("Укажите названия и разные фильмы для голосования.");
        if(planned){
          const when=new Date(start).getTime();
          if(!name.trim()||!filmName.trim())return warn("Назовите сеанс и первый фильм.");
          if(!Number.isFinite(when)||when<=Date.now()||when>Date.now()+366*86400000)
            return warn("Выберите будущее время в пределах года.");
          warn("");
          save({type:"plan",channel:channel.id,event:{kind:1,title:name.trim(),start:when,duration,detail:"По приглашению"},
            invited,films:[{title:filmName.trim(),cid:root},...choices]},()=>{
            plan(false);select([]);options([]);time("");title("");rename("");choose("");restrict(true);
          });
          return;
        }
        warn("");watch({...target,cid:root,party:{closed,invited,choices}});
      }catch{warn("Укажите CID или ссылку ipfs:// на фильм AltNet.");}
    }}>
      <div className="hall-options">
        <div className="hall-modes">
          <button type="button" className="cm-btn" aria-pressed={!planned} onClick={()=>{plan(false);warn("");if(poll.length===1)options([...poll,{title:"",cid:""}]);}}>Сейчас</button>
          <button type="button" className="cm-btn" aria-pressed={planned} onClick={()=>{plan(true);warn("");if(!filmName)rename(saved.find(v=>v.cid===cid)?.title.slice(0,54)??"");}}>По расписанию</button>
        </div>
        {planned?<div className="show-setup">
          <label>Название сеанса<input required maxLength={64} value={name} onChange={e=>title(e.target.value)} placeholder="Кино с друзьями"/></label>
          <label>Начало по местному времени<input required type="datetime-local" value={start} onChange={e=>time(e.target.value)}/></label>
          <label>Длительность, мин<input required type="number" min={5} max={1440} value={duration||""} onChange={e=>minutes(Number(e.target.value))}/></label>
        </div>:<div className="hall-modes">{["Открытый","Закрытый"].map((name,i)=><button type="button" className="cm-btn" key={name}
          aria-pressed={closed===!!i} onClick={()=>restrict(!!i)}>{name}</button>)}</div>}
        <p>{planned?"Пригласите друзей из канала. Чтобы добавить друга, сначала выдайте ему доступ с автодоставкой.":closed?"Только по приглашению. Каждый сам управляет микрофоном и камерой.":"Доступен участникам канала с автодоставкой. Микрофон и камеру разрешает ведущий отдельно."}</p>
        {(planned||closed)&&recipients.map(g=><label key={g.epoch}><input type="checkbox" checked={invite.includes(g.epoch)}
          onChange={e=>select(e.target.checked?[...invite,g.epoch]:invite.filter(n=>n!==g.epoch))}/> {owner.contacts.find(p=>p.id===g.id)?.callsign}</label>)}
        <p>Приглашённые увидят CID и позицию. Передача звука и видео включается вручную.</p>
      </div>
      {!!saved.length&&<select aria-label="Фильм из медиатеки" value={saved.some(v=>v.cid===cid)?cid:""} onChange={e=>{
        choose(e.target.value);rename(saved.find(v=>v.cid===e.target.value)?.title.slice(0,54)??"");
      }}>
        <option value="">Выбрать из медиатеки или подборок канала</option>{saved.map(c=><option key={c.cid} value={c.cid}>{c.title}</option>)}</select>}
      {planned&&<input aria-label="Название первого фильма" required maxLength={54} placeholder="Название первого фильма" value={filmName} onChange={e=>rename(e.target.value)}/>}
      <input aria-label="CID фильма" autoComplete="off" spellCheck={false} value={cid} maxLength={150} placeholder="ipfs://… или CID фильма" onChange={e=>choose(e.target.value)}/>
      <div className="hall-options">
        <label><input type="checkbox" checked={!!poll.length} onChange={e=>options(e.target.checked?(planned?[{title:"",cid:""}]:[{title:"",cid:""},{title:"",cid:""}]):[])}/> {planned?"Выбрать фильм голосованием":"Голосование за следующий фильм"}</label>
        {poll.map((item,i)=><div className="hall-choice" key={i}>
          <input required aria-label={"Название варианта "+(i+1)} placeholder={"Фильм "+(i+1)} maxLength={54} value={item.title}
            onChange={e=>options(poll.map((x,j)=>j===i?{...x,title:e.target.value}:x))}/>
          <input required aria-label={"CID варианта "+(i+1)} placeholder="ipfs://…" maxLength={150} value={item.cid} spellCheck={false}
            onChange={e=>options(poll.map((x,j)=>j===i?{...x,cid:e.target.value}:x))}/>
          {!!saved.length&&<select aria-label={"Вариант из медиатеки "+(i+1)} value="" onChange={e=>{
            const choice=saved.find(v=>v.cid===e.target.value);
            if(choice)options(poll.map((x,j)=>i===j?{cid:choice.cid,title:choice.title.slice(0,54)}:x));
          }}><option value="">Из медиатеки</option>{saved.map(c=><option key={c.cid} value={c.cid}>{c.title}</option>)}</select>}
        </div>)}
        {!!poll.length&&poll.length<4&&<button type="button" className="cm-btn" onClick={()=>options([...poll,{title:"",cid:""}])}>+ Вариант</button>}
        {poll.length>(planned?1:2)&&<button type="button" className="cm-btn" onClick={()=>options(poll.slice(0,-1))}>Убрать последний</button>}
      </div>
      <button className="cm-btn cm-primary" disabled={busy||!cid.trim()}><Play size={15}/>{planned?"Разослать приглашения":"Начать показ"}</button>
      {error&&<p role="alert">{error}</p>}
    </form>:<p>Для совместного просмотра включите групповой чат с автодоставкой хотя бы одному участнику этого канала и отправьте приглашение.</p>}
  </details></>;
}
