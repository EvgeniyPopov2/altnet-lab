import {CalendarClock,Check,LockKeyhole,Play} from "lucide-react";
import {leading,playbill,type Reservation} from "../core/communities/cinemaPlan";
import type {Server,Portal,ServerRequest} from "../core/communities/server";

type Props={
  host?:Server;portal?:Portal;channel:number;now:number;busy:boolean;connected:boolean;occupied:boolean;
  connect?:()=>void;pending:number[];request:(r:Extract<ServerRequest,{type:"rsvp"|"cancel"|"cinemaVote"}>)=>void;
  start:(cid:string,planned:Reservation)=>void;
};
const date=new Intl.DateTimeFormat("ru-RU",{weekday:"short",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
export default function ScreeningPlans({host,portal,channel,now,busy,connected,pending,request,start,occupied,connect}:Props){
  const events=host?host.events.map(e=>({...e,going:e.guests.includes(0),count:e.guests.length,
    programme:e.programme&&playbill(e.programme,0)})):portal?.events??[];
  const plans=events.filter(e=>e.channel===channel&&e.programme&&!e.cancelled&&!e.programme.started&&
    now<e.start+e.duration*60000).sort((a,b)=>a.start-b.start);
  if(!plans.length)return null;
  return <section className="show-agenda" aria-label="Сеансы по приглашению">
    {plans.map(e=>{
      const p=e.programme!,due=now>=e.start,winner=leading(p.votes),total=p.votes.reduce((a,b)=>a+b,0);
      const ref={id:e.id,version:e.version},waiting=pending.includes(e.id);
      const disabled=busy||waiting||(!host&&!connected);
      return <article className="show-ticket" data-show-ticket key={e.id}>
        <header><span><LockKeyhole size={14}/>{host?"Закрытый сеанс":"Вас пригласили"}</span>
          <time dateTime={new Date(e.start).toISOString()}><CalendarClock size={15}/>{date.format(e.start)} · {e.duration} мин</time></header>
        <h3 dir="auto">{e.title}</h3>
        <small>Участников · {e.count}{host?" · Приглашено "+host.events.find(x=>x.id===e.id)!.programme!.invited.length:""}</small>
        {p.films.length>1&&<p>{due?"Итоги голосования":total?"Голосуйте до начала сеанса":"Какой фильм посмотрим?"}</p>}
        {p.films.map((f,i)=>{
          const mine=p.mine===i+1,canVote=!due&&p.films.length>1;
          const label=<><span dir="auto">{f.title}</span>
            {mine&&<Check size={17} aria-label="Ваш выбор"/>}
            {p.films.length>1&&<b aria-label={"Голосов "+p.votes[i]}>{p.votes[i]}</b>}</>;
          return <div key={f.cid}>
            {canVote?<button type="button" className="show-choice" aria-pressed={mine} disabled={disabled}
              onClick={()=>request({...ref,type:"cinemaVote",choice:mine?0:i+1})}>
              <i style={{width:(total?100*p.votes[i]/total:0)+"%"}}/>{label}</button>:
              <div className="show-choice" data-winner={i===winner}>{label}{i===winner&&<Play size={16}/>}</div>}
          </div>;
        })}
        {!due&&p.films.length>1&&<small>{p.mine?"Повторное нажатие снимет ваш голос. ":""}При равенстве голосов выбираем первый из лидеров.</small>}
        <details><summary>Ссылки на фильмы</summary>
          {p.films.map(f=><div key={f.cid}><bdi>{f.title}</bdi><code>ipfs://{f.cid}</code></div>)}
        </details>
        {due?<p role="status">{occupied?"Ведущий занят другим показом.":host?"Можно запускать фильм.":"Ждём запуска ведущим. Оставайтесь в канале."}</p>:
          <p>{e.going?"Вы в списке. Напоминания зависят от настроек канала.":"Нажмите «Пойду», чтобы получать напоминания в приложении."}</p>}
        <footer>
          {!due&&<button type="button" className="cm-btn" disabled={disabled} data-show-rsvp aria-pressed={e.going}
            onClick={()=>request({...ref,type:"rsvp",going:!e.going})}>{e.going&&<Check size={15}/>}Пойду</button>}
          {host&&due&&<button type="button" className="cm-btn cm-primary" data-show-start disabled={busy||occupied}
            onClick={()=>start(p.films[winner].cid,ref)}><Play size={15}/>Начать сеанс</button>}
          {host&&<details><summary>Отмена сеанса</summary><button type="button" className="cm-btn" disabled={busy}
            onClick={()=>request({...ref,type:"cancel"})}>Подтвердить отмену</button></details>}
          {waiting&&<small role="status">Ждём подтверждения ведущего</small>}
          {!host&&!connected&&(connect?<button className="cm-btn cm-primary" type="button" disabled={busy} onClick={connect}>Подключить чат для ответа</button>:<small>Проверьте доступ к чату и автодоставку.</small>)}
        </footer>
      </article>;
    })}
  </section>;
}
