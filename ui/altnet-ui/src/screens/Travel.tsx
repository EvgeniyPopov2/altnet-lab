import {useEffect,useMemo,useState} from "react";
import {ArrowRight,Bookmark,CalendarDays,Check,ChevronLeft,ChevronRight,Clapperboard,Compass,
  EyeOff,Headphones,ListMusic,Play,Plus,Radio,Search,ShieldAlert,ShieldCheck,SlidersHorizontal,Sparkles,UsersRound,Video,X} from "lucide-react";
import {MixCards,NetworkSettings,RankedResults,Rating,SearchResults,type OpenSite} from "./Discovery";
import {mixes,publications} from "../core/communities/exploration";
import type {NetworkView} from "../core/communities/catalogue";
import {CommunityCard} from "./Community";
import {JoinLink} from "./GroupManagement";
import MovieCover from "./MovieCover";
import type {MediaTab} from "./MediaShelf";
import {receivedBoard} from "../core/communities/useChannels";
import {topics,type Topic} from "../core/communities/directory";
import {findServer,fits,showtimes,terms,travelIndex,type QueueClip,type Picked,type Showtime} from "../core/communities/travel";
import type {Communities} from "../core/communities/useCommunities";
import type {ReputationEntry} from "../core/identity/reputation";
import {initialInterests,type Change,type Shelf} from "../core/sites/movieShelf";
import {Arrivals,Discussion,SocialScope} from "./Social";
import AltWave from "./AltWave";
import {news} from "../core/communities/subscriptions";
import {Bell} from "lucide-react";
import "./travel.css";

