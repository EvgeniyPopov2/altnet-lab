import {lazy,Suspense,useEffect,useState,type ReactNode} from "react";
import {Activity,Battery,ChevronDown,Cpu,Gauge,ArrowDownLeft,ArrowUpRight,CalendarClock,Check,Clock3,Download,HardDrive,Pause,PhoneCall,Play,Radio} from "lucide-react";
import {effectiveLimit,resourcePause,inWindow,type Schedule,type Sample} from "../core/sites/networkPlan";
import {useDownloads} from "./downloadContext";
import {fmt} from "./storageFormat";
import "./networkCenter.css";

const FastStorage=lazy(()=>import("./NetworkStorage").then(module=>({default:module.Storage})));
const TorStorage=lazy(()=>import("./TorCopies"));
const days=["Пн","Вт","Ср","Чт","Пт","Сб","Вс"];
const pad=(n:number)=>String(n).padStart(2,"0");
const clock=(n:number)=>pad(Math.floor(n/60))+":"+pad(n%60);
const weekdays=(mask:number)=>mask===127?"Ежедневно":days.filter((_,i)=>mask&(1<<i)).join(", ");
const hours=(s:Schedule)=>s.enabled?weekdays(s.days)+" · "+(s.start===s.end?"весь день":clock(s.start)+" – "+clock(s.end)+" UTC"):"Круглосуточно";

function Lines({rows,now}:{rows:Sample[];now:number}){
  const max=Math.max(1024,...rows.flatMap(row=>[row.incoming,row.outgoing]));
  const line=(key:"incoming"|"outgoing")=>rows.map((row,i)=>{
    const x=400*(1-(now-row.time)/60000),y=73-68*row[key]/max;
    return (i===0||row.time-rows[i-1].time>12000?"M":"L")+x.toFixed(2)+" "+y.toFixed(2);
  }).join(" ");
  return <div className="nc-plot">
    <svg viewBox="0 0 400 78" preserveAspectRatio="none" role="img" aria-label="Скорость получения и раздачи за последнюю минуту">
      {[5,39,73].map(y=><path key={y} d={"M0 "+y+" H400"} stroke="var(--q-line)" fill="none" strokeDasharray="3 4"/>)}
      <path d={line("incoming")} className="nc-in" stroke="currentColor" strokeWidth="2" fill="none" vectorEffect="non-scaling-stroke"/>
      <path d={line("outgoing")} className="nc-out" stroke="currentColor" strokeWidth="2" strokeDasharray="5 3" fill="none" vectorEffect="non-scaling-stroke"/>
    </svg>
    <div><span>−60 с</span><span>Пик · {fmt(Math.max(0,...rows.flatMap(r=>[r.incoming,r.outgoing])))}/с</span><span>Сейчас</span></div>
  </div>;
}

const causes={cpu:"высокая нагрузка",battery:"низкий заряд",disk:"мало места",link:"медленная связь"};
function Resources(){
  const {state:s}=useDownloads();
  if(!s)return null;
  const r=s.resources;
  const limit=effectiveLimit(s.limit,r);
  const paused=resourcePause(r);
  const title=!s.online?"Профиль недоступен":!r?"Ожидаем данные":s.call?"Приоритет звонка":
    r.hold?"Пауза передач":r.full?"Пауза приёма":r.limit?"Экономия":"Обычный режим";
  return <details className="nc-resource" data-resource-mode={!s.online||!r?"pending":s.call?"call":paused?"pause":r.limit?"eco":"normal"}>
    <summary><Gauge size={16}/><b>Ресурсы</b><span>{title}</span><ChevronDown size={15}/></summary>
    {r&&s.online&&<div className="nc-effective"><span>Лимит очереди</span><b data-resource-limit={limit}>{paused||s.call||s.paused||s.outside?"Пауза":limit?fmt(limit*1024)+"/с":"Без лимита"}</b></div>}
    {r&&s.online?<div className="nc-sensors">
      <div><Cpu size={15}/>Процессор<b>{r.cpu===null?"Подсчёт…":r.cpu+" %"}</b></div>
      <div><Battery size={15}/>Батарея<b>{r.battery===null?"Нет данных":r.battery+" %"+(r.draining===false?" · от сети":"")}</b></div>
      <div><HardDrive size={15}/>Запас диска<b>{r.free===null?"Нет данных":fmt(r.free*1024**2)}</b></div>
      <div><Activity size={15}/>Связь<b>{{unknown:"Нет замера",stable:"Стабильная",slow:"Медленная"}[r.link]}</b></div>
    </div>:<small>Показания доступны при работающем сетевом профиле.</small>}
    {r&&s.online&&<small>Запас места учитывает резерв диска. Связь оценивается по получению данных. Измерения остаются на устройстве.</small>}
    <small>При перегрузке или разряде батареи клиент замедляет фоновые передачи. При нехватке места ограничивает приём. Когда условия улучшаются, возвращает выбранные параметры.</small>
  </details>;
}

