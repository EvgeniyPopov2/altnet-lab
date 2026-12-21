import {AddTrack,Collection,type MediaTab} from "./MediaShelf";
import {stageHtml} from "../core/sites/stage";
import {useEffect,useRef,useState,useSyncExternalStore} from "react";
import {ArrowLeft,Bookmark,Check,ChevronRight,Clapperboard,Copy,History,Link2,Play,Plus,Search,ShieldCheck,Trash2,X} from "lucide-react";
import {accountService,type ContactPreview,type Profile,type ProfileView} from "../core/identity/accountService";
import {readAnnouncement} from "../core/communities/directory";
import {defaultSign} from "../core/identity/profileShowcase";
import {channelClips,movieTitle,recommendations,resumeAt,videoSelection,type Change,type Clip,type Listing,type Shelf} from "../core/sites/movieShelf";
import {watchMovie} from "../core/sites/movieLibrary";
import {workspaceRecords} from "../core/nativeWorkspaceRecords";
import {ProfileMark} from "../components/identity/ProfileCard";
import ReputationControl from "../components/identity/ReputationControl";
import LocalSiteFrame from "../components/LocalSiteFrame";
import MovieLibrary from "../components/MovieLibrary";
import MovieCover from "./MovieCover";
import type {ServerItem} from "./Servers";
import "./videoHub.css";

type Props={profile:Profile; servers:ServerItem[]; initialTag:string;initialTab?:MediaTab; back:(id:string)=>void; openProfile:()=>void};
type Playing=Awaited<ReturnType<typeof watchMovie>>&{start:number;kind:"film"|"music"|"short"};
const tabs=["Для вас","Музыка","Клипы","Плейлисты","Подписки","Каналы","Сохранённые","История"] as const;
type Tab=typeof tabs[number];
function time(t:number){
  const n=Math.floor(t);
  return [Math.floor(n/3600)||null,Math.floor(n/60)%60,n%60].filter(v=>v!==null)
    .map((v,i)=>String(v).padStart(i?2:1,"0")).join(":");
}

// В кадре только оболочка плеера AltNet. Название и разметка из CAR сюда не попадают.


function Studio({profile,open}:{profile:Profile;open:(cid:string)=>void}){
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
  if(!api?.linuxSites)return <p>Подготовка видео доступна в клиенте AltNet для Ubuntu.</p>;
  return <div className="tor-copies">
    {error?<p role="alert">Хранилище недоступно. <button onClick={()=>check(x=>x+1)}>Повторить</button></p>:
      available===undefined?<p role="status">Проверяем свободное место…</p>:
      <MovieLibrary profile={profile} available={available} refresh={()=>check(x=>x+1)} onPublished={plan=>open(plan.root)}/>}
  </div>;
}

