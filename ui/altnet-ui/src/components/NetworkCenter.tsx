import {lazy,Suspense,useEffect,useState,type ReactNode} from "react";
import {Activity,Battery,ChevronDown,Cpu,Gauge,MemoryStick,Thermometer,ArrowDownLeft,ArrowUpRight,CalendarClock,Check,Clock3,Download,HardDrive,Pause,PhoneCall,Play,Radio} from "lucide-react";
import {effectiveLimit,resourcePause,inWindow,type Schedule,type Sample} from "../core/sites/networkPlan";
import {AttachmentStorage} from "./AttachmentStorage";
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

const causes={cpu:"высокая нагрузка",battery:"низкий заряд",disk:"мало места",link:"медленная связь",memory:"мало оперативной памяти",heat:"высокая температура",eco:"экономичный режим"};
function Resources(){
  const {state:s,queue}=useDownloads();
  if(!s||!queue)return null;
  const r=s.resources;
  const limit=effectiveLimit(s.limit,r);
  const paused=resourcePause(r)||s.budget?.blocked;
  const title=!s.online?"Профиль недоступен":!r?"Ожидаем данные":s.call?"Приоритет звонка":
    s.budget?.blocked?"Месячный лимит":r.hold?"Пауза передач":r.full?"Пауза приёма":r.limit?"Экономия":"Обычный режим";
  return <details className="nc-resource" data-resource-mode={!s.online||!r?"pending":s.call?"call":paused?"pause":r.limit?"eco":"normal"}>
    <summary><Gauge size={16}/><b>Ресурсы</b><span>{title}</span><ChevronDown size={15}/></summary>
    {r&&s.online&&<div className="nc-effective"><span>Лимит очереди</span><b data-resource-limit={limit}>{paused||s.call||s.paused||s.outside?"Пауза":limit?fmt(limit*1024)+"/с":"Без лимита"}</b></div>}
    {r&&s.online?<div className="nc-sensors">
      <div><Cpu size={15}/>Процессор<b>{r.cpu===null?"Подсчёт…":r.cpu+" %"}</b></div>
      <div><Battery size={15}/>Батарея<b>{r.battery===null?"Нет данных":r.battery+" %"+(r.draining===false?" · от сети":"")}</b></div>
      <div><MemoryStick size={15}/>Доступно ОЗУ<b data-memory>{r.available==null?"Нет данных":fmt(r.available*1024**2)+" из "+fmt((r.ram??0)*1024**2)}</b></div>
      <div><Thermometer size={15}/>Процессор · t°<b data-temperature>{r.temp==null?"Нет данных":r.temp.toLocaleString("ru-RU")+" °C"}</b></div>
      <div><HardDrive size={15}/>Запас диска<b>{r.free===null?"Нет данных":fmt(r.free*1024**2)}</b></div>
      <div><Activity size={15}/>Связь<b>{{unknown:"Нет замера",stable:"Стабильная",slow:"Медленная"}[r.link]}</b></div>
    </div>:<small>Показания доступны при работающем сетевом профиле.</small>}
    {r&&s.online&&<small>Запас места учитывает резерв диска. Связь оценивается по получению данных. Измерения остаются на устройстве.</small>}
    {s.budget&&<><b className="nc-caption">Экономичный режим</b>
      <div className="nc-presets" role="group" aria-label="Экономичный режим">
        {(["auto","eco","normal"] as const).map(mode=><button type="button" key={mode} data-eco-mode={mode}
          disabled={!s.online||s.busy} aria-pressed={s.budget?.mode===mode}
          onClick={()=>void queue.budget({mode,limitMiB:s.budget!.limitMiB})}>
          {{auto:"Авто",eco:"Всегда",normal:"Выключен"}[mode]}</button>)}
      </div>
      <small>{r&&s.budget.mode==="auto"?(r.weak?"Экономия включена по характеристикам устройства. ":"Устройство работает в обычном режиме. "):""}
        В режиме экономии очередь использует до 512 КиБ/с. Защита при перегреве, нехватке памяти, места и разряде батареи действует всегда.</small></>}
  </details>;
}

