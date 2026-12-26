import {useEffect,useRef,useState} from "react";
import {Bell,BellOff,CheckCheck,X} from "lucide-react";
import {accountService} from "../core/identity/accountService";
import {eventRows,notify,reminders,defaults,roomKey,type Settings,type RoomKey} from "../core/communities/alerts";
import {groups} from "../core/communities/groups";
import {dutyPreview} from "../core/communities/server";
import {hosted,type Content} from "../core/communities/rooms";
import {receivedBoard} from "../core/communities/useChannels";
import type {Communities} from "../core/communities/useCommunities";

async function tone(){
  if(!window.AudioContext)return;
  const ctx=new AudioContext();
  try{
    if(ctx.state!=="running")return;
    const oscillator=ctx.createOscillator(),gain=ctx.createGain(),t=ctx.currentTime;
    oscillator.frequency.value=660;oscillator.frequency.setValueAtTime(880,t+.08);
    gain.gain.setValueAtTime(0,t);gain.gain.linearRampToValueAtTime(.055,t+.016);
    gain.gain.exponentialRampToValueAtTime(.001,t+.22);
    oscillator.connect(gain);gain.connect(ctx.destination);oscillator.start(t);oscillator.stop(t+.23);
    await new Promise(resolve=>window.setTimeout(resolve,300));
  }finally{await ctx.close();}
}
type Notice={id:string;channel:number;meeting?:string;privateGroup:boolean;sequence?:number;preview:boolean;token:number};
export function GroupAlerts({hub,open}:{hub:Communities;open:(id:string,group:boolean,channel:number)=>void}){
  const [notice,set]=useState<Notice>();
  const announced=useRef(new Set<string>());
  const [tick,checkTime]=useState(0);
  const last=useRef(new Map<string,number>()),sound=useRef(0);
  const {owner,rows,channels:{state}}=hub;
  useEffect(()=>{
    if(!state||!owner)return;
    const current=new Map<string,number>();
    let message:Notice|undefined,ring=false,delay=Infinity;
    const active=new Set<string>();
    const now=new Date();
    for(const row of [...rows,...groups(owner,state)]){
      if(!row.joined)continue;
      const letter=receivedBoard(state,row),packet=letter?.packet;
      const feed=row.mine?hosted(state,row.tag):packet?.kind==="board"?packet:undefined;
      if(!feed)continue;
      const hidden=letter&&packet?.kind==="board"&&packet.portal?.duty?dutyPreview(state,packet,letter,now.getTime()).hidden:undefined;
      const agenda=("portal" in feed?feed.portal?.events:"server" in feed?feed.server?.events:undefined)??[];
      // Не будим приложение из-за чужих мероприятий или отключённых напоминаний.
      for(const e of agenda){
        if(e.cancelled||e.start+(e.programme?120000:0)<=now.getTime()||!("going" in e?e.going:e.guests.includes(0)))continue;
        const key=row.id+":"+e.id+":"+e.version;
        active.add(key);
        const prefs=state.watches?.find(w=>roomKey(w)===row.id+":"+e.channel)?.settings??defaults;
        const lead=prefs.reminder??15;
        if(!lead||prefs.mode==="none"||!prefs.cards||!prefs.banner&&!prefs.sound||prefs.mute>=e.start)continue;
        if(e.programme){
          active.add(key+":start");
          if(e.start>now.getTime())delay=Math.min(delay,e.start-now.getTime());
        }
        if(announced.current.has(key))continue;
        let fire=Math.max(e.start-lead*60000,prefs.mute,now.getTime());
        if(prefs.quiet){
          const local=new Date(fire),m=local.getHours()*60+local.getMinutes();
          const quiet=prefs.start<prefs.end?m>=prefs.start&&m<prefs.end:m>=prefs.start||m<prefs.end;
          if(quiet)fire=local.setHours(0,prefs.end+(m>=prefs.end?1440:0),0,0);
        }
        if(fire<e.start&&fire>now.getTime())delay=Math.min(delay,fire-now.getTime());
      }
      for(const channel of feed.channels){
        const id=row.id+":"+channel.id;
        const w=state.watches?.find(x=>roomKey(x)===id),s=w?.settings??defaults;
        const previous=last.current.get(id);
        const events=eventRows(feed,channel.id).filter(e=>!hidden?.has(e.seq));
        for(const e of reminders(feed,channel.id,s,owner.callsign,now)){
          const key=row.id+":"+e.id+":"+e.version+(now.getTime()>=e.start?":start":"");
          if(announced.current.has(key))continue;
          if(s.banner&&message){delay=Math.min(delay,5400);continue;}
          announced.current.add(key);
          if(s.sound)ring=true;
          if(s.banner)message={id:row.id,channel:channel.id,meeting:key,privateGroup:false,token:now.getTime(),preview:s.preview};
        }
        current.set(id,Math.max(previous??0,events.at(-1)?.seq??0));
        if(previous===undefined)continue;
        const fresh=events.filter(e=>e.seq>Math.max(previous,w?.seen??0)&&notify(s,e,owner.callsign,now));
        if(!fresh.length)continue;
        if(s.sound)ring=true;
        const e=fresh.at(-1)!;
        if(s.banner&&!message)message={id:row.id,channel:channel.id,privateGroup:"group" in row,token:now.getTime(),
          preview:s.preview,sequence:e.seq};
      }
    }
    last.current=current;
    if(ring&&now.getTime()-sound.current>3000){
      sound.current=now.getTime();void tone().catch(()=>{});
    }
    for(const key of announced.current)if(!active.has(key))announced.current.delete(key);
    if(message)queueMicrotask(()=>set(message));
    if(!Number.isFinite(delay))return;
    const wake=()=>checkTime(t=>t+1);
    const timer=window.setTimeout(wake,Math.min(delay,3600000));
    document.addEventListener("visibilitychange",wake);
    return ()=>{window.clearTimeout(timer);document.removeEventListener("visibilitychange",wake);};
  },[state,owner,rows,tick]);
  useEffect(()=>{
    if(!notice)return;
    const t=window.setTimeout(()=>set(undefined),5200);
    return ()=>window.clearTimeout(t);
  },[notice]);
  if(!notice||!owner||!state)return null;
  const row=[...rows,...groups(owner,state)].find(r=>r.joined&&r.id===notice.id);
  if(!row)return null;
  const letter=receivedBoard(state,row),packet=letter?.packet;
  const feed=row.mine?hosted(state,row.tag):packet?.kind==="board"?packet:undefined;
  const channel=feed?.channels.find(c=>c.id===notice.channel);
  if(!feed||!channel)return null;
  const watch=state.watches?.find(w=>roomKey(w)===row.id+":"+channel.id);
  const prefs=watch?.settings??defaults,now=new Date(),preview=notice.preview&&prefs.preview;
  if(!prefs.banner)return null;
  let title="AltNet",body:string;
  if(notice.meeting){
    const event=reminders(feed,channel.id,prefs,owner.callsign,now)
      .find(e=>row.id+":"+e.id+":"+e.version+(now.getTime()>=e.start?":start":"")===notice.meeting);
    if(!event)return null;
    if(preview)title=row.name;
    body=now.getTime()>=event.start?(preview?"Время сеанса · "+event.title:"Время встречи"):preview?event.title+" · "+new Date(event.start).toLocaleTimeString("ru-RU",{hour:"2-digit",minute:"2-digit"}):"Скоро начнётся мероприятие";
  }else{
    const event=eventRows(feed,channel.id).find(e=>e.seq===notice.sequence);
    if(!event||event.seq<=(watch?.seen??0)||!notify(prefs,event,owner.callsign,now))return null;
    if(letter&&packet?.kind==="board"&&packet.portal?.duty&&dutyPreview(state,packet,letter,now.getTime()).hidden.has(event.seq))return null;
    if(preview)title=row.name+" · "+channel.name;
    body=preview?event.by+" · "+event.text.slice(0,100):notice.privateGroup?"Новое в групповом чате":"Обновление на сервере";
  }
  return <aside className="gc-notice" role="status"><Bell size={18}/><button type="button" onClick={()=>{open(notice.id,notice.privateGroup,notice.channel);set(undefined);}}>
    <strong dir="auto">{title}</strong><span dir="auto">{body}</span></button>
    <button aria-label="Скрыть уведомление" onClick={()=>set(undefined)}><X size={15}/></button></aside>;
}
const format=(t:number)=>[Math.floor(t/60),t%60].map(n=>String(n).padStart(2,"0")).join(":");
const options={cards:"Опросы, задачи и афиша",banner:"Баннер в приложении",sound:"Звуковой сигнал",preview:"Показывать текст в баннере",quiet:"Тихие часы"};
function Form({initial,save,feed,channel,busy}:{initial:Settings;save:(s:Settings)=>void;feed:Content;channel:number;busy:boolean}){
  const [s,set]=useState(initial);
  const topics=feed.forum?.topics.filter(t=>t.channel===channel)??[];
  const ok=!s.quiet||s.start!==s.end;
  return <form className="gc-edit" onSubmit={e=>{e.preventDefault();if(ok)save({...s,keywords:s.keywords.trim(),topics:s.topics.filter(id=>!id||topics.some(t=>t.id===id))});}}>
    <label>Когда уведомлять<select aria-label="Когда уведомлять" value={s.mode} onChange={e=>set({...s,mode:e.target.value as Settings["mode"]})}>
      <option value="all">Все события</option><option value="mentions">Упоминания и ключевые слова</option>
      <option value="none">Не уведомлять</option></select></label>
    {s.mode==="mentions"&&<label>Слова через запятую<input maxLength={120} value={s.keywords} placeholder="встреча, сбор" onChange={e=>set({...s,keywords:e.target.value})}/></label>}
    {(Object.keys(options) as (keyof typeof options)[]).map(k=><label key={k} className="cr-toggle">
      <input type="checkbox" checked={s[k]} onChange={e=>{set({...s,[k]:e.target.checked});if(k==="sound"&&e.target.checked)void tone().catch(()=>{});}}/>{options[k]}</label>)}
    {!feed.group&&<label>Напомнить об участии
      <select aria-label="Напомнить об участии" disabled={!s.cards||s.mode==="none"} value={s.reminder??15} onChange={e=>set({...s,reminder:Number(e.target.value)})}>
        <option value={0}>Не напоминать</option><option value={5}>За 5 минут</option><option value={15}>За 15 минут</option><option value={60}>За час</option>
      </select>
      <small>Для встреч с отметкой «Пойду». О кинопоказе напомним и в момент начала. Учитываются фильтры, пауза и тихие часы.</small>
    </label>}
    {s.quiet&&<div className="gc-row">{(["start","end"] as const).map(k=><label key={k}>{k==="start"?"С":"До"}
      <input required type="time" value={format(s[k])} onChange={e=>{if(e.target.value)set({...s,[k]:e.target.valueAsNumber/60000});}}/></label>)}
      {!ok&&<small>Выберите разные значения времени.</small>}</div>}
    <div className="gc-row">Пауза
      {[1,8,24].map(h=><button type="button" key={h} onClick={()=>set({...s,mute:Date.now()+h*3600000})}>{h} ч</button>)}
      <button type="button" onClick={()=>set({...s,mute:0})}>Снять</button></div>
    {!!s.mute&&s.mute>Date.now()&&<small>До {new Date(s.mute).toLocaleString("ru-RU")}</small>}
    {!!topics.length&&<fieldset><legend>Не беспокоить в темах</legend>
      {[{id:0,name:"Основная"},...topics].map(t=><label key={t.id} className="cr-toggle">
        <input type="checkbox" checked={s.topics.includes(t.id)} onChange={e=>set({...s,topics:e.target.checked?
          [...s.topics,t.id]:s.topics.filter(x=>x!==t.id)})}/>{t.name}</label>)}</fieldset>}
    <small>Только на этом устройстве при открытом профиле. Уведомления не передаются внешним службам.</small>
    <div className="gc-row"><button className="cm-btn cm-primary" disabled={busy||!ok}>Сохранить уведомления</button>
      <button type="button" onClick={()=>set(defaults)}>Сбросить</button></div>
  </form>;
}
export function WatchButton({hub,target,feed}:{hub:Communities;target:RoomKey;feed:Content}){
  const [open,show]=useState(false),[busy,wait]=useState(false),[status,tell]=useState("");
  const w=hub.channels.state?.watches?.find(x=>roomKey(x)===roomKey(target));
  const s=w?.settings??defaults;
  const events=eventRows(feed,target.channel).filter(e=>e.seq>(w?.seen??0));
  async function save(settings?:Settings){
    wait(true);tell("");
    try{
      await accountService.rooms(hub.profile,hub.owner!.id,{op:"watch",key:target,settings,seen:settings?undefined:events.at(-1)?.seq});
      if(settings){show(false);tell("Настройки сохранены");}
    }catch{tell("Не удалось сохранить. Проверьте настройки.");}finally{wait(false);}
  }
  return <div className="gc-watch">
    <div className="gc-row">
      <button aria-expanded={open} onClick={()=>{show(!open);tell("");}}>
        {s.mode==="none"||s.mute>Date.now()?<BellOff size={15}/>:<Bell size={15}/>}Уведомления</button>
      {!!events.length&&<button disabled={busy} onClick={()=>void save()}><CheckCheck size={15}/>Прочитать всё · {events.length}</button>}
      {status&&<small role="status">{status}</small>}
    </div>
    {open&&<Form initial={s} save={v=>void save(v)} feed={feed} channel={target.channel} busy={busy}/>}
  </div>;
}
