import {episodeAlerts} from "../core/sites/filmJournal";
import {BellRing,Clock3} from "lucide-react";
import {useReplica} from "../components/identity/useReplica";
import {captureCinema} from "../core/identity/deviceCinema";
import {useWaveBuffer} from "./useWaveBuffer";
import {useOfflineMusic} from "./useOfflineMusic";
import {DownloadMusic,OfflineMusic} from "./OfflineMusic";
import {playOfflineVideo} from "../core/sites/offlineVideo";
import {SocialScope,Discussion} from "./Social";
import {releaseAt,videoCatalogue,seriesTitle,episodeName} from "../core/communities/videoCatalogue";
import type {FrameChoice} from "../core/communities/videoFrames";
import {MyVideos,PublishVideo,VideoPoster} from "./VideoPublisher";
import {showtimes} from "../core/communities/travel";
import {VideoCatalogue} from "./VideoCatalogue";
import {OfflineVideo} from "./OfflineVideo";
import {playOffline} from "../core/sites/offlineMusic";
import {albumCover} from "../core/communities/waveList";
import AltWave from "./AltWave";
import WaveShare from "./WaveShare";
import {genres,videoGenres} from "../core/communities/waveList";
import LocalMusic from "./LocalMusic";
import {useHints} from "../components/FirstSteps";
import {AddTrack,Collection,type MediaTab} from "./MediaShelf";
import {currentCinema,useMediaEvent} from "./cinemaSession";
import CinemaPlayer,{type Playing} from "./CinemaPlayer";
import type {Communities} from "../core/communities/useCommunities";
import type {WatchRequest,Watching} from "../core/communities/cinema";
import {live,position} from "../core/communities/cinema";
import {hosted} from "../core/communities/rooms";
import {parseSiteRoot} from "../core/sites/siteCid";
import {useEffect,useLayoutEffect,useMemo,useRef,useState,useSyncExternalStore} from "react";
import {ArrowLeft,Bookmark,Check,ChevronRight,Clapperboard,Copy,History,Link2,Play,Plus,Search,ShieldCheck,Trash2,X} from "lucide-react";
import {accountService,type ContactPreview,type Profile,type ProfileView} from "../core/identity/accountService";
import {readAnnouncement} from "../core/communities/directory";
import {defaultSign} from "../core/identity/profileShowcase";
import {channelClips,movieTitle,recommendations,resumeAt,videoSelection,type Change,type Clip,type Listing,type Shelf} from "../core/sites/movieShelf";
import {watchMovie} from "../core/sites/movieLibrary";
import {workspaceRecords} from "../core/nativeWorkspaceRecords";
import {ProfileMark} from "../components/identity/ProfileCard";
import ReputationControl from "../components/identity/ReputationControl";
import MovieLibrary from "../components/MovieLibrary";
import MovieCover from "./MovieCover";
import type {ServerItem} from "./Servers";
import "./videoHub.css";

import {playable,type QueueClip} from "../core/communities/travel";
import {news,station} from "../core/communities/subscriptions";
import {useDiscovery} from "../core/communities/useDiscovery";
import type {TravelControls} from "./Travel";
type Props={music?:boolean;travel?:(controls:TravelControls)=>React.ReactNode;visible?:boolean;hub?:Communities;request?:WatchRequest;consume?:()=>void;profile:Profile; servers:ServerItem[]; initialTag:string;initialTab?:MediaTab; back:(id:string,channel?:number)=>void; openProfile:()=>void};
const musicTabs=["Музыка","Офлайн","Плейлисты","Каналы","Сохранённые","История"] as const;
const tabs=["Для вас","Коллекции","Вместе","Календарь","Новые серии","Премьеры","Жанры","Фильмы","Сериалы","Клипы","Офлайн","Плейлисты","Подписки","Каналы","Мои выпуски","Посмотреть позже","Сохранённые","История"] as const;
type Tab=typeof tabs[number]|typeof musicTabs[number];
function time(t:number){
  const n=Math.floor(t);
  return [Math.floor(n/3600)||null,Math.floor(n/60)%60,n%60].filter(v=>v!==null)
    .map((v,i)=>String(v).padStart(i?2:1,"0")).join(":");
}

// В кадре только оболочка плеера AltNet. Название и разметка из CAR сюда не попадают.


function Studio({profile,open,onFrames}:{profile:Profile;open:(cid:string)=>void;onFrames:(cid:string,frames:FrameChoice[])=>void}){
  const [available,setAvailable]=useState<number>();
  const [error,setError]=useState(false);
  const [refresh,check]=useState(0);
  const api=workspaceRecords();
  useEffect(()=>{
    if(!api?.linuxSites)return;
    let live=true;
    api.batch(profile==="anon"?"tor-replica-settings":"replica-settings",[{op:"status",key:""}]).then(([state])=>{
      const space=(state as {additional:number}).additional;
      if(!Number.isFinite(space)||space<0)throw Error();
      if(live){setAvailable(space);setError(false);}
    }).catch(()=>{if(live)setError(true);});
    return ()=>{live=false;};
  },[api,profile,refresh]);
  if(!api?.linuxSites)return <p>Подготовка музыки и видео доступна в клиенте AltNet для Ubuntu.</p>;
  return <div className="tor-copies">
    {error?<p role="alert">Хранилище недоступно. <button onClick={()=>check(x=>x+1)}>Повторить</button></p>:
      available===undefined?<p role="status">Проверяем свободное место…</p>:
      <MovieLibrary profile={profile} onFrames={onFrames} available={available} refresh={()=>check(x=>x+1)} onPublished={plan=>open(plan.root)}/>}
  </div>;
}