function Share({owner,profile,clip,servers,initialTag}:{owner:ProfileView;profile:Profile;clip:Clip;servers:ServerItem[];initialTag:string}){
  const [tag,choose]=useState(initialTag);
  const [note,setNote]=useState("");
  const [busy,wait]=useState(false);
  const style=owner.showcase??{...defaultSign(owner.id),bio:"",items:[]};
  const item=videoSelection(clip,tag);
  const current=style.items.find(row=>row.cid===clip.cid);
  async function submit(remove:boolean){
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
    <summary>Мой канал · {style.items.length}/3</summary>
    {!owner.primary?<p>Менять карточку можно на основном устройстве.</p>:
      current && readAnnouncement(current)?<p>Это объявление сообщества. Измените его в разделе «Серверы».</p>:
      !current && style.items.length>=3?<p>Все три места заняты. Уберите один материал в профиле.</p>:<>
      <label>Метка сообщества <select value={tag} onChange={e=>choose(e.target.value)}>
        <option value="">Без метки</option>{servers.map(s=><option key={s.id} value={s.community?.tag??s.id}>{s.community?s.title:"Пример · "+s.title}</option>)}
      </select></label>
      <p>Получатели полной карточки увидят знак, описание и подборку, включая название, метку и CID ролика. У них могут остаться копии.</p>
      <b dir="auto">{item.title}</b>
      <div className="vh-row">
        {current?.title!==item.title && <button className="vh-action" disabled={busy} onClick={()=>void submit(false)}>{current?"Заменить название в карточке":"Добавить в открытую карточку"}</button>}
        {current && <button className="vh-action" disabled={busy} onClick={()=>void submit(true)}>Убрать из карточки</button>}
      </div>
    </>}
    {note&&<p role="status">{note}</p>}
  </details>;
}

export default function VideoHub(props:Props){
  const state=useSyncExternalStore(accountService.subscribe,accountService.getSnapshot);
  const owner=state.profiles?.[props.profile];
  if(!owner || state.status!=="unlocked")return <div className="vh-page"><div className="vh-welcome">
    <MovieCover cid="bafyreialtnetvideocatalog"/><div><h1>Видео</h1>
    <p>Откройте профиль, чтобы смотреть подборки контактов и сохранять ролики.</p>
    <button className="vh-action vh-primary" onClick={props.openProfile}>Открыть профиль <ChevronRight size={16}/></button></div>
  </div></div>;
  return <Catalog {...props} owner={owner}/>;
}

function Catalog({profile,owner,servers,initialTag,initialTab,back}:Props&{owner:ProfileView}){
  const [shelf,setShelf]=useState<Shelf>();
  const [error,fail]=useState("");
  const [tab,setTab]=useState<Tab>(initialTab??"Для вас");
  const [queue,setQueue]=useState<{items:Clip[];index:number}>();
  const [repeat,loop]=useState(false);
  const [query,search]=useState("");
  const [tag,filter]=useState(initialTag);
  const [channel,select]=useState("");
  const [address,setAddress]=useState("");
  const [panel,setPanel]=useState<"link"|"studio">();
  const [playing,play]=useState<Playing>();
  const [loading,load]=useState(false);
  const [copied,copy]=useState(false);
  const [limit,more]=useState(24);
  const pending=useRef<AbortController|null>(null);
  const frame=useRef<HTMLIFrameElement>(null);
  const top=useRef<HTMLDivElement>(null);
  const account=useSyncExternalStore(accountService.subscribe,accountService.getSnapshot);
  const marks=account.reputation?.[profile]??[];
  const network=profile==="anon"?"Tor":"Yggdrasil";
  const server=servers.find(s=>s.id===tag);
  const movieTag=server?.community?.tag??tag;
  const unavailable=tag.includes(":")&&!server;
  const channels=[owner,...owner.contacts];
  const person=channels.find(c=>c.id===channel);
  useEffect(()=>{
    let live=true;
    void accountService.movieShelf(profile,owner.id).then(result=>{if(live)setShelf(result);},
      ()=>{if(live)fail("Не удалось открыть список. Данные сохранены без изменений.");});
    return ()=>{live=false;pending.current?.abort();};
  },[profile,owner.id]);
  function change(action:Change){
    void accountService.movieShelf(profile,owner.id,action).then(setShelf,
      ()=>fail("Изменения списка не сохранены. Проверьте профиль и свободное место."));
  }
  function stop(){
    pending.current?.abort();pending.current=null;
    setQueue(undefined);load(false);play(undefined);copy(false);fail("");
  }
  function show(next:Tab,id="",serverTag=""){
    stop();setTab(next);select(id);filter(serverTag);search("");more(24);setPanel(undefined);
    top.current?.scrollIntoView({block:"start"});
  }
  function playList(items:Clip[],index:number){
    const c=items[index];
    if(!c||marks.some(m=>m.id===c.cid&&m.mark==="blocked")){
      fail("Материал недоступен или отмечен как нежелательный.");return;
    }
    void open(c.cid,{items,index});
  }
  async function open(cid:string,next?:{items:Clip[];index:number}){
    stop();
    if(!workspaceRecords()){
      fail("Для просмотра откройте ссылку в установленном клиенте AltNet.");
      return;
    }
    const controller=pending.current=new AbortController();
    load(true);
    top.current?.scrollIntoView({block:"start"});
    try{
      const film=await watchMovie(cid,profile,controller.signal);
      if(controller.signal.aborted)return;
      const at=resumeAt(shelf?.history.find(c=>c.cid===film.cid));
      const kind=film.levels[0]===0?"music":film.duration<=90?"short":"film";
      setQueue(next);
      play({...film,kind,title:movieTitle(film.title),start:kind==="film"&&at<film.duration?at:0});
      setPanel(undefined);setAddress("");
    }catch{
      if(!controller.signal.aborted)fail("Видео недоступно. Проверьте CID ролика и подключение через "+network+".");
    }finally{if(!controller.signal.aborted)load(false);}
  }
  const alert=error&&<p role="alert">{error}</p>;
  if(!shelf)return <div className="vh-page">{alert||<p role="status">Открываем подборки…</p>}</div>;
  if(unavailable)return <div className="vh-page">Объявление недоступно. <button className="an-text-action" onClick={()=>show("Для вас")}>К видео</button></div>;
  const data=shelf;
  const follow=(c:ContactPreview)=>{
    const on=data.following.includes(c.id);
    return c.id!==owner.id && <button className="vh-action" data-video-follow={c.id} aria-pressed={on}
      onClick={()=>change({op:"follow",id:c.id,value:!on})}>{on?<Check size={16}/>:<Plus size={16}/>}{on?"Отписаться":"Подписаться"}</button>;
  };
  const save=(c:Clip)=>{
    const on=data.saved.some(row=>row.cid===c.cid);
    return <button className="vh-action" aria-pressed={on} data-video-save onClick={()=>change({op:"save",clip:c,value:!on})}>
      <Bookmark size={16} fill={on?"currentColor":"none"}/>{on?"Убрать из сохранённых":"Сохранить ссылку"}</button>;
  };
  const q=query.toLocaleLowerCase("ru").trim();
  const matches=(s:string)=>s.toLocaleLowerCase("ru").includes(q);
  const rows:Listing[]=person?channelClips(person):channel?[]:tab==="Сохранённые"?data.saved:tab==="История"?data.history:
    recommendations(owner,data,marks,{tag:movieTag,host:server?.community?.person.id,following:tab==="Подписки"});
  const collection=tab==="Музыка"||tab==="Клипы"||tab==="Плейлисты";
  const media=tab==="Музыка"?"music":"short";
  const found=rows.filter(c=>matches([c.title,c.tag,c.channel?.displayName,c.channel?.callsign,c.cid].join(" ")));
  const directory=tab==="Каналы"&&!channel;
  const cards=channels.filter(c=>matches(c.displayName+" "+c.callsign) && (directory||data.following.includes(c.id)));
  const paused=data.history.find(c=>resumeAt(c)>0 && !marks.some(m=>m.id===c.cid && m.mark!=="trusted"));
  const seePaused=paused && !channel && !tag && !q && tab==="Для вас";
  const missing=data.following.filter(id=>!channels.some(c=>c.id===id));
  const result=directory?cards.length:found.length;
  return <div className="vh-page" ref={top} data-video-hub={profile}>
    <header className="vh-row">
      <div className="vh-id"><ShieldCheck size={16}/> {network} · {owner.callsign}</div>
      <button className="vh-action" data-video-link aria-expanded={panel==="link"} onClick={()=>{stop();setPanel(panel==="link"?undefined:"link");}}><Link2 size={16}/>По ссылке</button>
      <button className="vh-action vh-primary" aria-expanded={panel==="studio"} onClick={()=>{stop();setPanel(panel==="studio"?undefined:"studio");}}><Plus size={17}/>Добавить медиа</button>
    </header>
    {panel==="link"&&<form className="vh-row" onSubmit={e=>{e.preventDefault();void open(address);}}>
      <input data-video-address autoComplete="off" spellCheck={false} aria-label="Адрес видео" placeholder="ipfs://… или CID ролика" value={address} maxLength={150} onChange={e=>setAddress(e.target.value)}/>
      <button className="vh-action" disabled={loading||!address.trim()}>Открыть через {network}</button></form>}
    {panel==="studio"&&<Studio profile={profile} open={cid=>void open(cid)}/>}
    {alert}
    {loading?<div className="vh-row"><p role="status">Проверяем оглавление через {network}…</p><button className="vh-action" onClick={stop}>Отменить</button></div>:playing?
      <article className="vh-player" data-video-player={playing.cid}>
        <div className="vh-row"><button className="vh-action" data-video-close onClick={stop}><ArrowLeft size={17}/>К подборке</button>
          <span>{time(playing.duration)} · {playing.kind==="music"?"Opus":playing.levels.join(" / ")+"p"}</span></div>
        <h1 dir="auto">{playing.title}</h1>
        {playing.start>0 && <div className="vh-row"><span>Начало с {time(playing.start)}</span>
          <button className="vh-action" onClick={()=>play({...playing,start:0})}>С начала</button></div>}
        <LocalSiteFrame key={playing.cid+":"+playing.start} title={playing.title} frameRef={frame} className={"vh-frame vh-"+playing.kind}
          html={stageHtml} paths={["index.html"]} fragment="" assetCount={1} loadMedia={playing.loadMedia}
          autoplay={!!queue}
          onEnded={()=>{if(queue){
            if(queue.index+1<queue.items.length)playList(queue.items,queue.index+1);
            else if(repeat)playList(queue.items,0);
          }}}
          movie={{start:playing.start,duration:playing.duration,progress:at=>change({op:"watch",
            clip:{cid:playing.cid,title:playing.title,kind:playing.kind,at,duration:playing.duration}})}}/>
        {queue&&<div className="vh-row">
          <button className="vh-action" disabled={!queue.index} onClick={()=>playList(queue.items,queue.index-1)}>Назад</button>
          <span>{queue.index+1} / {queue.items.length}</span>
          <button className="vh-action" disabled={queue.index+1===queue.items.length} onClick={()=>playList(queue.items,queue.index+1)}>Дальше</button>
          <button className="vh-action" aria-pressed={repeat} onClick={()=>loop(!repeat)}>Повтор списка</button>
          {queue.items[queue.index+1]&&<small>Дальше · {queue.items[queue.index+1].title}</small>}
        </div>}
        <div className="vh-row">{save(playing)}<AddTrack data={data} change={change} clip={playing}/>
          <button className="vh-action" onClick={()=>void navigator.clipboard.writeText("ipfs://"+playing.cid).then(()=>copy(true),()=>fail("Скопируйте CID из строки ниже."))}><Copy size={16}/>{copied?"Скопировано":"Скопировать ссылку"}</button>
          <ReputationControl profile={profile} kind="content" id={playing.cid} label={playing.title}/></div>
        <code>{playing.cid}</code>
        <Share key={playing.cid} profile={profile} clip={playing} owner={owner} servers={servers} initialTag={movieTag}/>
      </article>:<>
    <nav className="vh-row" aria-label="Видео">
      <div className="vh-tabs">{tabs.map(t=><button key={t} aria-label={t} title={t} aria-current={tab===t&&!channel?"page":undefined} data-video-tab={t} onClick={()=>show(t,"",t==="Музыка"||t==="Клипы"||t==="Для вас"?initialTag:"")}>
        {t==="История"?<History size={17}/>:t==="Сохранённые"?<Bookmark size={17}/>:null}<span>{t}</span>
      </button>)}</div>
      <label><Search size={16}/><input aria-label="Поиск видео и каналов" placeholder="Найти в подборке" type="search" value={query} onChange={e=>{search(e.target.value);more(24);}}/></label>
    </nav>
    {initialTag && tag && <button className="an-text-action" onClick={()=>back(initialTag)}><ArrowLeft size={16}/>Вернуться на сервер</button>}
    {collection?<Collection key={tab} data={data} profile={profile} change={change} tab={tab} query={q}
      rows={tab==="Плейлисты"?[]:rows.filter(c=>c.kind===media)} play={playList}/> : <>
    {tag && <><h1>{server?.title??"#"+tag}</h1><p>Видео с меткой #{movieTag} из вашей карточки и карточек контактов. Метку выбирает владелец канала. Она не подтверждает членство на сервере.</p></>}
    {person && <div className="vh-row vh-author"><ProfileMark person={person}/><div><h1>{person.displayName}</h1><p>{person.callsign} · {person.id.slice(0,10)}</p><p>{person.showcase?.bio}</p></div>{follow(person)}</div>}
    {tab==="История" && <div className="vh-row"><p>{profile==="anon"?"Просмотры доступны до блокировки профиля.":"Последние 80 просмотров хранятся на этом устройстве в зашифрованном виде."}</p>
      {!!data.history.length&&<button className="vh-action" onClick={()=>change({op:"forget"})}><Trash2 size={15}/>Очистить историю</button>}</div>}
    {tab==="Сохранённые" && <p>Ссылки на этом устройстве. Для постоянной раздачи закрепите ролик в медиатеке.</p>}
    {seePaused && <button className="vh-welcome" onClick={()=>void open(paused.cid)} data-video-resume>
      <MovieCover cid={paused.cid}/><div><span className="vh-kicker"><History size={15}/>Продолжить · {time(paused.at)} / {time(paused.duration)}</span>
      <h1 dir="auto">{paused.title}</h1><progress value={paused.at} max={paused.duration} aria-label="Просмотрено"/></div>
    </button>}
    {(directory||tab==="Подписки")&&!person && <>
      <p>Подписки видны только вам. Новые ролики появляются при обновлении подписанной карточки контакта.</p>
      <div className="vh-channels">{cards.slice(0,limit).map(c=><article key={c.id}>
        <button className="vh-channel" onClick={()=>show("Каналы",c.id)}><ProfileMark person={c}/><span><b>{c.displayName}</b><small>{c.callsign} · Видео {channelClips(c).length}</small></span></button>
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
          </button>
          {author && <button className="vh-channel" onClick={()=>show("Каналы",author.id)}><ProfileMark person={author}/><span>{author.displayName}</span></button>}
          <div className="vh-row"><small>{mark?.mark==="blocked"?"Избегать":mark?.mark==="caution"?"Осторожно":c.reason}</small>
            {c.tag && <button className="an-text-action" onClick={()=>show("Для вас","",c.tag)}>#{c.tag}</button>}
            {tab==="История"?<button className="vh-action" aria-label={"Удалить из истории "+c.title} onClick={()=>change({op:"forget",cid:c.cid})}><X size={16}/></button>:save(c)}
          </div>
        </article>;
      })}</div>
    </>}
    {result===0 && <div className="vh-welcome"><MovieCover cid={owner.id}/><div><h1>{q?"Ничего не найдено":tab==="История"?"История пуста":tab==="Подписки"?"Пока нет выпусков":"Добавьте первый ролик"}</h1>
      <p>{q?"Измените запрос или выберите другую подборку.":tab==="Подписки"?"Откройте «Каналы» и выберите, за кем следить.":"Откройте ссылку IPFS или подготовьте видео в медиатеке. Чтобы поделиться, добавьте его в свой канал."}</p></div></div>}
    {Math.max(result,tab==="Подписки"?cards.length:0)>limit && <button className="vh-action" onClick={()=>more(limit+24)}>Показать ещё</button>}
    </>}
    {tab==="Для вас" && !tag && <p className="vh-foot"><Clapperboard size={16}/> Вверху — ролики и каналы с вашей отметкой доверия и подписки. Владелец карточки выбирает подборку, авторство материала проверяйте отдельно.</p>}
    </>}
  </div>;
}
