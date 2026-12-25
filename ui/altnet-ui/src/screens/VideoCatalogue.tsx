import {useState,type ReactNode} from "react";
import {ArrowLeft,Clapperboard,EyeOff,Play,Radio,Settings2,X} from "lucide-react";
import {forViewer,seriesGroups,type VideoRow,type videoCatalogue} from "../core/communities/videoCatalogue";
import type {QueueClip} from "../core/communities/travel";
import {videoGenres} from "../core/communities/waveList";
import type {Change,Clip,Shelf} from "../core/sites/movieShelf";
import {AuthorButton,Discussion,Permissions} from "./Social";
import {VideoPoster} from "./VideoPublisher";
import "./videoCatalogue.css";

type Props=ReturnType<typeof videoCatalogue>&{tab:string;query:string;id:string;own:string;data:Shelf;
  change:(action:Change)=>void;visit:(id:string)=>void;play:(items:QueueClip[],index:number)=>void;
  download:(items:QueueClip[])=>ReactNode;save:(clip:Clip)=>ReactNode};
const genres:Record<string,string>=videoGenres;
export function VideoCatalogue({authors,videos,tab,query,id,own,data,change,visit,play,download,save}:Props){
  const [seasons,pick]=useState<Record<string,number>>({});
  const [genre,choose]=useState(""),[limit,more]=useState(24);
  const [section,switchTo]=useState("Все");
  const [order,sortBy]=useState("recent");
  const channel=authors.get(id),series=tab==="Сериалы",directory=tab==="Каналы"&&!id,subs=tab==="Подписки";
  const personal=data.interests?.personal!==false,hidden=data.interests?.hidden??[];
  const byId=new Map<string,number>(),seen=new Set<string>();
  for(const row of videos)byId.set(row.source,1+(byId.get(row.source)??0));
  const matches=(...s:(string|undefined)[])=>s.join(" ").toLocaleLowerCase("ru").includes(query);
  const cards=[...authors].filter(([key,a])=>(subs?data.following.includes(key):!a.network||byId.has(key))&&
    matches(a.name,a.bio,key)).sort(([a],[b])=>(byId.get(b)??0)-(byId.get(a)??0));
  const ranked=tab==="Для вас"?forViewer(videos,data):videos;
  const eligible=ranked.filter(v=>(!id||section==="Все"||(section==="Сериалы"?!!v.episode:!v.episode&&v.kind===(section==="Фильмы"?"film":"short")))&&(!id||id===v.source)&&(!subs||data.following.includes(v.source))&&
    (tab!=="Фильмы"||!v.episode&&v.kind==="film")&&(!series||v.episode));
  const filter=(v:VideoRow)=>(!genre||v.genre===genre)&&matches(v.label,v.edition?.video.description,v.tag,v.clip.cid,v.author,authors.get(v.source)?.name,genres[v.genre??""]);
  const rows=eligible.filter(v=>{
    if(!filter(v)||seen.has(v.clip.cid))return false;
    seen.add(v.clip.cid);return true;
  });
  if(id&&order!=="recommended")rows.sort((a,b)=>((b.edition?.issued??0)-(a.edition?.issued??0))*(order==="recent"?1:-1));
  if(id&&order==="recommended")rows.splice(0,rows.length,...forViewer(rows,data));
  const spotlight=id&&!query&&!genre&&section==="Все"?rows.find(r=>r.item.cid===channel?.art?.featured):undefined;
  const groups=series?seriesGroups(eligible).filter(group=>group.some(filter)):[];
  const count=directory?cards.length:series?groups.length:rows.length;
  const fresh=new Set(data.news?.filter(n=>!n.read).map(n=>n.author+":"+n.cid));
  function author(row:VideoRow){
    return <button className="vc-name" onClick={()=>visit(row.source)}><Radio size={16}/><bdi>{authors.get(row.source)?.name}</bdi></button>;
  }
  function card(row:VideoRow,items=[row],index=0){
    const c=row.clip,v=row.edition?.video;
    const preview=v?.trailer&&!hidden.includes(v.trailer)?v.trailer:undefined;
    return <article key={row.source+":"+c.cid} data-video-entry={c.cid}>
      <button className="vh-open" data-video-open={c.cid} onClick={()=>play(items.map(m=>m.item),index)}>
        <span className="vh-cover"><VideoPoster cid={c.cid} cover={v?.cover}/><span><Play size={14} fill="currentColor"/>
          {row.episode?"Сезон "+row.episode.season+" · Серия "+row.episode.number:genres[row.genre??""]??(row.kind==="short"?"Клип":"Фильм")}</span>
          {!!row.progress&&<progress value={row.progress} max={1} aria-label="Просмотрено"/>}</span>
        <b dir="auto">{series?row.episode?.title:row.label}</b>
      </button>
      {v?.description&&<p className="vc-synopsis" dir="auto">{v.description}</p>}
      {preview&&<button className="vc-trailer" onClick={()=>play([{cid:preview,title:"Трейлер · "+v?.title,kind:"short",
        network:true,sourceId:row.source,previewOf:c.cid,edition:row.edition?.issued}],0)}><Play size={14} fill="currentColor"/>Трейлер</button>}
      <div className="vh-row">{!id&&!series&&author(row)}{fresh.has(row.source+":"+c.cid)&&<strong className="vc-new">Новое</strong>}
        {row.tag&&<small>#{row.tag}</small>}<small>{row.reason}</small></div>
      <div className="vh-row">{save(c)}{download([row.item])}
        <button className="vh-action" title="Скрыть из рекомендаций" aria-label={"Скрыть "+row.label} onClick={()=>change({op:"hide",id:c.cid})}><EyeOff size={16}/></button></div>
      <Discussion cid={c.cid}/>
    </article>;
  }
  return <section className="vc" aria-label="Видеокаталог">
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
        <button type="button" className="vc-preview" onClick={()=>play([spotlight.item],0)} aria-label="Смотреть закреплённый выпуск">
          <VideoPoster cid={spotlight.item.cid} cover={spotlight.edition?.video.cover}/>
          <span><Play size={24} fill="currentColor"/></span></button>
        <div><small>ВЫБОР АВТОРА</small><h2 dir="auto">{spotlight.edition?.video.title??spotlight.label}</h2>
          <p dir="auto">{spotlight.edition?.video.description}</p>
          <button className="vh-action vh-primary" onClick={()=>play([spotlight.item],0)}><Play size={16}/>Смотреть</button></div>
      </div>}</>:
      <div className="vh-row"><h2>{id?"Канал недоступен":tab}</h2>
      {!directory&&<select aria-label="Жанр видео" value={genre} onChange={e=>{choose(e.target.value);more(24);}}>
        <option value="">Все жанры</option>{Object.entries(genres).map(([k,g])=><option key={k} value={k}>{g}</option>)}</select>}</div>}
    <details className="vc-options"><summary><Settings2 size={16}/>Настроить ленту и обсуждения</summary>
      <label><input type="checkbox" checked={personal} onChange={()=>change({op:"personal",value:!personal})}/> Персональные рекомендации на устройстве</label>
      {hidden.filter(k=>!k.includes(":")).map(k=><button className="vh-action" key={k} title={k} onClick={()=>change({op:"hide",id:k,undo:true})}>Вернуть · {data.history.find(c=>c.cid===k)?.title??k.slice(-12)}</button>)}
      <Permissions/></details>
    {(directory||subs)&&<>
      <p>Подписки доступны только вам. В ленте появляются обновления подписанных карточек и открытого каталога.</p>
      <div className="vh-channels">{cards.slice(0,limit).map(([key,a])=><article key={key}>
        {a.art?.banner&&<button className="vc-banner" aria-label={"Перейти на канал "+a.name} onClick={()=>visit(key)}><VideoPoster cid="" cover={a.art.banner} wide/></button>}
        <button className="vh-channel" data-video-channel={key} onClick={()=>visit(key)}><Radio size={24}/><span><b dir="auto">{a.name}</b>
          <small>{key===own?"Мой канал":a.network?"Каталог":"Контакт"} · {key.slice(0,10)} · Видео {byId.get(key)??0}</small></span></button>
        <AuthorButton id={key} name={a.name}/></article>)}</div>
      {data.following.filter(key=>!authors.has(key)).map(key=><button key={key} className="vh-action" onClick={()=>change({op:"follow",id:key,value:false})}>Убрать недоступный канал {key.slice(0,8)} <X size={15}/></button>)}</>}
    {id&&count>1&&<div className="vh-row"><h2>Выпуски</h2>
      <button className="vh-action" onClick={()=>play(rows.map(r=>r.item),0)}><Play size={16}/>Смотреть все · {rows.length}</button></div>}
    {series?groups.slice(0,limit).map(list=>{
      const first=list[0],key=first.source+":"+first.episode!.name;
      const options=[...new Set(list.map(r=>r.episode!.season))];
      const current=options.includes(seasons[key])&&list.some(r=>r.episode!.season===seasons[key]&&filter(r))?seasons[key]:0;
      const selected=current?list.filter(r=>r.episode!.season===current):list;
      const items=selected.map(v=>v.item);
      return <section key={first.source+":"+first.clip.cid} className="vc" data-video-series>
        <div className="vc-head"><Clapperboard size={28}/><div><h2 dir="auto">{first.episode!.name}</h2>{author(first)}</div>
          {options.length>1&&<select aria-label={"Сезон · "+first.episode!.name} value={current} onChange={e=>pick({...seasons,[key]:Number(e.target.value)})}>
            <option value={0}>Все сезоны</option>
            {options.map(n=><option disabled={!list.some(r=>r.episode!.season===n&&filter(r))} key={n} value={n}>Сезон {n}</option>)}
          </select>}
          <button className="vh-action vh-primary" onClick={()=>play(items,0)}><Play size={15}/>По порядку · {items.length}</button>
          {items.length>1&&download(items)}</div>
        <div className="vh-grid">{selected.map((row,i)=>card(row,selected,i))}</div></section>;
    }):!directory&&<div className="vh-grid">{rows.slice(0,limit).map(v=>card(v))}</div>}
    {!count&&<p>{query||genre?"Ничего не найдено. Измените поиск или жанр.":series?"Серии появятся здесь, когда автор добавит эпизоды в видеоканал.":subs?"Откройте «Каналы» и выберите, за кем следить.":id?"Сейчас нет доступных видео этого канала.":"Здесь появятся видео из доступных публикаций."}</p>}
    {Math.max(count,subs?cards.length:0)>limit&&<button className="vh-action" onClick={()=>more(limit+24)}>Показать ещё</button>}
  </section>;
}
