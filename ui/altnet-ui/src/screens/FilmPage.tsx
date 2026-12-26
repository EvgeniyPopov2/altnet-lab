import {useEffect,useRef,useState,type ReactNode} from "react";
import {ArrowLeft,ChevronLeft,ChevronRight,Clapperboard,Play} from "lucide-react";
import {relatedFilms,releaseAt,seriesGroups,videoKey,type VideoRow} from "../core/communities/videoCatalogue";
import {videoGenres} from "../core/communities/waveList";
import {VideoPoster} from "./VideoPublisher";
import "./filmPage.css";

const genres:Record<string,string>=videoGenres;

// В превью нет медиаплеера и сетевых запросов. Изображения приходят с подписанной карточкой.
export function HoverPoster({row}:{row:VideoRow}){
  const video=row.edition?.video,frames=video?.stills;
  const [active,hover]=useState(false),[index,set]=useState(-1);
  const target=useRef<HTMLElement>(null);
  useEffect(()=>{
    const button=target.current?.closest("button");
    if(!button)return;
    const start=(event:Event)=>{
      if(event.type==="focus"&&!button.matches(":focus-visible"))return;
      if(event instanceof PointerEvent&&event.pointerType!=="mouse")return;
      if(!window.matchMedia("(prefers-reduced-motion: reduce)").matches)hover(true);
    };
    const stop=()=>{hover(false);set(-1);};
    button.addEventListener("pointerenter",start);
    button.addEventListener("focus",start);
    button.addEventListener("pointerleave",stop);
    button.addEventListener("blur",stop);
    button.addEventListener("click",stop);
    document.addEventListener("visibilitychange",stop);
    return ()=>{
      button.removeEventListener("pointerenter",start);
      button.removeEventListener("focus",start);
      button.removeEventListener("pointerleave",stop);
      button.removeEventListener("blur",stop);
      button.removeEventListener("click",stop);
      document.removeEventListener("visibilitychange",stop);
    };
  },[]);
  useEffect(()=>{
    if(!active)return;
    const count=frames?.length??0;
    const timers=Array.from({length:count+2},(_,i)=>window.setTimeout(()=>set(i>count?-1:i),450+1450*i));
    return ()=>timers.forEach(t=>clearTimeout(t));
  },[active,frames?.length]);
  const frame=frames?.[index];
  return <i className="cf-hover" ref={target} data-hover-frame={frame?index:undefined} aria-hidden="true">
    <VideoPoster cid={row.clip.cid} cover={video?.cover}/>
    {frame&&<i className="cf-still" key={frame}><VideoPoster cid={row.clip.cid} cover={frame}/></i>}
    {!frame&&index>=0&&video?.description&&<i className="cf-brief"><bdi>{video.description}</bdi></i>}
  </i>;
}

type Props={row:VideoRow;rows:VideoRow[];now:number;back:()=>void;backLabel:string;
  open:(row:VideoRow)=>void;play:(row:VideoRow)=>void;actions:ReactNode;by:ReactNode;children:ReactNode};
export function FilmPage({row,rows,now,back,backLabel,open,play,actions,by,children}:Props){
  const v=row.edition?.video,cid=row.clip.cid,ep=row.episode;
  const ready=releaseAt(row)<=now;
  const episodes=ep?seriesGroups(rows).find(list=>list.some(r=>videoKey(r)===videoKey(row)))??[]:[];
  const seasons=Array.from(new Set(episodes.map(r=>r.episode!.season)));
  const [season,choose]=useState(ep?.season);
  const related=relatedFilms(rows,row,now);
  const pictures=[v?.cover,...(v?.stills??[])];
  const [shot,select]=useState(0);
  const title=ep?.name??v?.title??row.label;
  return <section className="vc cf-film" data-premiere-page={cid} data-film-page={cid} tabIndex={-1}>
    <button className="vc-name" onClick={back}><ArrowLeft size={16}/>{backLabel}</button>
    <div className="vc-focus vc-bill">
      <div>
        <div className="vc-preview" data-film-image={shot}>
          <VideoPoster cid={cid} cover={pictures[shot]}/>
        </div>
        {pictures.length>1&&<div className="cf-reel" aria-label="Кадры фильма">
          <button type="button" aria-label="Предыдущий кадр" onClick={()=>select((shot+pictures.length-1)%pictures.length)}><ChevronLeft size={17}/></button>
          {pictures.map((cover,i)=><button type="button" key={i} aria-pressed={i===shot} aria-label={i?"Кадр "+i:"Обложка"} onClick={()=>select(i)}>
            <VideoPoster cid={cid} cover={cover}/></button>)}
          <button type="button" aria-label="Следующий кадр" onClick={()=>select((shot+1)%pictures.length)}><ChevronRight size={17}/></button>
        </div>}
      </div>
      <div>
        <small>{ready?"ВЫШЛО":"СКОРО"} · {genres[row.genre??""]??(ep?"Сериал":"Видео")}</small>
        <h1 dir="auto">{title}</h1>
        {ep&&<strong>Сезон {ep.season} · Серия {ep.number} · <bdi>{ep.title}</bdi></strong>}
        <div className="vh-row cf-by">{by}</div>
        <p dir="auto">{v?.description||"Автор пока не добавил описание."}</p>
        {!!v?.cast?.length&&<div className="cf-cast" data-film-credits>
          <strong>В ролях</strong>{v.cast.map(name=><bdi key={name}>{name}</bdi>)}
        </div>}
        {actions}
      </div>
    </div>
    {ep&&<section className="cf-series" data-film-seasons>
      <div className="vh-row"><Clapperboard size={20}/><h2>Серии</h2>
        <select aria-label="Выбрать сезон" value={season} onChange={event=>choose(Number(event.target.value))}>
          {seasons.map(n=><option key={n} value={n}>Сезон {n}</option>)}
        </select></div>
      {episodes.filter(r=>r.episode!.season===season).map(r=>{
        const current=videoKey(r)===videoKey(row);
        return <div key={videoKey(r)} className="cf-episode" aria-current={current?"true":undefined}>
          <button type="button" onClick={()=>open(r)} disabled={current} data-film-episode={r.clip.cid}>
            <div><HoverPoster row={r}/></div>
            <bdi>{r.episode!.number} · {r.episode!.title}</bdi>
          </button>
          {releaseAt(r)<=now?<button className="vh-action" onClick={()=>play(r)} aria-label={"Смотреть серию "+r.episode!.number}><Play size={16}/></button>:<small>Скоро</small>}
        </div>;
      })}
    </section>}
    {!!related.length&&<section className="cf-related">
      <h2>{row.kind==="short"?"Похожие клипы":"Похожие фильмы"}</h2>
      <div className="vh-strip">{related.map(({row:r,reason})=>
        <button type="button" key={videoKey(r)} onClick={()=>open(r)} data-similar-film={r.clip.cid}>
          <div><HoverPoster row={r}/></div>
          <strong dir="auto">{r.episode?.name??r.label}</strong><small>{reason}</small>
        </button>)}</div>
    </section>}
    {children}
  </section>;
}
