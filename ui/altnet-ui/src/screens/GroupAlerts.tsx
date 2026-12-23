import {useEffect,useRef,useState} from "react";
import {Bell,BellOff,CheckCheck,X} from "lucide-react";
import {accountService} from "../core/identity/accountService";
import {eventRows,notify,defaults,roomKey,type Settings,type RoomKey} from "../core/communities/alerts";
import {groups} from "../core/communities/groups";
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
type Notice={id:string;privateGroup:boolean;title:string;body:string;token:number};
export function GroupAlerts({hub,open}:{hub:Communities;open:(id:string,group:boolean)=>void}){
  const [notice,set]=useState<Notice>();
  const last=useRef(new Map<string,number>()),sound=useRef(0);
  const {owner,rows,channels:{state}}=hub;
  useEffect(()=>{
    if(!state||!owner)return;
    const current=new Map<string,number>();
    let message:Notice|undefined,ring=false;
    const now=new Date();
    for(const row of [...rows,...groups(owner,state)]){
      if(!row.joined)continue;
      const packet=receivedBoard(state,row)?.packet;
      const feed=row.mine?hosted(state,row.tag):packet?.kind==="board"?packet:undefined;
      if(!feed)continue;
      for(const channel of feed.channels){
        const id=row.id+":"+channel.id;
        const w=state.watches?.find(x=>roomKey(x)===id),s=w?.settings??defaults;
        const previous=last.current.get(id);
        const events=eventRows(feed,channel.id);
        current.set(id,Math.max(previous??0,events.at(-1)?.seq??0));
        if(previous===undefined)continue;
        const fresh=events.filter(e=>e.seq>Math.max(previous,w?.seen??0)&&notify(s,e,owner.callsign,now));
        if(!fresh.length)continue;
        if(s.sound)ring=true;
        const e=fresh.at(-1)!;
        if(s.banner)message={id:row.id,privateGroup:"group" in row,token:now.getTime(),
          title:s.preview?row.name+" · "+channel.name:"AltNet",
          body:s.preview?e.by+" · "+e.text.slice(0,100):"Новое в групповом чате"};
      }
    }
    last.current=current;
    if(ring&&now.getTime()-sound.current>3000){
      sound.current=now.getTime();void tone().catch(()=>{});
    }
    if(message)queueMicrotask(()=>set(message));
  },[state,owner,rows]);
  useEffect(()=>{
    if(!notice)return;
    const t=window.setTimeout(()=>set(undefined),5200);
    return ()=>window.clearTimeout(t);
  },[notice]);
  if(!notice||!owner||!state||![...rows,...groups(owner,state)].some(r=>r.joined&&r.id===notice.id))return null;
  return <aside className="gc-notice" role="status"><Bell size={18}/><button type="button" onClick={()=>{open(notice.id,notice.privateGroup);set(undefined);}}>
    <strong dir="auto">{notice.title}</strong><span dir="auto">{notice.body}</span></button>
    <button aria-label="Скрыть уведомление" onClick={()=>set(undefined)}><X size={15}/></button></aside>;
}
const format=(t:number)=>[Math.floor(t/60),t%60].map(n=>String(n).padStart(2,"0")).join(":");
const options={cards:"Опросы и задачи",banner:"Баннер в приложении",sound:"Звуковой сигнал",preview:"Показывать текст в баннере",quiet:"Тихие часы"};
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