function Share({owner,profile,clip,servers,initialTag}:{owner:ProfileView;profile:Profile;clip:Clip;servers:ServerItem[];initialTag:string}){
  const [tag,choose]=useState(initialTag);
  const [note,setNote]=useState("");
  const [busy,wait]=useState(false);
  const style=owner.showcase??{...defaultSign(owner.id),bio:"",items:[]};
  const [genre,setGenre]=useState("");
  const [series,enable]=useState(false),[name,rename]=useState(""),[season,setSeason]=useState("1"),[number,setNumber]=useState("1");
  const title=series&&seriesTitle(name,Number(season),Number(number),clip.title);
  const item=videoSelection(title?{...clip,title}:clip,tag,genre);
  const parsed=episodeName(item.title.replace(/^▶ (?:#[a-z0-9-]+ )?(?:▸ )?(?:\[#[a-z]+\] )?/,""));
  const valid=!series||!!title&&parsed?.name===name.trim()&&parsed.season===Number(season)&&parsed.number===Number(number);
  const current=style.items.find(row=>row.cid===clip.cid);
  async function submit(remove:boolean){
    if(!remove&&!valid)return;
    wait(true);setNote("");
    try{
      const latest=accountService.getSnapshot().profiles?.[profile];
      if(latest?.id!==owner.id || latest.revision!==owner.revision)throw Error();
      const others=style.items.filter(row=>row.cid!==clip.cid);
      await accountService.rename(profile,{name:owner.displayName,callsign:owner.callsign,
        showcase:{...style,items:remove?others:[item,...others]}});
      setNote(remove?"Убрано из новой версии карточки.":"Обновлено в подписанной карточке.");
    }catch{setNote("Не удалось обновить карточку. Проверьте профиль и повторите.");}
    finally{wait(false);}
  }
  return <details className="vh-share">
    <summary>Витрина профиля · {style.items.length}/3</summary>
    {!owner.primary?<p>Менять карточку можно на основном устройстве.</p>:
      current && readAnnouncement(current)?<p>Это объявление сообщества. Измените его в разделе «Серверы».</p>:
      !current && style.items.length>=3?<p>Все три места заняты. Уберите один материал в профиле.</p>:<>
      <label>Метка сообщества <select value={tag} onChange={e=>choose(e.target.value)}>
        <option value="">Без метки</option>{servers.map(s=><option key={s.id} value={s.community?.tag??s.id}>{s.community?s.title:"Пример · "+s.title}</option>)}
      </select></label>
      <label>Жанр записи <select value={genre} onChange={e=>setGenre(e.target.value)}>
        <option value="">Не указан</option>{Object.entries(clip.kind==="music"?genres:videoGenres).map(([id,title])=><option key={id} value={id}>{title}</option>)}
      </select></label>
      {clip.kind!=="music"&&<>
        <label><input type="checkbox" checked={series} onChange={e=>enable(e.target.checked)}/> Серия сериала</label>
        {series&&<div className="vc-episode">
          <label>Сериал<input value={name} maxLength={32} onChange={e=>rename(e.target.value)}/></label>
          <label>Сезон<input type="number" min={1} max={99} value={season} onChange={e=>setSeason(e.target.value)}/></label>
          <label>Серия<input type="number" min={1} max={999} value={number} onChange={e=>setNumber(e.target.value)}/></label>
        </div>}
        {!valid&&<p>Проверьте номера и сократите название сериала, чтобы в карточке осталось место для названия серии.</p>}
      </>}
      <p>Получатели полной карточки увидят знак, описание и подборку, включая название, метку и CID ролика. У них могут остаться копии.</p>
      <b dir="auto">{item.title}</b>
      <div className="vh-row">
        {current?.title!==item.title && <button className="vh-action" disabled={busy||!valid} onClick={()=>void submit(false)}>{current?"Заменить название в карточке":"Добавить в открытую карточку"}</button>}
        {current && <button className="vh-action" disabled={busy} onClick={()=>void submit(true)}>Убрать из карточки</button>}
      </div>
    </>}
    {note&&<p role="status">{note}</p>}
  </details>;
}

export default function VideoHub(props:Props){
  const state=useSyncExternalStore(accountService.subscribe,accountService.getSnapshot);
  const owner=state.profiles?.[props.profile];
  const surface=useRef<HTMLElement>(null),travel=!!props.travel;
  useLayoutEffect(()=>{if(surface.current)surface.current.scrollTop=0;},[travel,props.visible]);
  if(!owner || state.status!=="unlocked")return <div className="vh-page"><div className="vh-welcome">
    <MovieCover cid="bafyreialtnetvideocatalog"/><div><h1>{props.music?"Музыка":"Видео"}</h1>
    <p>{props.music?"Откройте профиль, чтобы слушать треки и собирать плейлисты.":"Откройте профиль, чтобы смотреть подборки контактов и сохранять ролики."}</p>
    <button className="vh-action vh-primary" onClick={props.openProfile}>Открыть профиль <ChevronRight size={16}/></button></div>
  </div></div>;
  return <main ref={surface} className="h-full min-h-0" style={props.visible===false&&!props.travel?{display:"none"}:undefined}>
    <Catalog key={props.profile+owner.id} {...props} owner={owner}/>
  </main>;
}

function Catalog({profile,owner,servers,initialTag,initialTab:destination,music,back,hub,visible=true,request,consume,travel}:Props&{owner:ProfileView}){
  const [covers,keep]=useState<Map<string,FrameChoice[]>>(()=>new Map());
  function rememberFrames(cid:string,frames:FrameChoice[]){
    keep(old=>{
      const next=new Map(old);
      next.delete(cid);
      if(frames.length)next.set(cid,frames);
      if(next.size>6)next.delete(next.keys().next().value!);
      return next;
    });
  }
  const [storedShelf,setShelf]=useState<Shelf>();
  const replica=useReplica(profile);
  const journal=profile==="fast"&&!replica.error?replica.data?.personalJournal:undefined;
  const localShelf=useMemo(()=>storedShelf&&journal?{...storedShelf,...journal}:storedShelf,[storedShelf,journal]);
  const remote=profile==="fast"&&!replica.error&&replica.data?.videoSync?replica.data:undefined;
  const shelf=useMemo(()=>{
    if(!localShelf||!remote||music)return localShelf;
    const history=localShelf.history.filter(h=>!remote.replaced.includes(h.cid));
    const order=new Map(remote.cueOrder.map((cid,i)=>[cid,i]));
    const merged=[...remote.remote,...history].sort((a,b)=>(order.get(a.cid)??Infinity)-(order.get(b.cid)??Infinity));
    return {...localShelf,history:merged.slice(0,80)};
  },[localShelf,remote,music]);
  const [retry,refreshShelf]=useState(0);
  const [error,fail]=useState("");
  const hints=useHints();
  const [localSlot,setLocalSlot]=useState<HTMLDivElement|null>(null);
  const initialTab=music?"Музыка":destination==="Музыка"?undefined:destination;
  const [catalogVisit,revisit]=useState(0);
  const [tab,setTab]=useState<Tab>(initialTab??"Для вас");
  const [queue,setQueue]=useState<{items:QueueClip[];index:number}>();
  const [repeat,loop]=useState(false);
  const [fade,setFade]=useState(1.5);
  const [sound,setSound]=useState({volume:1,muted:false});
  const [query,search]=useState("");
  const [tag,filter]=useState(initialTag);
  const [channel,select]=useState("");
  const [address,setAddress]=useState("");
  const [panel,setPanel]=useState<"link"|"studio">();
  const [playing,play]=useState<Playing&{tag:string}>();
  const [mini,fold]=useState(false);
  const [loading,load]=useState(false);
  const [copied,copy]=useState<CopyStatus>();
  const [limit,more]=useState(24);
  const pending=useRef<AbortController|null>(null);
  const top=useRef<HTMLDivElement>(null);
  const account=useSyncExternalStore(accountService.subscribe,accountService.getSnapshot);
  const marks=useMemo(()=>account.reputation?.[profile]??[],[account.reputation,profile]);
  const network=profile==="anon"?"Tor":"Yggdrasil";
  const server=servers.find(s=>s.id===tag);
  const movieTag=server?.community?.tag??tag;
  const unavailable=tag.includes(":")&&!server;
  const directoryState=useDiscovery(profile,owner);
  const sources=useMemo(()=>{
    const {channel,sources}=directoryState.view;
    return channel&&!music&&!travel?[channel,...sources]:sources;
  },[directoryState.view,music,travel]);
  const catalog=useMemo(()=>!music&&!travel&&shelf?videoCatalogue(owner,shelf,marks,sources):undefined,[music,travel,owner,shelf,marks,sources]);
  const [clock,tick]=useState(()=>Date.now());
  const now=Math.max(clock,Date.now());
  const premieres=catalog?.videos.map(releaseAt).filter(at=>at>now)??[];
  const shows=hub?.ready&&!hub.channels.error&&tab==="Календарь"?
    showtimes(owner,profile,hub.rows,hub.channels.state,marks,now,shelf?.interests?.hidden).filter(s=>s.invitation):[];
  const nextDate=Math.min(...premieres,...shows.map(s=>s.start+s.invitation!.duration*60000));
  useEffect(()=>{
    if(!Number.isFinite(nextDate))return;
    const timer=setTimeout(()=>tick(Date.now()),Math.max(1,Math.min(nextDate-Date.now(),86400000)));
    return ()=>clearTimeout(timer);
  },[nextDate,clock]);
  const channels=[owner,...owner.contacts];
  const person=channels.find(c=>c.id===channel);
  useEffect(()=>{
    let live=true;
    void accountService.movieShelf(profile,owner.id).then(result=>{if(live)setShelf(result);},
      ()=>{if(live)fail("Не удалось открыть список. Данные сохранены без изменений.");});
    return ()=>{live=false;pending.current?.abort();};
  },[profile,owner.id,retry]);
  function change(action:Change){
    const message="Изменения списка не сохранены. Проверьте профиль и свободное место.";
    return accountService.movieShelf(profile,owner.id,action).then(result=>{
      setShelf(result);
      if(remote&&(action.op==="forget"||action.op==="watch"&&action.clip.kind==="film")){
        void accountService.deviceSpace(profile,(s,by)=>{
          if(by!==owner.deviceId)throw Error();
          captureCinema(s,by,action);
        }).catch(()=>fail("Позиция сохранена только здесь. Проверьте обмен в настройках устройств."));
      }
      fail(prev=>prev===message?"":prev);
      return true;
    },()=>{fail(message);return false;});
  }
  const record=useMediaEvent((items:{author:string;cid:string}[])=>change({op:"arrival",items}));
  useEffect(()=>{
    if(!shelf?.following.length||directoryState.warning)return;
    const entries=news(owner,sources,marks,shelf);
    if(entries.some(h=>h.at===Number.MAX_SAFE_INTEGER))record(entries.map(h=>({author:h.source,cid:h.cid})));
  },[shelf,owner,sources,marks,record,directoryState.warning]);
  const enter=useMediaEvent(()=>{
    if(!visible)return;
    setTab(initialTab??"Для вас");select("");filter(initialTag);search("");more(24);setPanel(undefined);
  });
  useLayoutEffect(()=>{enter();},[initialTab,initialTag,visible,enter]);
  const latest=useMediaEvent((r:WatchRequest)=>currentCinema(hub,r));
  const ask=useMediaEvent((r:WatchRequest)=>{
    consume?.();
    if(!visible||!hub||r.scope!==hub.scope)return;
    if(playing?.room&&playing.room.session===(r.guest?.session??r.resume)&&playing.room.server===r.server){
      fold(false);return;
    }
    void open(r.cid,undefined,r);
  });
  useEffect(()=>{if(request&&shelf)ask(request);},[request,shelf,ask]);
  const recheck=useMediaEvent((clip:QueueClip)=>playable(clip,owner,marks,shelf,sources));
  const recent=useRef<string[]>([]),skipped=useRef<string[]>([]),misses=useRef<string[]>([]);
  const active=queue?.items[queue.index];
  const upcoming=queue?.items[queue.index+1];
  function eligible(c:QueueClip){
    if(!playable(c,owner,marks,shelf,sources))return false;
    const followed=shelf?.following.includes(c.sourceId??"");
    const saved=shelf?.saved.some(s=>s.cid===c.cid);
    switch(c.wave?.mode){
      case "following":return !!followed;
      case "saved":return !!saved;
      case "discover":return !followed&&!saved;
      default:return true;
    }
  }
  const coverFor=(cid:string)=>albumCover(cid,shelf?.playlists,sources.filter(s=>
    !marks.some(m=>m.id===s.id&&m.mark!=="trusted")&&s.issued>Date.now()-259200000));
  const library=useOfflineMusic(profile,owner.id,coverFor,recheck,playing?.musicStream);
  const download=(tracks:QueueClip[])=>workspaceRecords()?.linuxSites?<DownloadMusic library={library} tracks={tracks}/>:null;
  const buffer=useWaveBuffer(profile,upcoming&&library.has(upcoming.cid)?undefined:upcoming,eligible);
  const retryWave=useMediaEvent((clip:QueueClip)=>{
    if(!clip.wave||!shelf||!pending.current||pending.current.signal.aborted)return;
    const failed=misses.current=[...misses.current,clip.cid];
    const pool=failed.length>=3?[]:station(owner,sources,marks,shelf,recent.current,clip.wave,skipped.current,failed);
    if(!pool.length){stop("Нет доступных записей AltWave. Проверьте сеть или выберите другой канал.");return;}
    playList(pool,0,true);
  });
  const blocked=!!playing&&!playable(queue?.items[queue.index]??playing,owner,marks,shelf,sources);
  const deny=useMediaEvent(()=>stop("Запись скрыта или больше недоступна."));
  useEffect(()=>{if(blocked)deny();},[blocked,deny]);
  function release(r:Watching){
    if(!r.guest&&!alreadyFinished(hub,r))void accountService.rooms(profile,owner.id,{op:"edit",tag:r.tag,edit:{op:"finish",session:r.session}})
      .catch(()=>fail("Не удалось отправить завершение. У зрителей показ остановится по истечении времени."));
  }
  function stop(message=""){
    if(playing?.room){if(alreadyFinished(hub,playing.room))message="";else release(playing.room);}
    buffer.clear();pending.current?.abort();pending.current=null;
    setQueue(undefined);load(false);play(undefined);copy(undefined);fail(message);
  }
  function show(next:Tab,id="",serverTag=""){
    revisit(n=>n+1);setTab(next);select(id);filter(serverTag);search("");more(24);setPanel(undefined);
    top.current?.scrollIntoView({block:"start"});
  }
  function playList(items:QueueClip[],index:number,keep=false){
    const c=items[index];
    if(!c||!playable(c,owner,marks,shelf,sources)){
      fail("Материал недоступен или отмечен как нежелательный.");return;
    }
    if(!keep){recent.current=[];skipped.current=[];misses.current=[];}
    void open(c.cid,{items,index},undefined,keep);
  }
  async function open(address:string,next?:{items:QueueClip[];index:number},r?:WatchRequest,keep=false){
    const api=workspaceRecords();
    const offline=!r&&(next?.items[next.index]?.offline||library.has(address.trim().replace(/^ipfs:\/\//,"").replace(/\/$/,"")));
    if(!offline&&(!api||api.linuxSites===false)){fail("Сетевое воспроизведение доступно в клиенте AltNet для Ubuntu. Для местных записей откройте «Музыка» → «С устройства».");return;}
    let cid;
    try{cid=parseSiteRoot(address.trim().replace(/^ipfs:\/\//,"").replace(/\/$/,"")).toString();}
    catch{fail("Нужна ссылка ipfs:// или CID публикации AltNet.");return;}
    if(marks.some(m=>m.id===cid&&m.mark==="blocked")){fail("Запись отмечена как нежелательная.");return;}
    const join=r?.guest?.session??r?.resume;
    let screen=r&&latest(r);
    if(r&&(!hub||r.scope!==hub.scope||!hub.rows.some(row=>row.id===r.server&&row.joined&&row.tag===r.tag&&
        (r.guest?!row.mine:row.mine&&owner.primary))||join&&screen?.session!==join)){
      fail("Сеанс уже недоступен. Проверьте приглашение.");return;
    }
    const entry=next?.items[next.index];
    const ready=!offline&&keep&&entry?.wave?buffer.take(cid):undefined;
    stop();
    if(!keep)fold(false);
    const controller=pending.current=ready?.controller??new AbortController();
    load(true);
    top.current?.scrollIntoView({block:"start"});
    try{
      const film=offline?library.hasVideo(cid)?
        await playOfflineVideo(await accountService.offlineMusic(profile,owner.id,"video"),cid,controller.signal):
        await playOffline(await accountService.offlineMusic(profile,owner.id),cid,controller.signal):
        await (ready?.pending.catch(()=>watchMovie(cid,profile,controller.signal,false))??watchMovie(cid,profile,controller.signal,!keep,!r&&!entry?.wave&&(entry?entry.kind==="music":music)));
      if(controller.signal.aborted)return;
      if(next&&!recheck(next.items[next.index])){deny();return;}
      const at=resumeAt(shelf?.history.find(c=>c.cid===film.cid));
      const kind=film.levels[0]===0?"music":film.duration<=90?"short":"film";
      if(entry?.wave&&kind!==entry.wave.kind){retryWave(entry);return;}
      let room:Watching|undefined;
      if((entry?.kind==="film"||entry?.kind==="short")&&kind==="music"){
        fail("Вместо видео получена аудиозапись. Воспроизведение остановлено.");return;
      }
      if(entry?.kind==="music"&&kind!=="music"){
        fail("Вместо аудиозаписи получено видео. Воспроизведение остановлено.");return;
      }
      if(r){
        if(kind==="music"){fail("Выберите видеозапись для совместного просмотра.");return;}
        if(join){
          screen=latest(r);
          if(screen?.session!==join||!live(screen)){fail("Время сеанса истекло.");return;}
          room={...r,session:join};
        }else{
          const {state}=await accountService.rooms(profile,owner.id,{op:"edit",tag:r.tag,edit:{op:"screen",cid,channel:r.channel,party:r.party,planned:r.planned}});
          const started=hosted(state,r.tag).cinema;
          if(!started||started.cid!==cid)throw Error();
          room={...r,session:started.session};
          if(controller.signal.aborted){release(room);return;}
        }
      }
      if(entry?.wave)recent.current=[...recent.current,cid].slice(-128);
      if(entry?.sourceId&&shelf?.news?.some(n=>n.author===entry.sourceId&&n.cid===cid&&!n.read)){
        void change({op:"readNews",items:[{author:entry.sourceId,cid}]});
      }
      setQueue(next);
      play({...film,kind,tag:movieTag,title:movieTitle(film.title),room,
        start:room?(screen?position(screen,film.duration):0):kind==="film"&&at<film.duration?at:0});
      setPanel(undefined);setAddress("");
    }catch{
      if(!controller.signal.aborted&&entry?.wave){retryWave(entry);return;}
      if(!controller.signal.aborted)fail(offline?"Локальная копия недоступна. Удалите её и скачайте запись заново.":r?"Не удалось войти в кинозал. Проверьте фильм и доступ к каналу.":
        !window.altNetRecords?.linuxSites?"Для потокового воспроизведения из хранилища нужен клиент AltNet для Ubuntu.":
        (music?"Трек недоступен. Проверьте CID записи":"Видео недоступно. Проверьте CID ролика")+" и подключение через "+network+".");
    }finally{if(!controller.signal.aborted)load(false);}
  }
  const alert=error&&<p role="alert">{error}</p>;
  if(!shelf)return <div className="vh-page">{alert||<p role="status">Открываем подборки…</p>}
    {error&&<button className="vh-action" onClick={()=>{fail("");refreshShelf(n=>n+1);}}>Попробовать снова</button>}</div>;

  const data=shelf;
  const cover=(cid:string)=>coverFor(cid)??library.rows.find(r=>r.cid===cid)?.cover;
  const radio=!!active?.radio;
  function advance(manual=false){
    if(!queue)return;
    const {index,items}=queue;
    if(active?.wave){
      if(manual&&data.interests?.personal!==false)skipped.current=[...skipped.current,active.cid].slice(-30);
      const remaining=items.slice(index+1).findIndex(eligible);
      if(remaining>=0){playList(items,index+1+remaining,true);return;}
      const pool=station(owner,sources,marks,data,recent.current,active.wave,skipped.current);
      if(!pool.length){stop("В этой волне больше нет доступных записей.");return;}
      playList(pool,0,true);
    }else if(index+1<items.length)playList(items,index+1,true);
    else if(repeat)playList(items,0,true);
  }
  const follow=(c:ContactPreview)=>{
    const on=data.following.includes(c.id);
    return c.id!==owner.id && <button className="vh-action" data-video-follow={c.id} aria-pressed={on}
      onClick={()=>change({op:"follow",id:c.id,value:!on})}>{on?<Check size={16}/>:<Plus size={16}/>}{on?"Отписаться":"Подписаться"}</button>;
  };
  const save=(c:Clip)=>{
    const on=data.saved.some(row=>row.cid===c.cid);
    const queued=!!data.later?.some(row=>row.cid===c.cid);
    const later=c.kind!=="music"&&<button className="vh-action" data-video-later={c.cid} aria-pressed={queued}
      onClick={()=>{if(!queued&&(data.later?.length??0)>=200){fail("В списке уже 200 видео. Освободите место в «Посмотреть позже».");return;}
        void change({op:"later",clip:c,value:!queued});}}>
      <Clock3 size={15}/>{queued?"Убрать из «Позже»":"Посмотреть позже"}</button>;
    return <>{later}<button className="vh-action" aria-pressed={on} data-video-save onClick={()=>change({op:"save",clip:c,value:!on})}>
      <Bookmark size={16} fill={on?"currentColor":"none"}/>{on?"Убрать из сохранённых":"Сохранить ссылку"}</button></>;
  };
  const q=query.toLocaleLowerCase("ru").trim();
  const matches=(s:string)=>s.toLocaleLowerCase("ru").includes(q);
  const rows:Listing[]=person?channelClips(person):channel?[]:tab==="Посмотреть позже"?data.later??[]:tab==="Сохранённые"?data.saved:tab==="История"?data.history:
    recommendations(owner,data,marks,{tag:movieTag,host:server?.community?.person.id,following:tab==="Подписки"});
  const collection=tab==="Музыка"||tab==="Клипы"||tab==="Плейлисты";
  const media=tab==="Музыка"?"music":"short";
  const found=rows.filter(c=>(music?c.kind==="music":c.kind!=="music")&&matches([c.title,c.tag,c.channel?.displayName,c.channel?.callsign,c.cid].join(" ")));
  const directory=tab==="Каналы"&&!channel;
  const cards=channels.filter(c=>matches(c.displayName+" "+c.callsign) && (directory||data.following.includes(c.id)));
  const paused=data.history.find(c=>c.kind!=="music"&&resumeAt(c)>0&&!data.interests?.hidden.includes(c.cid)&& !marks.some(m=>m.id===c.cid && m.mark!=="trusted"));
  const seePaused=paused && !channel && !tag && !q && tab==="Для вас";
  const missing=data.following.filter(id=>!channels.some(c=>c.id===id));
  const catalogue=!tag&&["Для вас","Коллекции","Вместе","Календарь","Новые серии","Премьеры","Жанры","Фильмы","Сериалы","Каналы","Подписки"].includes(tab)?catalog:undefined;
  const count=catalog&&data.shows?.length?episodeAlerts(catalog.videos,data.shows,now).length:0;
  const social={mode:profile,owner,view:directoryState.view,data,change};
  const result=directory?cards.length:found.length;
  const home=tab==="Для вас"&&!!catalogue?.videos.length&&!q&&!tag&&!channel;
  const extras=<>
    {seePaused && <button className="vh-resume" onClick={()=>void open(paused.cid)} data-video-resume>
      <span className="vh-still"><VideoPoster cid={paused.cid} cover={catalogue?.videos.find(v=>v.clip.cid===paused.cid)?.edition?.video.cover}/><Play size={20} fill="currentColor"/></span>
      <span className="vh-return"><span className="vh-kicker"><History size={15}/>Продолжить просмотр{remote?.remote.some(c=>c.cid===paused.cid)?" · с другого устройства":""}</span>
        <strong dir="auto">{paused.title}</strong>
        <progress value={paused.at} max={paused.duration} aria-label="Просмотрено"/>
      </span>
      <span className="vh-left">Осталось {time(Math.floor(paused.duration)-Math.floor(paused.at))}<small>{time(paused.at)} из {time(paused.duration)}</small></span>
    </button>}
    {!q&&!tag&&!channel&&(tab==="Музыка"||tab==="Для вас"||tab==="Клипы")&&
      <AltWave download={download} key={"wave-"+tab} owner={owner} sources={sources} data={data} marks={marks} change={change} play={playList}
        kind={tab==="Музыка"?"music":tab==="Клипы"?"short":"film"}/>}
  </>;
  return <>{travel?travel({data,marks,change,download,play:playList,error,directoryState}):<div className="vh-page" ref={top} data-video-hub={profile} data-media-section={music?"music":"video"}>
    {tab!=="Офлайн"&&<header className="vh-row">
      <div className="vh-id"><ShieldCheck size={16}/> {network} · {owner.callsign}</div>
      <button className="vh-action" data-video-link aria-expanded={panel==="link"} onClick={()=>{setPanel(panel==="link"?undefined:"link");}}><Link2 size={16}/>По ссылке</button>
      <button className="vh-action vh-primary" aria-expanded={panel==="studio"} onClick={()=>{setPanel(panel==="studio"?undefined:"studio");}}><Plus size={17}/>Добавить медиа</button>
    </header>}
    {music&&tab!=="Офлайн"&&<div ref={setLocalSlot}/>}
    {music&&hints&&!panel&&tab==="Музыка"&&<aside className="gs-pair">{workspaceRecords()?.linuxSites?
      "Записали свой подкаст? Добавьте аудио в медиатеку и поделитесь ссылкой. Перед поездкой сохраните треки на устройстве.":
      "Выберите «С устройства» и возьмите музыку в дорогу. Очередь останется до закрытия плеера или блокировки профиля. Публикация и воспроизведение из сети доступны в клиенте Ubuntu."}</aside>}
    {panel==="link"&&<form className="vh-row" onSubmit={e=>{e.preventDefault();void open(address);}}>
      <input data-video-address autoComplete="off" spellCheck={false} aria-label={music?"Адрес трека":"Адрес видео"} placeholder={music?"ipfs://… или CID записи":"ipfs://… или CID ролика"} value={address} maxLength={150} onChange={e=>setAddress(e.target.value)}/>
      <button className="vh-action" disabled={loading||!address.trim()}>Открыть через {network}</button></form>}
    {panel==="studio"&&<Studio profile={profile} onFrames={rememberFrames} open={cid=>void open(cid)}/>}
    {alert}
    {unavailable&&<p>Объявление недоступно. <button className="an-text-action" onClick={()=>show("Для вас")}>К видео</button></p>}
    {loading&&<div className="vh-row"><p role="status">Проверяем оглавление через {network}…</p><button className="vh-action" onClick={()=>stop()}>Отменить</button></div>}
    <nav className="vh-row" aria-label={music?"Музыка":"Видео"}>
      <div className="vh-tabs">{(music?musicTabs:tabs).map(t=><button key={t} aria-label={t} title={t} aria-current={tab===t?"page":undefined} data-video-tab={t} onClick={()=>show(t,"",t==="Музыка"||t==="Клипы"||t==="Для вас"?initialTag:"")}>
        {t==="История"?<History size={17}/>:t==="Сохранённые"?<Bookmark size={17}/>:null}<span>{t}</span>{t==="Новые серии"&&count>0&&<b className="fj-count" data-episode-count role="status" aria-label={"Новых серий · "+count}><BellRing size={13}/>{count}</b>}
      </button>)}</div>
      <label><Search size={16}/><input aria-label={music?"Поиск музыки и каналов":"Поиск видео и каналов"} placeholder={tab==="Офлайн"?"Поиск в скачанном":"Найти в подборке"} type="search" value={query} onChange={e=>{search(e.target.value);more(24);}}/></label>
    </nav>
    {initialTag && tag && <button className="an-text-action" onClick={()=>back(initialTag)}><ArrowLeft size={16}/>Вернуться на сервер</button>}
    {!home&&extras}
    {catalogue&&(tab!=="Для вас"||catalogue.videos.length||data.interests?.hidden.length)?
      <SocialScope {...social}><VideoCatalogue now={now} hub={hub} openHall={back}
        shows={shows}
        access={{active:visible&&!playing&&!loading,profile,
        allowed:(row,poster)=>recheck(row.item)&&(!poster||!data.interests?.hidden.includes(poster)&&!marks.some(m=>m.id===poster&&m.mark!=="trusted")),
        stream:async(cid,signal)=>library.hasVideo(cid)?
          playOfflineVideo(await accountService.offlineMusic(profile,owner.id,"video"),cid,signal):watchMovie(cid,profile,signal)
      }} extras={home?extras:null} autoNext={data.autoNext??(profile==="fast")} key={tab+channel+":"+catalogVisit} {...catalogue} tab={tab} query={q} own={owner.id} id={channel}
        visit={id=>show("Каналы",id)} data={data} change={change} play={playList} download={download} save={save}/></SocialScope>:
    tab==="Мои выпуски"?<MyVideos profile={profile} owner={owner} view={directoryState.view} data={data} query={q}
      open={cid=>void open(cid)} download={download}/>:
    tab==="Офлайн"?music?<OfflineMusic library={library} query={q} play={playList} cover={cover}/>:
      <OfflineVideo library={library} query={q} play={playList}/>:
    collection?<Collection key={tab} share={list=><>
      {!!list?.items.length&&list.items.every(t=>t.kind==="music")&&download(list.items)}
      <WaveShare key={list?.name} owner={owner} data={data} list={list} view={directoryState.view} change={change} profile={profile}/></>} data={data} profile={profile} change={change} tab={tab} query={q}
      rows={tab==="Плейлисты"?[]:rows.filter(c=>c.kind===media)} play={playList}/> : <>
    {tag && <><h1>{server?.title??"#"+tag}</h1><p>Видео с меткой #{movieTag} из вашей карточки и карточек контактов. Метку выбирает владелец канала. Она не подтверждает членство на сервере.</p></>}
    {person && <div className="vh-row vh-author"><ProfileMark person={person}/><div><h1>{person.displayName}</h1><p>{person.callsign} · {person.id.slice(0,10)}</p><p>{person.showcase?.bio}</p></div>{follow(person)}</div>}
    {tab==="История" && <div className="vh-row"><p>{profile==="anon"?"Просмотры доступны до блокировки профиля.":remote&&!music?"Позиции фильмов доступны на связанных устройствах с разрешением на обмен.":"Последние 80 просмотров хранятся на этом устройстве в зашифрованном виде."}</p>
      {data.history.some(c=>(c.kind==="music")===!!music)&&<button className="vh-action" title={music?"Очистить только историю музыки":"Очистить только историю видео"} onClick={()=>change({op:"forget",section:music?"music":"video"})}><Trash2 size={15}/>Очистить историю</button>}</div>}
    {tab==="Посмотреть позже"&&<div className="vh-row">
      <p>Личный список на этом устройстве · {data.later?.length??0} из 200. Для поездки скачайте видео отдельно.</p>
      {found.length>0&&<button className="vh-action vh-primary" onClick={()=>playList(found,0)}><Play size={16}/>По порядку</button>}
      {found.length>1&&download(found)}
    </div>}
    {tab==="Сохранённые" && <p>Ссылки на этом устройстве. Для постоянной раздачи закрепите ролик в медиатеке.</p>}
    {(directory||tab==="Подписки")&&!person && <>
      <p>Подписки видны только вам. Новые ролики появляются при обновлении подписанной карточки контакта.</p>
      <div className="vh-channels">{cards.slice(0,limit).map(c=><article key={c.id}>
        <button className="vh-channel" onClick={()=>show("Каналы",c.id)}><ProfileMark person={c}/><span><b>{c.displayName}</b><small>{c.callsign} · {music?"Треки":"Видео"} {channelClips(c).filter(item=>(item.kind==="music")===!!music).length}</small></span></button>
        {follow(c)}</article>)}</div>
      {missing.map(id=><button key={id} className="vh-action" onClick={()=>change({op:"follow",id,value:false})}>Убрать недоступный канал {id.slice(0,8)} <X size={15}/></button>)}
    </>}
    {!directory && result>0 && <>
      <h2>{tag?"Видео сообщества":person?"Видео канала":tab==="Для вас"?"Видео из подборок":tab} <small>{result}</small></h2>
      <div className="vh-grid">{found.slice(0,limit).map(c=>{
        const entry=data.history.find(v=>v.cid===c.cid);
        const author=c.channel;
        const mark=marks.find(m=>m.id===c.cid);
        return <article key={c.cid}>
          <button className="vh-open" data-video-open={c.cid} onClick={()=>void open(c.cid)}>
            <span className="vh-cover"><MovieCover cid={c.cid}/><span><Play size={16} fill="currentColor"/>{resumeAt(entry)?time(resumeAt(entry)):c.kind==="music"?"Слушать":"Смотреть"}</span>
            {entry&&<progress value={entry.at} max={entry.duration} aria-label="Просмотрено"/>}</span>
            <b dir="auto">{c.title}</b>
            {remote?.remote.some(v=>v.cid===c.cid)&&<small>С другого устройства</small>}
          </button>
          {author && <button className="vh-channel" onClick={()=>show("Каналы",author.id)}><ProfileMark person={author}/><span>{author.displayName}</span></button>}
          <div className="vh-row"><small>{mark?.mark==="blocked"?"Избегать":mark?.mark==="caution"?"Осторожно":c.reason}</small>
            {c.tag && <button className="an-text-action" onClick={()=>show("Для вас","",c.tag)}>#{c.tag}</button>}
            {tab==="История"?<button className="vh-action" aria-label={"Удалить из истории "+c.title} onClick={()=>change({op:"forget",cid:c.cid})}><X size={16}/></button>:save(c)}
          </div>
        </article>;
      })}</div>
    </>}
    {result===0&&seePaused&&data.saved.some(c=>c.kind!=="music")&&
      <button className="vh-action" onClick={()=>show("Сохранённые")}><Bookmark size={16}/>К сохранённым видео</button>}
    {result===0&&!seePaused && <div className="vh-welcome"><MovieCover cid={owner.id}/><div><h1>{q?"Ничего не найдено":tab==="История"?"История пуста":tab==="Подписки"?"Пока нет выпусков":music?"Здесь появятся треки":"Добавьте первый ролик"}</h1>
      <p>{q?"Измените запрос или выберите другую подборку.":tab==="Подписки"?"Откройте «Каналы» и выберите, за кем следить.":music?"Слушайте записи с устройства или добавьте треки из каналов.":"Откройте ссылку IPFS или подготовьте видео в медиатеке. Чтобы поделиться, добавьте его в свой канал."}</p></div></div>}
    {Math.max(result,tab==="Подписки"?cards.length:0)>limit && <button className="vh-action" onClick={()=>more(limit+24)}>Показать ещё</button>}
    </>}
    {tab==="Для вас" && !tag && <p className="vh-foot"><Clapperboard size={16}/> {data.interests?.personal===false?"Персональные рекомендации отключены.":"Подписки, история и ваши оценки влияют на порядок видео."} Владелец карточки выбирает подборку, авторство материала проверяйте отдельно.</p>}
  </div>}
    <LocalMusic slot={loading||playing?null:localSlot} suspended={!!playing}/>
    {playing&&<CinemaPlayer reel={!!queue?.items[queue.index]?.reel&&playing.kind==="short"} key={playing.cid+":"+playing.room?.session} film={playing} visible={visible} hub={hub}
      nextShow={r=>void open(r.cid,undefined,r)}
      fade={fade} sound={sound} onSound={setSound} cover={playing.kind==="music"?cover(playing.cid):undefined}
      stop={stop} mini={mini} fold={fold} radio={radio} repeat={repeat} toggle={()=>loop(!repeat)}
      count={queue&&(queue.items.length>1||active?.wave||playing.kind==="music")?((queue.index+1)+" / "+queue.items.length):undefined} upNext={active?.episodeRun?upcoming?.title.replace(/^\[#[a-z]{1,16}\] /,""):upcoming?.title}
      wave={!!active?.wave} onPulse={active?.wave?remaining=>{misses.current=[];buffer.warm(remaining);}:undefined}
      onFault={active?.wave?()=>retryWave(active):undefined}
      next={queue&&(active?.wave||repeat||queue.index+1<queue.items.length)?()=>advance(true):undefined}
      prev={queue&&queue.index>0?()=>playList(queue.items,queue.index-1,true):undefined}
      episodeNext={!!active?.episodeRun&&!!upcoming&&eligible(upcoming)&&!playing.room&&(data.autoNext??(profile==="fast"))}
      ended={()=>{
        if(active?.episodeRun&&(!upcoming||!eligible(upcoming)||!(data.autoNext??(profile==="fast"))))return;
        if(playing.room){if(!currentCinema(hub,playing.room)?.audience?.choices.length)stop("Показ завершён.");return;}
        advance();
      }}
      progress={at=>change({op:"watch",clip:{cid:playing.cid,title:playing.title,kind:playing.kind,at,duration:playing.duration}})}>
        {playing.kind==="music"&&<div className="vh-row">
          {download([playing])}
          <label className="aw-road">Плавный переход<select value={fade} onChange={e=>setFade(Number(e.target.value))}>
            <option value="0">Выкл.</option><option value="1.5">1,5 с</option><option value="3">3 с</option>
          </select></label>
        </div>}
        {active?.episodeRun&&<label className="vh-row"><input type="checkbox" checked={data.autoNext??(profile==="fast")}
          onChange={e=>void change({op:"autoNext",value:e.target.checked})}/>Автовоспроизведение следующей серии</label>}
        {playing.kind!=="music"&&download([{cid:playing.cid,title:playing.title,kind:playing.kind}])}
        <div className="vh-row">{save(playing)}<AddTrack data={data} change={change} clip={playing}/>
          <button className="vh-action" disabled={copied==="pending"} onClick={()=>void copyMovie(playing.cid,pending.current,copy)}><Copy size={16}/>{copied==="done"?"Скопировано":"Скопировать ссылку"}</button>
          <ReputationControl profile={profile} kind="content" id={playing.cid} label={playing.title}/></div>
        {copied==="failed"&&<p role="alert">Скопируйте CID из строки ниже.</p>}
        {playing.kind!=="music"&&!playing.room&&<SocialScope {...social}><Discussion cid={playing.cid}/></SocialScope>}
        <code>{playing.cid}</code>
        {playing.kind!=="music"&&!playing.room&&<PublishVideo frames={covers.get(playing.cid)} key={"video-"+playing.cid} profile={profile}
          owner={owner} view={directoryState.view} clip={playing} data={data}/>}
        <Share key={playing.cid} profile={profile} clip={playing} owner={owner} servers={servers} initialTag={playing.tag}/>
        {alert}
    </CinemaPlayer>}
  </>;
}

type CopyStatus="pending"|"done"|"failed";
async function copyMovie(cid:string,request:AbortController|null,report:(result:CopyStatus)=>void){
  if(!request||request.signal.aborted)return;
  report("pending");
  try{
    await navigator.clipboard.writeText("ipfs://"+cid);
    if(!request.signal.aborted)report("done");
  }catch{
    if(!request.signal.aborted)report("failed");
  }
}

// Показ мог быть завершён из канала, пока плеер был свёрнут.
// Снимок, который ещё не видел начало сеанса, не подтверждает его завершение.
function alreadyFinished(hub:Communities|undefined,room:Watching){
  if(room.guest||!hub?.channels.state||hub.channels.error||hub.scope!==room.scope)return false;
  const state=hosted(hub.channels.state,room.tag);
  return state.seq>=room.session&&state.cinema?.session!==room.session;
}