function MonthlyTraffic(){
  const [receive,setReceive]=useState<string>();
  const [send,setSend]=useState<string>();
  const {state:s,queue}=useDownloads();
  const [draft,setDraft]=useState<string>();
  const [saved,setSaved]=useState(false);
  const b=s?.budget;
  if(!s||!queue||!b)return null;
  const used=b.received+b.sent,cap=b.limitMiB*1024**2;
  const amount=draft??String(b.limitMiB);
  const incoming=receive??String(b.receiveMiB??0),outgoing=send??String(b.sendMiB??0);
  const valid=[amount,incoming,outgoing].every(n=>/^\d{1,7}$/.test(n)&&Number(n)<=8388608);
  const unchanged=Number(amount)===b.limitMiB&&Number(incoming)===(b.receiveMiB??0)&&Number(outgoing)===(b.sendMiB??0);
  const edit=(n:string)=>{setDraft(n);setSaved(false);};
  const date=new Date(b.month+"-01T00:00:00Z");
  date.setUTCMonth(date.getUTCMonth()+1);
  const next=date.toLocaleDateString("ru-RU",{day:"numeric",month:"long",timeZone:"UTC"});
  return <details className="nc-resource nc-budget" data-month-budget={b.limitMiB} data-month-used={used}
    data-month-blocked={b.blocked}>
    <summary><CalendarClock size={16}/><b>Трафик за месяц</b>
      <span>{fmt(used)}{cap?" / "+fmt(cap):""}</span><ChevronDown size={15}/></summary>
    {cap>0&&<progress value={Math.min(used,cap)} max={cap} aria-label="Использован месячный лимит"/>}
    <div className="nc-effective"><span>Получено · {fmt(b.received)}</span><span>Отдано · {fmt(b.sent)}</span></div>
    <div className="nc-effective"><b>{cap?"Осталось "+fmt(Math.max(0,cap-used)):"Без ограничения"}</b><span>Сброс {next} · UTC</span></div>
    <label className="nc-cap">Лимит, МиБ<input type="number" min="0" max="8388608" step="1" inputMode="numeric"
      data-month-limit value={amount} onChange={e=>edit(e.target.value)}/></label>
    <div className="nc-presets">{[0,1,5,20,50].map(n=>
      <button key={n} type="button" aria-pressed={valid&&Number(amount)===n*1024} onClick={()=>edit(String(n*1024))}>
        {n?n+" ГиБ":"Без лимита"}</button>)}</div>
    <label className="nc-cap">Приём, МиБ<input type="number" min={0} max={8388608} data-month-receive value={incoming}
      onChange={e=>{setReceive(e.target.value);setSaved(false);}}/></label>
    <label className="nc-cap">Отдача, МиБ<input type="number" min={0} max={8388608} data-month-send value={outgoing}
      onChange={e=>{setSend(e.target.value);setSaved(false);}}/></label>
    <small>0 отключает соответствующий лимит. Общий лимит действует в обе стороны.</small>
    {!!b.receiveMiB&&b.received>=b.receiveMiB*1024**2&&<small role="status">Приём приостановлен по лимиту.</small>}
    {!!b.sendMiB&&b.sent>=b.sendMiB*1024**2&&<small role="status">Отдача приостановлена по лимиту.</small>}
    {!valid&&<small role="alert">Укажите целое число от 0 до 8 388 608 МиБ.</small>}
    {valid&&Number(amount)>0&&Number(amount)*1024**2<=used&&<small>Выбранный лимит уже исчерпан. Новые передачи публикаций будут остановлены.</small>}
    <button className="nc-apply" type="button" data-month-save disabled={s.busy||!s.online||!valid||unchanged}
      onClick={async()=>{if(await queue.budget({mode:b.mode,limitMiB:Number(amount),receiveMiB:Number(incoming),sendMiB:Number(outgoing)})){setReceive(undefined);setSend(undefined);setDraft(undefined);setSaved(true);}}}>
      <Check size={15}/>Сохранить лимит</button>
    {saved&&<small role="status">Лимит сохранён</small>}
    <small>Учитываем публикации и добровольную ретрансляцию «Эфира», включая приём в режиме «Только раздача». Трафик резервируется заранее. Личный просмотр эфира, звонки, сообщения и служебный трафик сюда не входят. 0 отключает лимит.</small>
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

export function PreviewUsage({profile}:{profile:"anon"|"fast"}){
  const [usage,setUsage]=useState<string>();
  useEffect(()=>{
    let live=true;
    async function refresh(){
      const {sweepPreviews}=await import("../core/sites/ipfsSiteCache");
      const info=await sweepPreviews(profile);
      const bytes=(info as {bytes?:number})?.bytes;
      if(live && typeof bytes==="number")setUsage(fmt(bytes));
    }
    void refresh().catch(()=>{if(live)setUsage("Нет данных");});
    return ()=>{live=false;};
  },[profile]);
  return <details className="nc-resource">
    <summary><HardDrive size={16}/>Кэш просмотра <b>{usage}</b><ChevronDown size={16}/></summary>
    <p>До 96 МиБ и 32 сайтов в этом профиле. Удаляем временные копии через 7 дней или раньше, если место закончилось. Сохранённые файлы, загрузки и раздачи остаются.</p>
  </details>;
}

export default function NetworkCenter({children,storage=false}:{children:ReactNode;storage?:boolean}){
  const {queue,state:s}=useDownloads();
  const [tab,setTab]=useState<"downloads"|"storage"|"hours">(storage?"storage":"downloads");
  const [storageLoaded,setStorageLoaded]=useState(storage);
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
    <MonthlyTraffic/>
    {s.budget?.blocked&&<div className="nc-constraint" role="status">Месячного лимита недостаточно для следующего блока. Увеличьте лимит или дождитесь нового месяца.</div>}
    {s.online&&!s.call&&!!s.resources?.flags.length&&<div className="nc-constraint" role="status">
      <span>{s.resources.flags.map(key=>causes[key]).join(" · ")}</span>
      <b>{resourcePause(s.resources)||s.outside||s.paused||s.budget?.blocked?"Очередь на паузе":"До "+fmt(effectiveLimit(s.limit,s.resources)*1024)+"/с"}</b>
    </div>}
    <Traffic/>
    <div className="nc-share"><span>{s.budget?.blocked?"Раздача на паузе по лимиту":rule.sharingPaused?"Раздача приостановлена":"Раздача по разрешениям"}</span>
      <button type="button" data-net-share aria-pressed={rule.sharingPaused} disabled={!s.online||s.busy}
        onClick={()=>void queue.schedule({...rule,sharingPaused:!rule.sharingPaused})}>
        {rule.sharingPaused?<Play size={14}/>:<Pause size={14}/>}{rule.sharingPaused?"Снять паузу":"Пауза раздачи"}</button></div>
    {tab!=="downloads"&&s.error&&<div role="alert">{s.error}</div>}
    <div className="nc-page" hidden={tab!=="downloads"}>{children}</div>
    <div className="nc-page" hidden={tab!=="hours"}><Hours saved={rule}/></div>
    <div className="nc-page" hidden={tab!=="storage"}>
      {tab==="storage"&&<AttachmentStorage key={"custody-"+queue.profile} profile={queue.profile}/>}
      {tab==="storage"&&<PreviewUsage key={queue.profile} profile={queue.profile}/>}
      {storageLoaded&&<Suspense fallback={<small>Читаем параметры диска…</small>}>
        {queue.profile==="anon"?<TorStorage embedded/>:<FastStorage embedded/>}
      </Suspense>}
    </div>
  </div>;
}
