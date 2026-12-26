import type {Showtime} from "../core/communities/travel";
import {FilmCalendar,type CalendarSelection} from "./FilmCalendar";
import {JointFilms,type JointSelection} from "./JointFilms";
import type {Communities} from "../core/communities/useCommunities";
import {PersonalActions,FilmJournal,MyCollections,EpisodeInbox} from "./FilmJournal";
import {useState,type ReactNode} from "react";
import {ArrowLeft,Clapperboard,EyeOff,Play,Radio,Settings2,X} from "lucide-react";
import {episodeRun,feedRows,releaseAt,videoKey,forViewer,seriesGroups,type VideoRow,type videoCatalogue} from "../core/communities/videoCatalogue";
import type {QueueClip} from "../core/communities/travel";
import {videoGenres} from "../core/communities/waveList";
import type {Change,Clip,Shelf} from "../core/sites/movieShelf";
import {AuthorButton,Discussion,Permissions} from "./Social";
import {VideoPoster} from "./VideoPublisher";
import {FilmExtras,type FilmAccess} from "./FilmExtras";
import {ActorPage,FilmPage,HoverPoster} from "./FilmPage";
import {CinemaHome} from "./CinemaHome";
import "./videoCatalogue.css";

type Props=ReturnType<typeof videoCatalogue>&{shows:Showtime[];openHall:(server:string,channel:number)=>void;hub?:Communities;access:FilmAccess;extras?:ReactNode;autoNext:boolean;tab:string;query:string;id:string;own:string;data:Shelf;
  now:number;change:(action:Change)=>Promise<boolean>;visit:(id:string)=>void;play:(items:QueueClip[],index:number)=>void;
  download:(items:QueueClip[])=>ReactNode;save:(clip:Clip)=>ReactNode};
