import {useState} from "react";
import {ArrowLeft,ArrowRight,Check,Clock3,Film,Play,Radio} from "lucide-react";
import {highlights,videoKey,type VideoRow} from "../core/communities/videoCatalogue";
import {videoGenres} from "../core/communities/waveList";
import type {Change,Shelf} from "../core/sites/movieShelf";
import {HoverPoster} from "./FilmPage";
import {VideoPoster} from "./VideoPublisher";
import "./cinemaHome.css";

type Props={rows:VideoRow[];data:Shelf;change:(action:Change)=>void;visit:(id:string)=>void;
  info:(row:VideoRow)=>void;play:(row:VideoRow)=>void;preview:(row:VideoRow)=>void;name:(id:string)=>string};
const genres:Record<string,string>=videoGenres;
function title(row:VideoRow){
  return row.episode?.name??row.edition?.video.title??row.label;
}
function reason(row:VideoRow){
  if(row.reason==="Похожий жанр")return "По вашим интересам";
  if(row.reason==="Знакомый канал")return "Вы смотрели этот канал";
  return row.reason;
}
export function CinemaHome({rows,data,change,visit,play,preview,name,info}:Props){
  const [picked,select]=useState("");
  const pool=highlights(rows,data);
  if(!pool.length)return null;
  const index=Math.max(0,pool.findIndex(v=>videoKey(v)===picked));
  const lead=pool[index],v=lead.edition?.video,cid=lead.clip.cid,ep=lead.episode;
  const later=data.later?.some(c=>c.cid===cid)??false;
  const personal=data.interests?.personal!==false;
  const byStars=personal&&rows.some(r=>r.reason==="По вашим оценкам");
  const hasHistory=personal&&pool.some(v=>v.fromHistory||v.reason==="По вашим оценкам");
  const picks=personal?rows.filter(v=>(v.fromHistory||v.reason==="По вашим оценкам")&&!pool.some(p=>p.clip.cid===v.clip.cid)).slice(0,6):[];
  const genre=genres[lead.genre??""];
  const badge=ep?"Сезон "+ep.season+" · Серия "+ep.number:lead.kind==="short"?"Клип":"Фильм";
  const move=(step:number)=>select(videoKey(pool[(index+step+pool.length)%pool.length]));
  return <section className="vh-cinema" aria-label="В центре внимания" data-cinema-home={cid}>
    <div className="vh-marquee">
      <div className="vh-backdrop" key={cid}><VideoPoster cover={v?.cover} cid={cid}/></div>
      <div className="vh-bill">
        <div className="vh-eyebrow"><Film size={15}/> ALT / КИНО <span/> {personal?reason(lead):"В центре внимания"}</div>
        <div className="vh-heading" aria-live="polite">
          <h1 dir="auto">{title(lead)}</h1>
          {ep&&<bdi>{ep.title}</bdi>}
        </div>
        <div className="vh-credit"><button type="button" onClick={()=>visit(lead.source)}><Radio size={15}/><bdi>{name(lead.source)}</bdi></button>
          <span>{badge}</span>{genre&&<span>{genre}</span>}</div>
        {v?.description&&<p dir="auto">{v.description}</p>}
        <div className="vh-show-buttons">
          <button type="button" className="vh-play-feature" data-feature-play onClick={()=>play(lead)}>
            <Play size={16} fill="currentColor"/>{lead.progress?"Продолжить":"Смотреть"}</button>
          <button type="button" data-feature-info onClick={()=>info(lead)}>{ep?"О сериале":lead.kind==="short"?"О клипе":"О фильме"}</button>
          {v?.trailer&&!data.interests?.hidden.includes(v.trailer)&&
            <button type="button" onClick={()=>preview(lead)}>Трейлер</button>}
          <button type="button" aria-pressed={later} data-feature-later disabled={!later&&(data.later?.length??0)>=200}
            title={!later&&(data.later?.length??0)>=200?"В списке уже 200 видео":"Посмотреть позже"}
            onClick={()=>change({op:"later",clip:lead.clip,value:!later})}>
            {later?<Check size={17}/>:<Clock3 size={17}/>}{later?"В списке":"Позже"}</button>
        </div>
      </div>
      {pool.length>1&&<div className="vh-marquee-nav">
        <span>{String(index+1).padStart(2,"0")} / {String(pool.length).padStart(2,"0")}</span>
        <button type="button" aria-label="Предыдущий выпуск витрины" onClick={()=>move(-1)}><ArrowLeft size={18}/></button>
        <button type="button" aria-label="Следующий выпуск витрины" onClick={()=>move(1)}><ArrowRight size={18}/></button>
      </div>}
    </div>
    {pool.length>1&&hasHistory&&<h2>{byStars?"По вашим вкусам":"На основе истории"}</h2>}
    {pool.length>1&&<div className="vh-strip" aria-label="Выбор выпуска">
      {pool.map(row=><button type="button" key={videoKey(row)} data-feature-choice={row.clip.cid}
        data-history-pick={personal&&row.fromHistory?row.clip.cid:undefined} aria-pressed={row===lead}
        onClick={()=>select(videoKey(row))}>
        <div><HoverPoster row={row}/>
          {!!row.progress&&<progress value={row.progress} max={1} aria-label="Просмотрено"/>}</div>
        <strong dir="auto">{title(row)}</strong>
        <small dir="auto">{row.episode?"С"+row.episode.season+" · "+row.episode.number+" — "+row.episode.title:name(row.source)}</small>
        {personal&&(row.fromHistory||row.reason==="По вашим оценкам")&&<small className="vh-because">{row.reason}</small>}
      </button>)}
    </div>}
    {!!picks.length&&<section className="vh-personal">
      <h2>{hasHistory?"Ещё по вашим интересам":byStars?"По вашим оценкам":"На основе истории"}</h2>
      <div className="vh-strip">
        {picks.map(row=><button type="button" key={videoKey(row)} data-history-pick={row.clip.cid} onClick={()=>play(row)}>
          <div><HoverPoster row={row}/></div>
          <strong dir="auto">{row.label}</strong><small>{row.reason}</small>
        </button>)}
      </div>
    </section>}
  </section>;
}