export type TravelControls={download?:(tracks:QueueClip[])=>React.ReactNode;lookup?:{cid:string;done:()=>void};directoryState:{view:NetworkView;warning?:string};data:Shelf;marks:ReputationEntry[];error:string;change:(a:Change)=>void;play:(items:QueueClip[],index:number)=>void};
type Props={onSite?:OpenSite;hub:Communities;media:TravelControls;open:(id:string,channel?:number,agenda?:boolean)=>void;video:(tab?:MediaTab)=>void;profile:()=>void};
const sections=[
  ["mix","Для вас",Sparkles],["news","Новинки",Bell],["servers","Сообщества",UsersRound],["network","Публикации",Search],["music","Музыка",Headphones],
  ["film","Фильмы",Clapperboard],["short","Клипы",Video],["live","Трансляции",Radio]
] as const;
type Tab=typeof sections[number][0];
const names={music:"Музыка",short:"Короткое видео",film:"Фильм или видео"};
function Preferences({data,change}:Pick<TravelControls,"data"|"change">){
  const prefs=data.interests??initialInterests();
  return <section className="tr-preferences" aria-label="Настроить подборку">
    <div><h2>Что вам интересно?</h2>
      <p>Подборка учитывает подписки, ваши серверы, просмотры и сохранённое. Запросы и интересы остаются на устройстве.</p>
    </div>
    <label><input type="checkbox" checked={prefs.personal} onChange={()=>change({op:"personal",value:!prefs.personal})}/>Персональные рекомендации</label>
    {prefs.personal&&<div className="tr-choices">{Object.entries(topics).map(([id,name])=>{
      const topic=id as Topic,selected=prefs.topics.includes(topic);
      return <button key={id} type="button" aria-pressed={selected} onClick={()=>change({op:"topic",topic})}>
        {selected?<Check size={14}/>:<Plus size={14}/>}{name}</button>;
    })}</div>}
    <div className="tr-choices">
      {!!prefs.hidden.length&&<button onClick={()=>change({op:"hide",id:prefs.hidden[0],undo:true})}>Вернуть последнее скрытое · {prefs.hidden.length}</button>}
      <button onClick={()=>change({op:"resetInterests"})}>Сбросить интересы и скрытое</button>
    </div>
    <small>Подписки, историю и отметки доверия сброс не изменит. Предупреждения и блокировки действуют всегда.</small>
  </section>;
}
function Artwork({item}:{item:Picked}){
  return <div className="tr-art" data-kind={item.kind} aria-hidden="true">
    <MovieCover cid={item.clip.cid}/>
    {item.kind==="music"&&<div className="tr-record"><i/></div>}
    {!!item.progress&&<span className="tr-progress" style={{width:100*item.progress+"%"}}/>}
  </div>;
}
function Programme({events,open}:{events:Showtime[];open:Props["open"]}){
  return <div className="tr-events">{events.map(e=>{
    const calendar=e.kind==="event";
    const Icon=calendar?CalendarDays:e.kind==="broadcast"?Radio:Clapperboard;
    return <article className="tr-show" data-tr-show={e.kind} key={[e.row.id,e.kind,e.session].join("/")}>
      <div className="tr-time"><Icon size={17}/>{calendar?new Date(e.start).toLocaleString("ru-RU",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"}):
        e.kind==="cinema"?"Кинозал":"Прямой эфир"}</div>
      <h3 dir="auto">{e.title}</h3>
      <p>{e.row.name} · #{e.channelName}</p>
      {e.detail&&<small dir="auto">{e.detail}</small>}
      <button className="an-text-action" onClick={()=>open(e.row.id,e.channel,calendar)}>
        {calendar?"К мероприятию":e.kind==="cinema"?"В кинозал":"К трансляции"} <ArrowRight size={16}/></button>
    </article>;
  })}</div>;
}

export default function Travel({hub,media,open,video,profile,onSite}:Props){
  const [tab,go]=useState<Tab>("mix"),[query,search]=useState(""),[prefs,settings]=useState(false);
  const [category,choose]=useState(""),[mine,onlyMine]=useState(false),[limit,more]=useState(12),[slide,focus]=useState(0);
  const [clock,tick]=useState(Date.now);
  const {rows,profile:mode}=hub,owner=hub.owner!,state=hub.ready&&!hub.channels.error?hub.channels.state:undefined;
  const {marks,change,play,data,directoryState:{view,warning}}=media;
  const [settingsOpen,showSettings]=useState(false);
  const lookup=media.lookup;
  useEffect(()=>{
    if(!lookup)return;
    go("network");search(lookup.cid);more(12);showSettings(false);settings(false);
    lookup.done();
    document.querySelector("[data-communities]")?.scrollTo({top:0});
  },[lookup]);
  const index=useMemo(()=>travelIndex(owner,rows,data,marks,view.sources),[owner,rows,data,marks,view.sources]);
  const shows=useMemo(()=>showtimes(owner,mode,rows,state,marks,Math.max(clock,Date.now()),data.interests?.hidden),[owner,mode,rows,state,marks,clock,data.interests]);
  const live=shows.some(e=>e.kind!=="event");
  useEffect(()=>{
    if(!shows.length)return;
    const wake=()=>tick(Date.now());
    const timer=window.setTimeout(wake,live?4000:60000);
    document.addEventListener("visibilitychange",wake);
    return ()=>{window.clearTimeout(timer);document.removeEventListener("visibilitychange",wake);};
  },[shows,live]);
  const q=terms(query),mix=tab==="mix",browsing=tab==="servers"||mix,hasQuery=!!q.length;
  const servers=index.servers.filter(({row:r})=>(!mine||r.joined)&&(!category||category===r.topic)&&findServer(r,q)&&
    (!mix||!r.caution||hasQuery));
  const items=index.media.filter(m=>(mix||m.kind===tab)&&fits(q,m.clip.title,m.author,m.tag&&"#"+m.tag,m.topic&&topics[m.topic],m.clip.cid,names[m.kind]));
  const arrivals=news(owner,view.sources,marks,data,q);
  const unread=arrivals.filter(h=>!h.read).length;
  const hits=publications(owner,view.sources,marks,data,q);
  const external=hits.filter(h=>h.network&&h.row&&!mine&&(!category||h.row.topic===category));
  const results=tab==="network"?hits:mix&&hasQuery?hits.filter(h=>!h.clip&&!h.row):[];
  const playlists=tab==="music"&&!hasQuery?mixes(items,data):[];
  const events=shows.filter(e=>fits(q,e.row.name,e.channelName,e.title,e.detail,e.row.person.callsign));
  const selected=slide%Math.max(1,items.length);
  const featured=items[selected];
  const spotlight=!hasQuery&&mix&&featured;
  const saved=new Set(data.saved.map(c=>c.cid));
  function reset(next:Tab){
    go(next);focus(0);more(12);choose("");onlyMine(false);
  }
  function begin(list:Picked[],index=0){
    const kind=list[index].kind;
    video(kind==="music"?"Музыка":kind==="short"?"Клипы":undefined);
    play(list.map(m=>({...m.clip,sourceId:m.source,tag:m.tag,network:m.network,reel:kind==="short"})),index);
  }
  function launch(item:Picked,all=false,random=false){
    const list=all?items.filter(m=>m.kind===item.kind):[item];
    if(random)for(let i=list.length-1;i>0;i--){
      const j=Math.floor(Math.random()*(i+1));[list[i],list[j]]=[list[j],list[i]];
    }
    begin(list,random?0:list.indexOf(item));
  }
  function actions(m:Picked){
    const value=saved.has(m.clip.cid),followed=data.following.includes(m.source);
    return <div className="tr-actions">
      {owner.id!==m.source&&<button type="button" data-tr-follow aria-pressed={followed}
        aria-label={(followed?"Отписаться от канала ":"Подписаться на канал ")+m.author}
        onClick={()=>change({op:"follow",id:m.source,value:!followed})}>{followed?<Check/>:<Plus/>}{followed?"Вы подписаны":"Подписаться"}</button>}
      <button type="button" aria-label={(value?"Убрать из сохранённых ":"Сохранить ")+m.clip.title} aria-pressed={value}
        data-tr-save onClick={()=>change({op:"save",clip:m.clip,value:!value})}>
        <Bookmark fill={value?"currentColor":"none"}/></button>
      <button type="button" aria-label={"Скрыть "+m.clip.title} data-tr-hide onClick={()=>change({op:"hide",id:m.clip.cid})}><EyeOff/></button>
    </div>;
  }
  const visible=items.filter(m=>m!==spotlight).slice(0,mix&&!hasQuery?4:limit);
  return <SocialScope owner={owner} view={view} data={data} change={change} mode={mode} open={onSite} play={m=>launch(m)}><div className="tr-page">
    <div className="tr-tools">
      <label className="an-explore-search"><Search size={18}/><input aria-label="Поиск сообществ и медиа" type="search" autoComplete="off" spellCheck={false}
        maxLength={160} value={query} onChange={e=>{search(e.target.value);more(12);focus(0);}} placeholder="Серверы и публикации"/>
        {query&&<button type="button" aria-label="Очистить поиск" onClick={()=>search("")}><X size={15}/></button>}</label>
      <button className="cm-btn" type="button" aria-label="Настроить подборку" aria-expanded={prefs} onClick={()=>settings(!prefs)}><SlidersHorizontal size={17}/><span>Интересы</span></button>
    </div>
    {prefs&&<Preferences data={data} change={change}/>}
    {media.error&&<p role="alert">{media.error}</p>}
    <nav className="tr-nav ms-doors" aria-label="Подборки">
      {sections.map(([key,title,Icon])=><button type="button" data-tr-tab={key} key={key} aria-pressed={tab===key} onClick={()=>reset(key)}>
        <Icon size={17}/>{title}{key==="news"&&unread>0&&<b className="so-badge">{unread}</b>}{key==="live"&&live&&<i aria-label="Есть активный показ"/>}</button>)}
      <button type="button" onClick={()=>video("Плейлисты")}><ListMusic size={17}/>Плейлисты</button>
    </nav>
    {tab==="news"&&<Arrivals items={arrivals}/>}
    {tab==="network"&&<div className="ds-count">
      <span>{view.links.length?"Издатели в сети · "+view.sources.length:"Только карточки профиля и контактов"}</span>
      <button className="cm-btn" aria-expanded={settingsOpen} onClick={()=>showSettings(!settingsOpen)}>Обмен каталогом</button>
    </div>}
    {tab==="network"&&settingsOpen&&<NetworkSettings owner={owner} mode={mode} marks={marks} view={view} warning={warning}/>}
    {(tab==="network"||!!results.length)&&<RankedResults owner={owner} limit={limit} hits={results} mode={mode} marks={marks} open={onSite} play={m=>launch(m)}/>}
    {tab==="network"&&!results.length&&<p className="tr-info">{hasQuery?"Совпадений нет. Проверьте запрос или обновите каталог.":"Публикации появятся из витрин и подключённых каталогов."}</p>}
    {spotlight&&<section className="tr-hero" data-tr-feature={featured.kind} aria-label="Выбор для вас">
      <Artwork item={featured}/>
      <div className="tr-intro">
        <small><Sparkles size={15}/>{featured.reason}</small>
        <h2 dir="auto">{featured.clip.title}</h2>
        <p><bdi>{featured.author}</bdi> · {names[featured.kind]}</p>
        <button className="tr-play" onClick={()=>launch(featured)}><Play size={16} fill="currentColor"/>{featured.progress?"Продолжить":featured.kind==="music"?"Слушать":"Смотреть"}</button>
        {actions(featured)}
      </div>
      {items.length>1&&<div className="tr-arrows"><button aria-label="Назад в подборке" onClick={()=>focus((selected+items.length-1)%items.length)}><ChevronLeft/></button>
        <span>{selected+1} / {items.length}</span><button aria-label="Вперёд в подборке" onClick={()=>focus(selected+1)}><ChevronRight/></button></div>}
    </section>}
    {(mix||tab==="live")&&!!events.length&&<section><div className="tr-title"><h2>Эфир и афиша</h2>
      {mix&&events.length>3&&<button className="an-text-action" onClick={()=>reset("live")}>Все события · {events.length}</button>}</div>
      <Programme events={events.slice(0,mix?3:limit)} open={open}/>
    </section>}
    {tab==="live"&&<div className="tr-info">
      {!events.length&&<h2>{hasQuery?"Совпадений нет":"Сейчас нет доступных показов"}</h2>}
      <p>{mode==="fast"?"Камеры и экран доступны в установленном клиенте через Yggdrasil.":"В анонимном профиле доступны кинозалы и афиша. Для прямого эфира нужен быстрый профиль."} Для входа откройте нужный канал и подтвердите подключение.</p>
      {hub.channels.error&&<button className="cm-btn" onClick={hub.channels.refresh}>Повторить загрузку каналов</button>}
    </div>}
    {!hasQuery&&(tab==="music"||tab==="short"||tab==="film")&&<AltWave download={media.download} key={tab} owner={owner} sources={view.sources} marks={marks} data={data} kind={tab} change={change}
      play={(tracks,index)=>{video(tab==="music"?"Музыка":tab==="short"?"Клипы":undefined);play(tracks,index);}}/>}
    {!!playlists.length&&<MixCards lists={playlists} data={data} change={change} play={begin}/>}
    {tab==="short"&&!!items.length&&<p className="ds-tip">Листайте вверх и вниз. Откройте клип для непрерывного просмотра.</p>}
    {!!visible.length&&<section><div className="tr-title"><h2>{mix?hasQuery?"Медиа · "+items.length:"Ещё для вас":sections.find(s=>s[0]===tab)?.[1]+" · "+items.length}</h2>
      {tab==="music"&&<div className="tr-choices"><button data-tr-all onClick={()=>launch(items[0],true)}>Слушать всё</button>
        {items.length>1&&<button onClick={()=>launch(items[0],true,true)}>Перемешать</button>}</div>}</div>
      <div className="tr-grid" data-tr-layout={tab}>
        {visible.map(m=><article key={m.clip.cid} className="tr-tile" data-tr-item={m.kind}>
          <button type="button" className="tr-open" data-tr-play={m.clip.cid} onClick={()=>launch(m,tab==="music"||tab==="short")}>
            <Artwork item={m}/><span className="tr-badge">{names[m.kind]}</span>
            <span className="tr-start"><Play fill="currentColor" size={15}/></span>
            <strong dir="auto">{m.clip.title}</strong><small><bdi>{m.author}</bdi> · {m.reason}</small>
          </button>{actions(m)}<Rating cid={m.clip.cid} title={m.clip.title} mode={mode} marks={marks}/><Discussion cid={m.clip.cid}/>
        </article>)}
      </div>
    </section>}
    {!mix&&tab!=="news"&&tab!=="live"&&tab!=="network"&&!browsing&&!items.length&&<section className="tr-info">
      <h2>{hasQuery?"Совпадений нет":"Пока нет публикаций"}</h2><p>Здесь появятся записи из вашей карточки и карточек контактов. В медиатеке можно добавить свою запись или открыть материал по CID.</p>
      <button className="cm-btn" onClick={()=>video(tab==="music"?"Музыка":tab==="short"?"Клипы":undefined)}>Открыть медиатеку</button>
    </section>}
    {browsing&&<section>
      <div className="tr-title"><h2>Сообщества · {servers.length+external.length}</h2>
        <button type="button" className="cm-btn" aria-pressed={mine} onClick={()=>onlyMine(!mine)}>Мои серверы · {rows.filter(c=>c.joined).length}</button></div>
      <div className="an-filters" role="group" aria-label="Категория">
        {Object.entries({"":"Все",...topics}).map(([code,label])=><button type="button" key={code} aria-pressed={code===category} onClick={()=>{choose(code);more(12);}}>{label}</button>)}
      </div>
      <JoinLink hub={hub} server key={hub.scope}/>
      {!!external.length&&<SearchResults hits={external.slice(0,limit)} mode={mode} marks={marks} open={onSite} play={m=>launch(m)}/>}
      {servers.length?<div className="an-directory cm-grid">
        {servers.slice(0,limit).map(({row,reason})=><div className="tr-server" key={row.id+":"+row.person.revision}>
          <header><span>{row.caution?<ShieldAlert size={15}/>:row.trusted?<ShieldCheck size={15}/>:<Compass size={15}/>}{reason}</span><button aria-label={"Скрыть сервер "+row.name} onClick={()=>change({op:"hide",id:row.id})}><EyeOff size={16}/></button></header>
          <Rating cid={row.cid} title={row.name} mode={mode} marks={marks}/>
          <CommunityCard row={row} invitation={receivedBoard(state,row)?.packet} open={open} hub={hub}/>
        </div>)}
      </div>:external.length?null:<div className="an-card cm-empty" role="status"><Compass size={26}/>
        {rows.length?<><h2>Нет доступных сообществ по этим условиям</h2>
          <button className="an-text-action" onClick={()=>{reset("servers");search("");}}>Сбросить фильтры</button></>:
          <><h2>Пока нет объявлений</h2><p>Сообщества появятся при обновлении подписанных карточек контактов.</p>
            <button className="an-text-action" onClick={profile}>Открыть профиль и контакты <ArrowRight size={15}/></button></>}
      </div>}
    </section>}
    {Math.max(results.length,browsing?Math.max(servers.length,external.length):0,tab==="live"?events.length:0,!mix||hasQuery?items.length:0)>limit&&
      <button type="button" className="cm-btn" onClick={()=>more(limit+12)}>Показать ещё</button>}
  </div></SocialScope>;
}