const genres:Record<string,string>=videoGenres;
export function VideoCatalogue({hub,access,extras,shows,openHall,now,autoNext,authors,videos,tab,query,id,own,data,change,visit,play,download,save}:Props){
  const [joint,setJoint]=useState<JointSelection>({room:"",focus:0});
  const [calendar,setCalendar]=useState<CalendarSelection>();
  const [seasons,pick]=useState<Record<string,number>>({});
  const [genre,choose]=useState(""),[limit,more]=useState(24);
  const [section,switchTo]=useState("Все");
  const [order,sortBy]=useState("recent");
  const channel=authors.get(id),series=tab==="Сериалы",directory=tab==="Каналы"&&!id,subs=tab==="Подписки";
  const premieres=tab==="Премьеры",collections=tab==="Жанры";
  const [detailQuery,rememberQuery]=useState(query);
  const [trail,show]=useState<(string|{actor:string;film:string})[]>([]),[unread,onlyNew]=useState(false),[source,focus]=useState("");
  const personal=data.interests?.personal!==false,hidden=data.interests?.hidden??[];
  const byId=new Map<string,number>(),seen=new Set<string>();
  for(const row of videos)byId.set(row.source,1+(byId.get(row.source)??0));
  const matches=(...s:(string|undefined)[])=>s.join(" ").toLocaleLowerCase("ru").includes(query);
  const cards=[...authors].filter(([key,a])=>(subs?data.following.includes(key):!a.network||byId.has(key))&&
    matches(a.name,a.bio,key)).sort(([a],[b])=>(byId.get(b)??0)-(byId.get(a)??0));
  const ranked=tab==="Для вас"?forViewer(videos.filter(v=>releaseAt(v)<=now),data):videos;
  const eligible=ranked.filter(v=>(premieres?!!v.edition:subs||releaseAt(v)<=now)&&(!id||section==="Все"||(section==="Сериалы"?!!v.episode:!v.episode&&v.kind===(section==="Фильмы"?"film":"short")))&&(!id||id===v.source)&&(!subs||data.following.includes(v.source))&&
    (tab!=="Фильмы"||!v.episode&&v.kind==="film")&&(!series||v.episode));
  const filter=(v:VideoRow)=>(!genre||v.genre===genre)&&matches(v.label,v.edition?.video.description,v.tag,v.clip.cid,v.author,authors.get(v.source)?.name,genres[v.genre??""],...(v.edition?.video.cast??[]));
  const unique=eligible.filter(v=>{
    const key=subs||premieres?videoKey(v):v.clip.cid;
    if(!filter(v)||seen.has(key))return false;
    seen.add(key);return true;
  });
  const rows=subs?feedRows(unique,data,unread,source):unique;
  if(premieres)rows.sort((a,b)=>releaseAt(b)-releaseAt(a));
  if(detailQuery!==query){rememberQuery(query);show([]);}
  const focusPage=trail.at(-1);
  const selectedPremiere=focusPage?videos.find(r=>videoKey(r)===(typeof focusPage==="string"?focusPage:focusPage.film)):undefined;
  const releases=rows.filter(v=>releaseAt(v)<=now),soon=rows.filter(v=>releaseAt(v)>now).reverse();
  const genreRows=new Map<string,VideoRow[]>();
  if(collections)for(const row of rows){
    const key=row.genre&&genres[row.genre]?row.genre:"";
    if(!genreRows.has(key))genreRows.set(key,[]);
    genreRows.get(key)!.push(row);
  }
  if(id&&order!=="recommended")rows.sort((a,b)=>((b.edition?.issued??0)-(a.edition?.issued??0))*(order==="recent"?1:-1));
  if(id&&order==="recommended")rows.splice(0,rows.length,...forViewer(rows,data));
  const spotlight=id&&!query&&!genre&&section==="Все"?rows.find(r=>r.item.cid===channel?.art?.featured):undefined;
  const groups=series?seriesGroups(eligible).filter(group=>group.some(filter)):[];
  const count=directory?cards.length:series?groups.length:rows.length;
  const receipts=new Map(data.news?.map(n=>[n.author+":"+n.cid,n]));
  const fresh=new Set(rows.filter(r=>data.following.includes(r.source)&&!receipts.get(videoKey(r))?.read).map(videoKey));
  const resultSize=premieres?Math.max(soon.length,releases.length):collections
    ?Math.max(0,...[...genreRows].map(([key,list])=>key&&!genre?0:list.length))
    :Math.max(count,subs?cards.length:0);
  function author(row:VideoRow){
    return <button className="vc-name" onClick={()=>visit(row.source)}><Radio size={16}/><bdi>{authors.get(row.source)?.name}</bdi></button>;
  }
  function playOne(row:VideoRow){
    const items=episodeRun(videos,row,Date.now());
    if(items.length)play(items,0);
  }
  function when(row:VideoRow){
    const ms=releaseAt(row)||receipts.get(videoKey(row))?.at;
    return ms?<time dateTime={new Date(ms).toISOString()}>{ms>now?"Скоро · ":""}{new Date(ms).toLocaleString("ru-RU",{day:"numeric",month:"long",year:"numeric",hour:"2-digit",minute:"2-digit"})}</time>:null;
  }
  function openPremiere(key:string|{actor:string;film:string}){
    show(list=>key?[...list,key].slice(-24):list.slice(0,-1));
    requestAnimationFrame(()=>{
      const view=document.querySelector<HTMLElement>(".vh-page [data-premiere-page], .vh-page [data-actor-page], .vh-page [data-premiere-catalogue]");
      view?.focus({preventScroll:true});
      view?.scrollIntoView({block:"start"});
    });
  }
  function card(row:VideoRow){
    const c=row.clip,v=row.edition?.video;
    const preview=v?.trailer&&!hidden.includes(v.trailer)?v.trailer:undefined;
    const upcoming=releaseAt(row)>now;
    return <article key={videoKey(row)} data-video-entry={c.cid}>
      {(subs||premieres)&&when(row)}
      <button className="vh-open" data-video-open={upcoming?undefined:c.cid} onClick={()=>upcoming?openPremiere(videoKey(row)):playOne(row)}>
        <span className="vh-cover"><HoverPoster row={row}/><span>{upcoming?"Скоро · ":<Play size={14} fill="currentColor"/>}
          {row.episode?"Сезон "+row.episode.season+" · Серия "+row.episode.number:genres[row.genre??""]??(row.kind==="short"?"Клип":"Фильм")}</span>
          {!!row.progress&&<progress value={row.progress} max={1} aria-label="Просмотрено"/>}</span>
        <b dir="auto">{series?row.episode?.title:row.label}</b>
      </button>
      {v?.description&&<p className="vc-synopsis" dir="auto">{v.description}</p>}
      {preview&&<button className="vc-trailer" onClick={()=>play([{cid:preview,title:"Трейлер · "+v?.title,kind:"short",
        network:true,sourceId:row.source,previewOf:c.cid,edition:row.edition?.issued}],0)}><Play size={14} fill="currentColor"/>Трейлер</button>}
      <div className="vh-row">{!id&&!series&&author(row)}{fresh.has(row.source+":"+c.cid)&&<strong className="vc-new">Новое</strong>}
        <button className="vc-name" data-feed-premiere={subs&&!!v||undefined} data-film-info={c.cid} onClick={()=>openPremiere(videoKey(row))}>
          {subs?"О выпуске":row.episode?"О сериале":row.kind==="short"?"О клипе":"О фильме"}</button>
        {row.tag&&<small>#{row.tag}</small>}<small>{row.reason}</small></div>
      <div className="vh-row">{save(c)}{!upcoming&&download([row.item])}
        <button className="vh-action" title="Скрыть из рекомендаций" aria-label={"Скрыть "+row.label} onClick={()=>change({op:"hide",id:c.cid})}><EyeOff size={16}/></button></div>
      <Discussion cid={c.cid}/>
    </article>;
  }
  function poster(row:VideoRow){
    return <article key={videoKey(row)} className="vc-show">
      <button data-premiere={row.clip.cid} onClick={()=>openPremiere(videoKey(row))}>
        <div className="vc-preview"><HoverPoster row={row}/>
          <bdi>{genres[row.genre??""]??"Премьера"}</bdi></div>
        {when(row)}<strong dir="auto">{row.label}</strong>
      </button>{author(row)}
    </article>;
  }
  const autoplay=<label className="vc-auto"><input type="checkbox" checked={autoNext} onChange={e=>change({op:"autoNext",value:e.target.checked})}/>
    Автовоспроизведение следующей серии</label>;
  const library={videos,now,data,query,change,open:(r:VideoRow)=>openPremiere(videoKey(r))};
  if(selectedPremiere){
    const row=selectedPremiere,v=row.edition?.video,upcoming=releaseAt(row)>now;
    if(typeof focusPage==="object"&&v?.cast?.includes(focusPage.actor)){
      return <ActorPage key={focusPage.actor} name={focusPage.actor} rows={videos} now={now}
        open={r=>openPremiere(videoKey(r))} back={()=>openPremiere("")}/>;
    }
    const backLabel=trail.length>1?"Назад":subs?"К подпискам":premieres?"К премьерам":tab==="Календарь"?"К календарю":tab==="Вместе"?"К подборкам":tab==="Коллекции"?"К коллекциям":tab==="Новые серии"?"К уведомлениям":id?"К каналу":"К каталогу";
    return <FilmPage key={videoKey(row)+":"+row.edition?.issued} row={row} rows={videos} now={now}
      actor={actor=>openPremiere({actor,film:videoKey(row)})}
      journal={!upcoming&&<FilmJournal data={data} row={row} change={change}/>}
      backLabel={backLabel} back={()=>openPremiere("")} open={r=>openPremiere(videoKey(r))}
      by={<>{when(row)}{author(row)}</>} play={playOne} actions={<>
        <div className="vh-row">
          {!upcoming&&<button className="vh-action vh-primary" data-video-open={row.clip.cid} onClick={()=>playOne(row)}><Play size={16}/>Смотреть</button>}
          {v?.trailer&&!hidden.includes(v.trailer)&&<button className="vh-action" onClick={()=>play([{cid:v.trailer!,title:"Трейлер · "+v.title,
            kind:"short",network:true,sourceId:row.source,previewOf:row.clip.cid,edition:row.edition!.issued}],0)}>Трейлер</button>}
          {access.active&&access.allowed(row)&&<FilmExtras key={access.profile+":"+String(access.allowed(row,v?.poster))}
            access={access} row={row} ready={!upcoming}/>}
          {save(row.clip)}{!upcoming&&download([row.item])}
        </div><PersonalActions {...library} row={row}/>{row.episode&&autoplay}
      </>}>
      <Discussion cid={row.clip.cid}/>
      {(premieres||subs)&&rows.some(r=>videoKey(r)!==videoKey(row)&&r.edition)&&<><h2>{subs?"Ещё из подписок":"Ещё в афише"}</h2><div className="vh-grid">{rows.filter(r=>videoKey(r)!==videoKey(row)&&r.edition).slice(0,4).map(poster)}</div></>}
    </FilmPage>;
  }
  if(tab==="Календарь")return <FilmCalendar {...library} invitations={shows} openHall={openHall} value={calendar} set={setCalendar}/>;
  if(tab==="Вместе")return <JointFilms {...library} openHall={openHall} hub={hub} value={joint} setValue={setJoint}/>;
  if(tab==="Коллекции")return <MyCollections {...library}/>;
  if(tab==="Новые серии")return <EpisodeInbox {...library}/>;
  return <section className="vc" aria-label="Видеокаталог" data-premiere-catalogue tabIndex={-1}>
    {tab==="Для вас"&&!query&&!genre&&!id&&<CinemaHome rows={rows} data={data} visit={visit} change={change}
      info={row=>openPremiere(videoKey(row))} play={playOne} name={key=>authors.get(key)?.name??"Канал"} preview={row=>{
        const v=row.edition?.video;
        if(v?.trailer&&!hidden.includes(v.trailer))play([{cid:v.trailer,title:"Трейлер · "+v.title,
          kind:"short",network:true,sourceId:row.source,previewOf:row.clip.cid,edition:row.edition!.issued}],0);
      }}/>}
    {extras}
    {id&&<button className="vc-name" onClick={()=>visit("")}><ArrowLeft size={16}/>К каналам</button>}
    {channel?<><div className="vc-studio">
      <div className="vc-banner">{channel.art?.banner&&<VideoPoster cid="" cover={channel.art.banner} wide/>}</div>
      <div className="vc-head"><div className="vc-icon"><Radio size={32}/></div>
      <div><small>{id===own?"Мой канал":channel.network?"Открытый каталог":"Контакт"} · {id.slice(0,12)}</small>
        <h2 dir="auto">{channel.name}</h2>{channel.bio&&<p dir="auto">{channel.bio}</p>}
        <small>Видео · {byId.get(id)??0} · Сериалы · {seriesGroups(videos.filter(v=>v.source===id)).length}</small>
      </div><AuthorButton id={id} name={channel.name}/></div></div>
      <div className="vh-row vc-sections">{["Все","Фильмы","Сериалы","Клипы"].map(t=>
        <button key={t} className="vh-action" aria-pressed={section===t} onClick={()=>{switchTo(t);more(24);}}>{t}</button>)}
        <select aria-label="Порядок выпусков" value={order} onChange={e=>sortBy(e.target.value)}>
          <option value="recent">Сначала новые</option><option value="oldest">Сначала ранние</option>
          <option value="recommended">По интересам</option>
        </select>
      </div>
      {spotlight&&<div className="vc-focus" data-channel-featured>
        <button type="button" className="vc-preview" onClick={()=>playOne(spotlight)} aria-label="Смотреть закреплённый выпуск">
          <VideoPoster cid={spotlight.item.cid} cover={spotlight.edition?.video.cover}/>
          <span><Play size={24} fill="currentColor"/></span></button>
        <div><small>ВЫБОР АВТОРА</small><h2 dir="auto">{spotlight.edition?.video.title??spotlight.label}</h2>
          <p dir="auto">{spotlight.edition?.video.description}</p>
          <button className="vh-action vh-primary" onClick={()=>playOne(spotlight)}><Play size={16}/>Смотреть</button></div>
      </div>}</>:
      <div className="vh-row"><h2>{id?"Канал недоступен":tab}</h2>
      {!directory&&<select aria-label="Жанр видео" value={genre} onChange={e=>{choose(e.target.value);more(24);}}>
        <option value="">Все жанры</option>{Object.entries(genres).map(([k,g])=><option key={k} value={k}>{g}</option>)}</select>}</div>}
    <details className="vc-options"><summary><Settings2 size={16}/>Настроить ленту и обсуждения</summary>
      {!series&&autoplay}
      <label><input type="checkbox" checked={personal} onChange={()=>change({op:"personal",value:!personal})}/> Персональные рекомендации на устройстве</label>
      {hidden.filter(k=>!k.includes(":")).map(k=><button className="vh-action" key={k} title={k} onClick={()=>change({op:"hide",id:k,undo:true})}>Вернуть · {data.history.find(c=>c.cid===k)?.title??k.slice(-12)}</button>)}
      <Permissions/></details>
    {series&&autoplay}
    {subs&&<div className="vh-row vc-sections">
      <button className="vh-action" aria-pressed={!unread} onClick={()=>onlyNew(false)}>Все выпуски</button>
      <button className="vh-action" data-feed-unread aria-pressed={unread} onClick={()=>onlyNew(true)}>Только новые</button>
      <select value={source} aria-label="Канал подписки" onChange={e=>{focus(e.target.value);more(24);}}>
        <option value="">Все подписки</option>
        {data.following.map(key=><option key={key} value={key}>{authors.get(key)?.name??key.slice(0,12)}</option>)}
      </select>
      <button className="vh-action" data-feed-read disabled={!rows.slice(0,limit).some(row=>fresh.has(videoKey(row)))} onClick={()=>change({op:"readNews",
        items:rows.slice(0,limit).map(r=>({author:r.source,cid:r.clip.cid}))})}>Отметить видимые как прочитанные</button>
    </div>}
    {(directory||subs)&&<details className="vc-list" open={directory||!data.following.length}>
      <summary>{subs?"Управление подписками":"Все каналы"} · {cards.length}</summary>
      <p>Подписки доступны только вам. В ленте появляются обновления подписанных карточек и открытого каталога.</p>
      <div className="vh-channels">{cards.slice(0,limit).map(([key,a])=><article key={key}>
        {a.art?.banner&&<button className="vc-banner" aria-label={"Перейти на канал "+a.name} onClick={()=>visit(key)}><VideoPoster cid="" cover={a.art.banner} wide/></button>}
        <button className="vh-channel" data-video-channel={key} onClick={()=>visit(key)}><Radio size={24}/><span><b dir="auto">{a.name}</b>
          <small>{key===own?"Мой канал":a.network?"Каталог":"Контакт"} · {key.slice(0,10)} · Видео {byId.get(key)??0}</small></span></button>
        <AuthorButton id={key} name={a.name}/></article>)}</div>
      {data.following.filter(key=>!authors.has(key)).map(key=><button key={key} className="vh-action" onClick={()=>change({op:"follow",id:key,value:false})}>Убрать недоступный канал {key.slice(0,8)} <X size={15}/></button>)}</details>}
    {id&&count>1&&<div className="vh-row"><h2>Выпуски</h2>
      <button className="vh-action" onClick={()=>play(rows.map(r=>r.item),0)}><Play size={16}/>Смотреть все · {rows.length}</button></div>}
    {premieres?<>{soon.length>0&&<><h2>Скоро</h2><div className="vh-grid">{soon.slice(0,limit).map(poster)}</div></>}
      {releases.length>0&&<><h2>Уже вышли</h2><div className="vh-grid">{releases.slice(0,limit).map(poster)}</div></>}</>:
      collections?[...genreRows].map(([key,list])=><section className="vc" key={key} data-genre-collection={key}>
        <div className="vh-row"><h2>{genres[key]??"Другие видео"} · {list.length}</h2>
          {list.length>1&&<button className="vh-action" onClick={()=>play(list.map(v=>v.item),0)}><Play size={15}/>Смотреть подряд</button>}
          {!genre&&key&&list.length>4&&<button className="vc-name" onClick={()=>choose(key)}>Все выпуски</button>}
        </div>
        <div className="vh-grid">{list.slice(0,!genre&&key?4:limit).map(v=>card(v))}</div>
      </section>):
      series?groups.slice(0,limit).map(list=>{
      const first=list[0],key=first.source+":"+first.episode!.name;
      const options=[...new Set(list.map(r=>r.episode!.season))];
      const current=options.includes(seasons[key])&&list.some(r=>r.episode!.season===seasons[key]&&filter(r))?seasons[key]:0;
      const selected=current?list.filter(r=>r.episode!.season===current):list;
      const items=selected.map(v=>({...v.item,episodeRun:true}));
      return <section key={first.source+":"+first.clip.cid} className="vc" data-video-series>
        <div className="vc-head"><Clapperboard size={28}/><div><h2 dir="auto">{first.episode!.name}</h2>{author(first)}</div>
          {options.length>1&&<select aria-label={"Сезон · "+first.episode!.name} value={current} onChange={e=>pick({...seasons,[key]:Number(e.target.value)})}>
            <option value={0}>Все сезоны</option>
            {options.map(n=><option disabled={!list.some(r=>r.episode!.season===n&&filter(r))} key={n} value={n}>Сезон {n}</option>)}
          </select>}
          <button className="vh-action vh-primary" onClick={()=>play(items,0)}><Play size={15}/>По порядку · {items.length}</button>
          {items.length>1&&download(items)}</div>
        <div className="vh-grid">{selected.map(row=>card(row))}</div></section>;
    }):!directory&&<div className="vh-grid">{rows.slice(0,limit).map(v=>card(v))}</div>}
    {!count&&<p>{query||genre?"Ничего не найдено. Измените поиск или жанр.":series?"Серии появятся здесь, когда автор добавит эпизоды в видеоканал.":subs&&unread?"Все новые выпуски просмотрены.":premieres?"Здесь появятся подписанные премьеры видеоканалов.":subs?"Откройте «Каналы» и выберите, за кем следить.":id?"Сейчас нет доступных видео этого канала.":"Здесь появятся видео из доступных публикаций."}</p>}
    {resultSize>limit&&<button className="vh-action" onClick={()=>more(limit+24)}>Показать ещё</button>}
  </section>;
}
