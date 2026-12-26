import type {Showtime} from "../core/communities/travel";
import {CalendarDays,ChevronLeft,ChevronRight,Clock3} from "lucide-react";
import {releaseAt,videoKey,type VideoRow} from "../core/communities/videoCatalogue";
import {episodeOf,showKey} from "../core/sites/filmJournal";
import type {Shelf} from "../core/sites/movieShelf";
import {HoverPoster} from "./FilmPage";
import "./filmPlans.css";

export type CalendarSelection={month:number;day?:number;mine?:boolean};
const monthOf=(d:Date)=>d.getFullYear()*12+d.getMonth();
const dayOf=(v:VideoRow)=>new Date(releaseAt(v)).getDate();
const local=(ms:number)=>new Date(ms).toLocaleString("ru-RU",{day:"numeric",month:"long",hour:"2-digit",minute:"2-digit"});
export function FilmCalendar({videos,query,data,now,open,value,set,invitations,openHall}:{
  invitations:Showtime[];openHall:(server:string,channel:number)=>void;
  videos:VideoRow[];query:string;data:Shelf;now:number;open:(r:VideoRow)=>void;value?:CalendarSelection;set:(s:CalendarSelection)=>void;
}){
  const today=new Date(now),current=monthOf(today),month=value?.month??current;
  const first=new Date(Math.floor(month/12),month%12,1),offset=(first.getDay()+6)%7;
  const days=new Date(first.getFullYear(),first.getMonth()+1,0).getDate();
  const day=value?.day,mine=value?.mine;
  const shows=new Set(data.shows?.map(showKey));
  const matches=videos.filter(row=>{
    if(!row.edition||!releaseAt(row))return false;
    const episode=episodeOf(row);
    if(mine&&!data.following.includes(row.source)&&!(episode&&shows.has(showKey(episode))))return false;
    return [row.label,row.author,row.episode?.name,row.edition.video.description].join(" ").toLocaleLowerCase("ru").includes(query);
  }).sort((a,b)=>releaseAt(a)-releaseAt(b));
  const upcoming=matches.find(v=>releaseAt(v)>now);
  const rows=matches.filter(v=>monthOf(new Date(releaseAt(v)))===month);
  const selected=day?rows.filter(v=>dayOf(v)===day):rows;
  const plans=invitations.filter(s=>monthOf(new Date(s.start))===month&&(!mine||s.invitation?.going)&&
    [s.title,s.row.name,s.channelName].join(" ").toLocaleLowerCase("ru").includes(query));
  const tickets=plans.filter(s=>!day||new Date(s.start).getDate()===day);
  const go=(m:number,d?:number)=>set({month:m,day:d,mine});
  return <section className="vc fc" data-calendar data-premiere-catalogue tabIndex={-1}>
    <header className="vc-head"><CalendarDays size={28}/><div><h2>Календарь премьер</h2>
      <small>Местное время · Для выпусков без даты премьеры показана дата публикации</small></div>
      <button className="vh-action" aria-pressed={!!mine} onClick={()=>set({month,mine:!mine})}>Мои подписки и сериалы</button></header>
    <div className="fc-layout">
      <aside>
        <div className="fc-month">
          <button aria-label="Предыдущий месяц" disabled={month<=current-1200} onClick={()=>go(month-1)}><ChevronLeft/></button>
          <strong aria-live="polite">{first.toLocaleDateString("ru-RU",{month:"long",year:"numeric"})}</strong>
          <button aria-label="Следующий месяц" disabled={month>=current+1200} onClick={()=>go(month+1)}><ChevronRight/></button>
        </div>
        <div className="fc-grid">
          {["Пн","Вт","Ср","Чт","Пт","Сб","Вс"].map(d=><small key={d}>{d}</small>)}
          {Array.from({length:days},(_,i)=>{
            const n=i+1,count=rows.filter(v=>dayOf(v)===n).length;
            const showCount=plans.filter(s=>new Date(s.start).getDate()===n).length;
            return <button key={n} style={i===0?{gridColumn:offset+1}:undefined} aria-pressed={day===n}
              aria-label={n+" · выпусков "+count+(showCount?" · сеансов "+showCount:"")} data-day={n} aria-current={month===current&&n===today.getDate()?"date":undefined}
              onClick={()=>go(month,day===n?undefined:n)}>{n}{!!(count+showCount)&&<i/>}</button>;
          })}
        </div>
        <div className="vh-row">
          <button className="vc-name" onClick={()=>go(current,today.getDate())}>Сегодня</button>
          <button className="vc-name" onClick={()=>go(month)}>Весь месяц · {rows.length+plans.length}</button>
        </div>
        {upcoming&&<button className="fc-next" data-next-premiere onClick={()=>go(monthOf(new Date(releaseAt(upcoming))),dayOf(upcoming))}>
          <small><Clock3 size={15}/> Ближайшая · {local(releaseAt(upcoming))}</small><bdi>{upcoming.label}</bdi></button>}
      </aside>
      <div className="fc-agenda">
        <h3>{day?new Date(first.getFullYear(),first.getMonth(),day).toLocaleDateString("ru-RU",{day:"numeric",month:"long",weekday:"long"}):"Афиша месяца"} · {selected.length+tickets.length}</h3>
        {tickets.map(s=><button key={s.row.id+":"+s.session} data-calendar-show onClick={()=>openHall(s.row.id,s.channel)}>
          <span><Clock3 size={16}/> <time dateTime={new Date(s.start).toISOString()}>{local(s.start)}</time></span>
          <span><b dir="auto">{s.title}</b><small dir="auto">{s.row.name} · #{s.channelName}</small>
            <small>{s.invitation?.going?"Пойду":"Приглашение"} · {s.invitation?.duration} мин · В кинозал →</small></span>
        </button>)}
        {!selected.length&&!tickets.length&&<p>{query?"По вашему запросу премьер нет.":mine?"В этот период нет выпусков ваших каналов и сериалов.":"Здесь пока нет премьер. Выберите другой день или месяц."}</p>}
        {selected.map(v=><button key={videoKey(v)} data-calendar-film={v.clip.cid} onClick={()=>open(v)}>
          <span className="vh-cover"><HoverPoster row={v}/></span>
          <span><time dateTime={new Date(releaseAt(v)).toISOString()}>{local(releaseAt(v))}{releaseAt(v)>now?" · Скоро":""}</time>
            <b dir="auto">{v.label}</b><small dir="auto">{v.author}</small></span>
        </button>)}
      </div>
    </div>
  </section>;
}
