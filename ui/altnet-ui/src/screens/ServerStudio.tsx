import {useLayoutEffect,useState,type FormEvent,type CSSProperties} from "react";
import {ArrowDown,ArrowUp,CalendarDays,Check,ChevronRight,FolderTree,Palette,ShieldCheck,UsersRound,Flag,LockKeyhole} from "lucide-react";
import {auditName,badges,patrolAllowed,capabilities,colors,initialServer,kinds,moods,powers,visible,type Badge,type Look,type Power,type Server,type ServerChange,type ServerRequest} from "../core/communities/server";
import {roles,type Board,type Channel,type Hosted} from "../core/communities/rooms";
import type {ProfileView} from "../core/identity/accountService";
import "./serverStudio.css";

const format=(t:number)=>new Date(t).toLocaleString("ru-RU",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
const inputDate=(t:number)=>new Date(t-new Date(t).getTimezoneOffset()*60000).toISOString().slice(0,16);
const style=(tone:number)=>({"--swatch":colors[tone]} as CSSProperties);
const submit=(fn:(data:FormData)=>void)=>(e:FormEvent<HTMLFormElement>)=>{e.preventDefault();fn(new FormData(e.currentTarget));};
const text=(d:FormData,k:string)=>String(d.get(k)??"").trim();
type Save=(c:ServerChange,done?:()=>void)=>void;
type Props={room:Hosted;board?:Board;owner:ProfileView;admin:boolean;connected:boolean;now:number;busy:boolean;selected:number;
  save:Save;send:(channel:number,r:ServerRequest,done?:()=>void)=>void;visit:(id:number)=>void};
const baseRole:Badge={id:0,name:"",tone:0,allow:["post","files"]};
const tabNames={agenda:"Афиша",roles:"Роли",people:"Участники",channels:"Категории",safety:"Модерация",style:"Оформление"};
const tabIcons={agenda:CalendarDays,roles:ShieldCheck,people:UsersRound,channels:FolderTree,safety:Flag,style:Palette};
type Tab=keyof typeof tabNames;
function Swatches({tone,pick}:{tone:number;pick:(n:number)=>void}){
  return <div className="sv-swatches">{colors.map((c,i)=><button type="button" key={c} style={style(i)} aria-label={"Оттенок "+(i+1)}
    aria-pressed={tone===i} onClick={()=>pick(i)}>{tone===i&&<Check size={16}/>}</button>)}</div>;
}
export function Art({look,poster=false}:{look:Look;poster?:boolean}){
  const paths=[
    "M0 85Q80 13 160 60T360 40V100H0Z","M0 60Q140 140 360 28V100H0Z",
    "M0 60L65 14 112 56 160 29 201 78 233 48 266 63 312 30 360 67V100H0Z",
    "M0 78Q45 21 90 55T180 55T270 55T360 55V100H0Z"
  ];
  return <svg className="sv-art" viewBox={poster?"147 0 170 96":"0 0 360 96"} preserveAspectRatio="xMidYMid slice" style={style(look.tone)} aria-hidden="true">
    <g fill="currentColor">
      <circle cx="263" cy="47" r="32" opacity=".14"/><circle cx="263" cy="47" r="24"/>
      {[28,49,61].map(n=><ellipse key={n} cx="263" cy="47" rx={n*1.65} ry={n*.42} transform="rotate(-16 263 47)" stroke="currentColor" strokeWidth=".7" fill="none" opacity=".45"/>)}
      <path d={paths[look.mood]} fill="#192530"/><path d={paths[look.mood]} opacity=".32"/>
      <path d={paths[(look.mood+1)%4]} transform="translate(0 22)" fill="#101c29"/>
      <path d="M25 14l2 5 5 2-5 2-2 5-2-5-5-2 5-2zM152 21l1 3 3 1-3 1-1 3-1-3-3-1 3-1zM310 65l2 4 4 2-4 2-2 4-2-4-4-2 4-2z"/>
      <path className="cm-trail" d="M-5 45Q45 2 110 50T240 50T370 38" stroke="currentColor" fill="none" strokeDasharray="2 5"/>
    </g>
  </svg>;
}
function Design({look,save}:{look:Look;save:Save}){
  const [tone,pick]=useState(look.tone),[mood,set]=useState(look.mood);
  return <form className="sv-form" onSubmit={submit(d=>save({type:"look",look:{mood,tone,about:text(d,"about"),rules:text(d,"rules")}}))}>
    <Art look={{...look,tone,mood}}/>
    <div className="sv-line">{moods.map((name,i)=><button type="button" className="cm-btn" key={name} onClick={()=>set(i)} aria-pressed={mood===i}>{name}</button>)}</div>
    <Swatches tone={tone} pick={pick}/>
    <label>О сообществе<input maxLength={160} name="about" defaultValue={look.about}/></label>
    <label>Правила сообщества<input maxLength={300} name="rules" defaultValue={look.rules}/></label>
    <small>Эти настройки видят приглашённые участники. В публичной карточке остаются название, тема и публикация.</small>
    <button className="cm-btn cm-primary">Сохранить оформление</button>
  </form>;
}
function BadgeForm({badge,save}:{badge:Badge;save:Save}){
  const [tone,pick]=useState(badge.tone);
  return <form className="sv-form" onSubmit={submit(d=>save({type:"badge",badge:{id:badge.id,name:text(d,"name"),tone,allow:d.getAll("allow") as Power[]}}))}>
    <label>Название роли<input required name="name" maxLength={28} defaultValue={badge.name} placeholder="Например, Куратор"/></label>
    <Swatches tone={tone} pick={pick}/>
    <div className="sv-checks">{(Object.keys(powers) as Power[]).map(k=><label key={k}>
      <input type="checkbox" name="allow" value={k} defaultChecked={badge.allow.includes(k)}/>{powers[k]}</label>)}</div>
    <button className="cm-btn cm-primary">{badge.id?"Сохранить роль":"Добавить роль"}</button>
    {!!badge.id&&<button type="button" className="cm-btn" onClick={()=>save({type:"forget",id:badge.id})}>Удалить свободную роль</button>}
  </form>;
}
function Roles({s,save}:{s:Server;save:Save}){
  const [id,pick]=useState(0),badge=s.roles.find(r=>r.id===id)??baseRole;
  return <div className="sv-split"><section>
    <strong>Иерархия</strong>
    <p>Сначала учитывается базовая роль. При равных правах старше тот, чья роль выше в списке. Модератор может ограничить только младшего участника.</p>
    {s.roles.map((b,i)=><div className="sv-rank" key={b.id} data-sv-role>
      <button className="cm-btn" onClick={()=>pick(b.id)} aria-pressed={b.id===id}><i style={style(b.tone)}/>{b.name}</button>
      {([-1,1] as const).map(step=><button className="cm-btn" disabled={!s.roles[i+step]} key={step} onClick={()=>save({type:"order",id:b.id,step})}
        aria-label={b.name+(step===1?" ниже":" выше")}>{step===1?<ArrowDown size={16}/>:<ArrowUp size={16}/>}</button>)}
    </div>)}
    <button className="an-text-action" onClick={()=>pick(0)}>+ Новая роль</button>
    <p>При назначении нескольких ролей права складываются в пределах базовой роли. Для отправки файлов нужна и запись в канал.</p>
  </section><BadgeForm key={badge.id+":"+s.rev} badge={badge} save={save}/></div>;
}
type OwnerProps={s:Server;room:Hosted;save:Save;name:(epoch:number)=>string};
function People({s,room,save,name}:OwnerProps){
  return <section className="sv-list">
    <p>Базовую роль можно изменить ниже, в разделе «Доступ по приглашению». Проверьте назначенные здесь права перед повышением участника.</p>
    {room.members.filter(m=>m.role!=="removed").map(m=><details key={m.epoch} data-sv-member>
      <summary><bdi>{name(m.epoch)}</bdi> · {roles[m.role]} {badges(s,m).map(b=><span className="sv-chip" key={b.id} style={style(b.tone)}>{b.name}</span>)}</summary>
      <small>Доступны каналы · {room.channels.filter(c=>visible(room,m,c)).map(c=>"#"+c.name).join(", ")}</small>
      <p>Права · {capabilities(s,m).map(k=>powers[k]).join(", ")||"Только чтение"}</p>
      <form className="sv-form" key={s.rev} onSubmit={submit(d=>save({type:"assign",epoch:m.epoch,roles:d.getAll("role").map(Number)}))}>
        <div className="sv-checks">{s.roles.map(b=><label key={b.id}>
          <input type="checkbox" name="role" value={b.id} defaultChecked={badges(s,m).includes(b)}/>{b.name}</label>)}</div>
        {!!s.roles.length&&<button className="cm-btn cm-primary">Применить роли</button>}
      </form>
    </details>)}
  </section>;
}
function Gate({s,id}:{s:Server;id:number}){
  return <label>Роль для входа<select name="gate" defaultValue={id}><option value={0}>Без дополнительного ограничения</option>
    {s.roles.map(b=><option key={b.id} value={b.id}>{b.name} и выше</option>)}</select></label>;
}
function Categories({s,room,save,selected}:OwnerProps&{selected:number}){
  const [id,pick]=useState(0),[channel,choose]=useState(selected);
  const c=s.categories.find(x=>x.id===id),r=s.routes.find(x=>x.channel===channel);
  return <div className="sv-split">
    <section>
      <div className="sv-line"><button className="cm-btn" onClick={()=>pick(0)} aria-pressed={!c}>+ Категория</button>
        {s.categories.map(x=><button key={x.id} onClick={()=>pick(x.id)} aria-pressed={id===x.id} className="cm-btn">{x.name}</button>)}</div>
      <form className="sv-form" key={id+":"+s.rev} onSubmit={submit(d=>save({type:"category",category:{id:c?.id??0,name:text(d,"title"),gate:Number(d.get("gate"))}}))}>
        <label>Название категории<input required name="title" maxLength={32} defaultValue={c?.name}/></label>
        <Gate id={c?.gate??0} s={s}/>
        <button className="cm-btn">{c?"Обновить категорию":"Создать категорию"}</button>
        {c&&<button className="an-text-action" type="button" onClick={()=>save({type:"uncategorize",id})}>Удалить пустую категорию</button>}
      </form>
    </section>
    <section>
      <label>Настроить канал<select value={channel} onChange={e=>choose(Number(e.target.value))}>{room.channels.map(x=><option value={x.id} key={x.id}>#{x.name}</option>)}</select></label>
      <form className="sv-form" key={channel+":"+s.rev} onSubmit={submit(d=>save({type:"route",route:{channel,category:Number(d.get("category")),
        gate:Number(d.get("gate")),locked:d.has("locked"),slow:Number(d.get("slow"))}}))}>
        <label>Раздел канала<select name="category" defaultValue={r?.category??0}><option value={0}>Без категории</option>
          {s.categories.map(x=><option value={x.id} key={x.id}>{x.name}</option>)}</select></label>
        <Gate s={s} id={r?.gate??0}/>
        <label>Пауза между записями, сек.<input type="number" min={0} max={3600} required name="slow" defaultValue={r?.slow??0}/></label>
        <label className="sv-inline"><input type="checkbox" defaultChecked={r?.locked} name="locked"/>Публикует только владелец</label>
        <small>Действуют все ограничения канала и категории. Общий канал открыт всем участникам.</small>
        <button className="cm-btn cm-primary">Сохранить канал</button>
      </form>
    </section>
  </div>;
}

function Safety({s,room,save,name}:OwnerProps){
  const members=room.members.filter(m=>m.role!=="removed");
  return <div className="sv-grid">
    <section>
      <form className="sv-form sv-defense" data-sv-defense key={s.rev} onSubmit={submit(d=>save({type:"defense",strict:d.get("spam")==="strict",autonomous:d.has("autonomous")}))}>
        <h3><ShieldCheck size={18}/> Защита сервера</h3>
        <label>Антиспам<select name="spam" defaultValue={s.strict?"strict":"normal"}>
          <option value="normal">Обычный · до 20 за 10 секунд</option>
          <option value="strict">Строгий · до 10 за 10 секунд</option>
        </select></label>
        <small>Пауза на 5 минут за превышение лимита или 3 одинаковых сообщения за 30 секунд. В строгом режиме хватит двух.</small>
        <label className="sv-inline"><input type="checkbox" name="autonomous" defaultChecked={s.autonomous}/>Модерация без владельца</label>
        <small>При взаимном хранении модераторы могут скрывать записи и ограничивать авторов. Допуск действует 48 часов. Отзыв прав вступит в силу после синхронизации.</small>
        <button className="cm-btn cm-primary">Применить защиту</button>
      </form>
      <h3>Жалобы · {s.cases.length}</h3>
      {!s.cases.length&&<p>Новых обращений нет. Текст жалоб виден только владельцу.</p>}
      {s.cases.map(c=>{
        const post=room.posts.find(p=>p.id===c.post);
        return <div className="sv-case" key={c.id}>
          <small>{name(c.by)} · {format(c.id)}</small><p>{c.reason}</p>
          <blockquote>{post?.author} · {post?.text}</blockquote>
          <div className="sv-line"><button className="cm-btn" onClick={()=>save({type:"resolve",id:c.id,erase:false})}>Оставить запись</button>
            <button className="cm-btn" onClick={()=>save({type:"resolve",id:c.id,erase:true})}>Удалить запись</button></div>
        </div>;
      })}
      {!!members.length&&<form className="sv-form" onSubmit={submit(d=>save({type:"restrict",epoch:Number(d.get("epoch")),minutes:Number(d.get("minutes")),reason:text(d,"reason")}))}>
        <h3>Режим чтения</h3>
        <label>Участник<select name="epoch">{members.map(m=><option key={m.epoch} value={m.epoch}>{name(m.epoch)}</option>)}</select></label>
        <label>Срок<select name="minutes"><option value="10">10 минут</option><option value="60">Час</option><option value="1440">Сутки</option>
          <option value="10080">Неделя</option><option value="43200">30 дней</option><option value="0">Снять ограничение</option></select></label>
        <label>Основание<input name="reason" maxLength={120} required/></label>
        <button className="cm-btn cm-primary">Применить</button>
      </form>}
      {s.seats.filter(x=>x.until>Date.now()).map(x=><p key={x.epoch}>{name(x.epoch)} · до {format(x.until)}</p>)}
    </section>
    <section><h3>Журнал владельца</h3>
      <div className="sv-audit">{[...s.audit].reverse().map(a=><div key={a.at}>
        <small>{format(a.at)} · {a.action==="spam"?"Антиспам":name(a.actor)}</small><strong>{auditName(a.action)}</strong>
        {!!a.object&&<small>{a.action==="mute"||a.action==="spam"||a.action==="restrict"||a.action==="assign"?name(a.object):
          a.action==="category"&&a.note?null:a.action==="route"?room.channels.find(c=>c.id===a.object)?.name||"№ "+a.object:"№ "+a.object}</small>}
        {a.note&&<span>{a.note}</span>}
      </div>)}</div>
    </section>
  </div>;
}

function Agenda({s,room,save,selected,admin,board,send,visit,connected,now}:Props&{s:Server}){
  const [id,choose]=useState<number>();
  const channels=admin?room.channels:board?.channels??[];
  const items=admin?s.events.map(e=>({...e,count:e.guests.length,going:e.guests.includes(0),manage:true})):board?.portal?.events??[];
  const prev=id?items.find(e=>e.id===id):undefined;
  const create=admin||connected&&board?.portal?.allow.includes("events");
  function request(channel:number,r:Extract<ServerRequest,{type:"schedule"|"cancel"|"rsvp"}>){
    const done=r.type==="schedule"?()=>choose(undefined):undefined;
    if(admin)save({type:"event",channel,request:r},done);else send(channel,r,done);
  }
  return <div className="sv-list">
    <div className="sv-line"><h3>Мероприятия</h3>
      {create&&<button className="cm-btn" data-sv-new onClick={()=>choose(id===undefined?0:undefined)}>{id===undefined?"+ Запланировать":"Закрыть форму"}</button>}
    </div>
    {!admin&&!connected&&<small>Для участия подключитесь к чату. Ответы придут после сверки с владельцем.</small>}
    {create&&id!==undefined&&(id===0||prev)&&<form className="sv-form" data-sv-compose key={id} onSubmit={submit(d=>{
      const event={title:text(d,"title"),kind:Number(d.get("kind")),start:new Date(text(d,"start")).getTime(),duration:Number(d.get("duration")),detail:text(d,"detail")};
      if(id)save({type:"revise",id,event},()=>choose(undefined));else request(Number(d.get("channel")),{type:"schedule",event});
    })}>
      <label>Название<input name="title" defaultValue={prev?.title} placeholder="Вечер короткометражек" maxLength={64} required/></label>
      <div className="sv-fields">
        <label>Формат<select name="kind" defaultValue={prev?.kind}>{kinds.map((k,i)=><option value={i} key={k}>{k}</option>)}</select></label>
        <label>Канал<select name="channel" disabled={!!prev} defaultValue={prev?.channel??selected}>{channels.map(c=><option value={c.id} key={c.id}>#{c.name}</option>)}</select></label>
        <label>Местное время<input type="datetime-local" name="start" min={inputDate(now+60000)} max={inputDate(now+365*86400000)} defaultValue={inputDate(prev?.start??now+3600000)} required/></label>
        <label>Минут<input type="number" min={5} max={1440} required name="duration" defaultValue={prev?.duration??60}/></label>
      </div>
      <label>Подробности<input name="detail" maxLength={120} defaultValue={prev?.detail}/></label>
      <small>{prev?"После изменения участникам нужно будет подтвердить участие заново.":"Событие увидят только те, кому открыт канал. Список гостей остаётся у владельца."}</small>
      <button className="cm-btn cm-primary">{id?"Обновить встречу":admin?"Добавить на афишу":"Отправить владельцу"}</button>
    </form>}
    {!items.length&&id===undefined&&<p>Здесь появятся встречи, кинопоказы и трансляции ваших каналов.</p>}
    <div className="sv-events">{[...items].sort((a,b)=>a.start-b.start).map(e=>{
      const session=e.programme?.started;
      const showing=session&&(admin?room.cinema:board?.cinema)?.session===session;
      const over=e.cancelled||e.start+e.duration*60000<=now;
      const status=e.cancelled?"Отменено":showing?"Идёт показ":over?"Завершено":session?"Показ закрыт":
        now<e.start?format(e.start):e.programme?"Ожидает запуска":"Идёт сейчас";
      const date=new Date(e.start);
      return <section data-sv-event={e.id} key={e.id} className="sv-event" data-over={over}>
        {items.length===1&&<div className="sv-poster"><Art poster look={admin?s.look:board!.portal!.look}/></div>}
        <div className="sv-date">{date.getDate()}<small>{date.toLocaleString("ru-RU",{month:"short"})}</small></div>
        <div><small>{kinds[e.kind]} · {status} · {e.duration} мин</small>
          <h3>{e.title}</h3>{e.detail&&<p>{e.detail}</p>}
          <button className="an-text-action" onClick={()=>visit(e.channel)}>{e.programme?"В кинозал · ":""}#{channels.find(c=>c.id===e.channel)?.name}<ChevronRight size={14}/></button>
          <div className="sv-line"><UsersRound size={15}/><span data-sv-count>{e.count}</span>
            {!over&&!session&&(admin||connected)&&<button className="cm-btn" data-sv-going aria-pressed={e.going}
              onClick={()=>request(e.channel,{type:"rsvp",id:e.id,version:e.version,going:!e.going})}>{e.going?<><Check size={16}/>Пойду</>:"Участвовать"}</button>}
            {!over&&admin&&!e.programme&&<button className="an-text-action" onClick={()=>choose(e.id)}>Изменить</button>}
            {!over&&!e.programme?.started&&e.manage&&(admin||connected)&&<button className="an-text-action" onClick={()=>request(e.channel,{type:"cancel",id:e.id,version:e.version})}>Отменить встречу</button>}
            {over&&!showing&&admin&&<button className="an-text-action" onClick={()=>save({type:"clearEvent",id:e.id})}>Убрать с афиши</button>}
          </div>
        </div>
      </section>;
    })}</div>
  </div>;
}
export function ServerStudio(props:Props&{agenda?:{channel:number}}){
  const {room,board,admin,save,owner,selected,busy}=props;
  const [tab,open]=useState<Tab|undefined>(props.agenda?"agenda":undefined);
  useLayoutEffect(()=>{ if(props.agenda)open("agenda"); },[props.agenda]);
  const s=room.server??initialServer(room.seq);
  const look=admin?s.look:board?.portal?.look;
  if(!look)return null;
  const name=(epoch:number)=>{
    const g=room.members.find(m=>m.epoch===epoch);
    if(!epoch)return owner.callsign;
    return g?(owner.contacts.find(c=>c.id===g.id)?.callsign??"Участник")+" · "+g.device.slice(0,6):"Бывший участник";
  };
  const ctx={s,room,save,name};
  return <fieldset className="sv-panel" disabled={busy} style={style(look.tone)} aria-label="Сообщество">
    {look.about&&<p data-sv-about>{look.about}</p>}
    {!!board?.portal?.badges.length&&<div className="sv-line">{board.portal.badges.map(b=><span className="sv-chip" style={style(b.tone)} key={b.name}>{b.name}</span>)}</div>}
    {look.rules&&<details><summary>Правила сообщества</summary><p>{look.rules}</p></details>}
    <div className="sv-tabs">{(Object.keys(tabNames) as Tab[]).filter(t=>admin||t==="agenda").map(t=>{
      const Icon=tabIcons[t],n=t==="agenda"?(admin?s.events:board?.portal?.events)?.length:t==="safety"?s.cases.length:0;
      return <button type="button" className="cm-btn" key={t} data-sv-tab={t} aria-expanded={t===tab} onClick={()=>open(t===tab?undefined:t)}>
        <Icon size={16}/>{tabNames[t]}{!!n&&<b>{n}</b>}</button>;
    })}</div>
    {tab&&<div className="sv-body" key={tab}>
      {tab==="agenda"&&<Agenda {...props} s={s} visit={ch=>{props.visit(ch);open(undefined);}}/>}
      {admin&&tab==="style"&&<Design look={look} save={save}/>}
      {admin&&tab==="roles"&&<Roles s={s} save={save}/>}
      {admin&&tab==="people"&&<People {...ctx}/>}
      {admin&&tab==="channels"&&<Categories {...ctx} selected={selected}/>}
      {admin&&tab==="safety"&&<Safety {...ctx}/>}
    </div>}
  </fieldset>;
}

export function DutyActions({board,channel,subject,id,now,send,busy}:{board:Board;channel:number;subject:number;id:number;now:number;send:(r:ServerRequest)=>void;busy:boolean}){
  const expires=board.portal?.duty?.expires;
  if(!expires||expires<=now)return null;
  const actions=(["mute","erase"] as const).flatMap(act=>{
    const r={type:"patrol" as const,act,subject,id:act==="mute"?0:id,end:Math.min(expires,now+(act==="mute"?3600000:48*3600000))};
    return patrolAllowed(board,board.epoch,channel,r,now,now)?[r]:[];
  });
  if(!actions.length)return null;
  return <details className="sv-duty"><summary><ShieldCheck size={15}/> Модерация без владельца</summary>
    <small>Участники взаимного хранения получат только команду. Окончательное решение проверит владелец, когда вернётся в сеть.</small>
    <div className="sv-line">{actions.map(r=><button type="button" className="cm-btn" key={r.act} disabled={busy}
      onClick={()=>send(r)}>{r.act==="mute"?"Только чтение до "+format(r.end):"Скрыть и запросить удаление"}</button>)}</div>
  </details>;
}
export function ServerPost({board,id,send,busy}:{board:Board;id:number;send:(r:ServerRequest)=>void;busy:boolean}){
  const p=board.portal;if(!p)return null;
  return <details><summary><Flag size={14}/> Сообщить или принять меры</summary>
    <form className="sv-form" onSubmit={e=>{const action=(e.nativeEvent as SubmitEvent).submitter?.getAttribute("name");e.preventDefault();
      const reason=text(new FormData(e.currentTarget),"reason");
      if(action==="mute")send({type:"mute",id,minutes:60,reason});
      else send({type:action==="erase"?"erase":"report",id,reason});}}>
      <label>Причина<input name="reason" maxLength={120} required/></label>
      <div className="sv-line"><button className="cm-btn" disabled={busy} name="report">Пожаловаться владельцу</button>
        {p.targets.includes(id)&&p.allow.includes("erase")&&<button className="cm-btn" disabled={busy} name="erase">Удалить запись</button>}
        {p.targets.includes(id)&&p.allow.includes("mute")&&<button className="cm-btn" disabled={busy} name="mute">Только чтение на час</button>}
      </div>
    </form>
  </details>;
}
export function ChannelNav({channels,channel,config,visit}:{channels:Channel[];channel?:Channel;config?:Server|Board["portal"];visit:(id:number)=>void}){
  const cats=[{id:0,name:"Каналы"},...config?.categories??[]];
  return <nav aria-label="Выбор канала">{cats.map(cat=>{
    const rows=channels.filter(c=>(config?.routes.find(x=>x.channel===c.id)?.category??0)===cat.id);
    return rows.length?<div className="sv-category" key={cat.id}>
      {cats.length>1&&<small>{cat.name}</small>}
      {rows.map(c=><button type="button" className="cm-btn" key={c.id} data-room-channel={c.id}
        aria-pressed={c===channel} title={roles[c.min]} onClick={()=>visit(c.id)}>
        {c.min==="reader"?<span>#</span>:<LockKeyhole size={15}/>}<bdi>{c.name}</bdi>
      </button>)}
    </div>:null;
  })}</nav>;
}