function Traffic(){
  const {state:s,queue}=useDownloads();
  useEffect(()=>{
    if(!queue)return;
    let pending=false;
    const read=async()=>{
      if(document.hidden||pending)return;
      pending=true;
      try{await queue.sample();}finally{pending=false;}
    };
    void read();
    const timer=setInterval(read,1000);
    document.addEventListener("visibilitychange",read);
    return ()=>{clearInterval(timer);document.removeEventListener("visibilitychange",read);};
  },[queue]);
  if(!s)return null;
  const {points,total,last}=s.activity;
  const current=points.at(-1);
  return <section className="nc-traffic" data-traffic-in={total.incoming} data-traffic-out={total.outgoing} aria-label="Трафик публикаций">
    <div className="nc-pair">{(["incoming","outgoing"] as const).map(key=>
      <div key={key} className={key==="incoming"?"nc-in":"nc-out"}>
        <span>{key==="incoming"?<ArrowDownLeft size={16}/>:<ArrowUpRight size={16}/>}{key==="incoming"?"Получено":"Отдано"}</span>
        <strong>{s.online&&current?fmt(current[key])+"/с":"—"}</strong>
        <small>{fmt(total[key])} за сеанс</small>
      </div>)}</div>
    <Lines rows={points} now={last?.time??0}/>
    <small>Архивы и части публикаций. Без звонков и служебных сообщений. График обновляется в открытом окне.</small>
  </section>;
}

function Hours({saved}:{saved:Schedule}){
  const {queue,state}=useDownloads();
  const [draft,setDraft]=useState<Schedule>();
  const [applied,setApplied]=useState(false);
  if(!queue||!state)return null;
  const rule=draft??saved;
  const edit=(change:Partial<Schedule>)=>{setDraft({...rule,...change});setApplied(false);};
  return <section className="nc-hours" data-network-hours>
    <label className="nc-switch"><input type="checkbox" data-net-enabled checked={rule.enabled} onChange={e=>edit({enabled:e.target.checked})}/>
      <b>Работать по расписанию</b></label>
    <fieldset disabled={!rule.enabled}>
      <legend>Дни начала</legend>
      <div className="nc-days">{days.map((day,i)=>
        <button key={day} type="button" aria-pressed={!!(rule.days&(1<<i))} onClick={()=>edit({days:rule.days^(1<<i)})}>{day}</button>)}</div>
      <div className="nc-pair">{(["start","end"] as const).map(k=>
        <label key={k}>{k==="start"?"Начало":"Окончание"} · UTC
          <input type="time" required data-net-time={k} value={rule[k]<0?"":clock(rule[k])}
            onChange={e=>edit({[k]:e.target.value?e.target.valueAsNumber/60000:-1})}/></label>)}</div>
    </fieldset>
    {(!rule.days||rule.start<0||rule.end<0)?<small role="alert">Выберите дни и время.</small>:
      <div className="nc-preview"><Clock3 size={16}/><div><b>{hours(rule)}</b>
        <small>{inWindow(rule,new Date())?"Сейчас передачи разрешены расписанием":"Сейчас за пределами расписания"}</small></div></div>}
    <small>Часы клиента · {new Date().toISOString().slice(11,16)} UTC. Если окончание раньше начала, работа продолжится на следующие сутки. Одинаковое время означает весь выбранный день.</small>
    <p>Окно действует на очередь, фоновый приём копий и раздачу публикаций контактам. Чтение по запросу и сообщения остаются доступны.</p>
    <button className="nc-apply" type="button" data-net-save disabled={!draft||!rule.days||rule.start<0||rule.end<0||!state.online||state.busy}
      onClick={async()=>{if(await queue.schedule({...rule,sharingPaused:saved.sharingPaused})){setDraft(undefined);setApplied(true);}}}>
      <Check size={15}/>Сохранить расписание</button>
    {applied&&<span role="status">Расписание сохранено</span>}
    <div className="nc-preview"><PhoneCall size={16}/><div><b>Приоритет звонков</b>
      <small>Во время звонка передача копий и очередь приостанавливаются. После выхода возобновятся только разрешённые задания.</small></div></div>
  </section>;
}

export default function NetworkCenter({children}:{children:ReactNode}){
  const {queue,state:s}=useDownloads();
  const [tab,setTab]=useState<"downloads"|"storage"|"hours">("downloads");
  const [storageLoaded,setStorageLoaded]=useState(false);
  if(!queue||!s)return null;
  const rule=s.schedule;
  return <div className="an-download-body">
    <nav className="nc-tabs" aria-label="Сетевой центр">
      <button type="button" aria-pressed={tab==="downloads"} data-net-tab="downloads" onClick={()=>setTab("downloads")}><Download size={15}/>Загрузки</button>
      <button type="button" aria-pressed={tab==="storage"} data-net-tab="storage" onClick={()=>{setStorageLoaded(true);setTab("storage");}}><HardDrive size={15}/>Раздача и диск</button>
      <button type="button" aria-pressed={tab==="hours"} data-net-tab="hours" onClick={()=>setTab("hours")}><CalendarClock size={15}/>Расписание</button>
    </nav>
    <div className="nc-mode" data-net-mode={!s.online?"offline":s.call?"call":s.outside?"outside":"open"} role="status">
      {s.call?<PhoneCall size={15}/>:s.outside?<Clock3 size={15}/>:<Radio size={15}/>}
      <span>{!s.online?"Подключение профиля…":s.call?"Приоритет звонка · Передачи на паузе":s.outside?"Перерыв по расписанию":hours(rule)}</span>
    </div>
    <Resources/>
    {s.online&&!s.call&&!!s.resources?.flags.length&&<div className="nc-constraint" role="status">
      <span>{s.resources.flags.map(key=>causes[key]).join(" · ")}</span>
      <b>{resourcePause(s.resources)||s.outside||s.paused?"Очередь на паузе":"До "+fmt(effectiveLimit(s.limit,s.resources)*1024)+"/с"}</b>
    </div>}
    <Traffic/>
    <div className="nc-share"><span>{rule.sharingPaused?"Раздача приостановлена":"Раздача по разрешениям"}</span>
      <button type="button" data-net-share aria-pressed={rule.sharingPaused} disabled={!s.online||s.busy}
        onClick={()=>void queue.schedule({...rule,sharingPaused:!rule.sharingPaused})}>
        {rule.sharingPaused?<Play size={14}/>:<Pause size={14}/>}{rule.sharingPaused?"Снять паузу":"Пауза раздачи"}</button></div>
    {tab!=="downloads"&&s.error&&<div role="alert">{s.error}</div>}
    <div className="nc-page" hidden={tab!=="downloads"}>{children}</div>
    <div className="nc-page" hidden={tab!=="hours"}><Hours saved={rule}/></div>
    <div className="nc-page" hidden={tab!=="storage"}>
      {storageLoaded&&<Suspense fallback={<small>Читаем параметры диска…</small>}>
        {queue.profile==="anon"?<TorStorage embedded/>:<FastStorage embedded/>}
      </Suspense>}
    </div>
  </div>;
}
