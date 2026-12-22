import {useEffect,useRef,useState} from "react";
import {CircleDashed,ArrowUp,CheckCheck,Clock3,Forward,Pin,Reply,Search,Settings2,Smile,Sticker,X} from "lucide-react";
import {accountService,type Profile} from "../../core/identity/accountService";
import {helperDevices} from "../../core/identity/fileTransfer";
import {momentKey,defaults,channel,timeline,reactions,stickers,type Pair,type Preferences,type Action} from "../../core/identity/dialog";
import {publishStory,configure,post,wakeDialog} from "../../core/identity/dialogSync";
import {catalog} from "../../core/identity/stickerCatalog";
import {useReplica} from "./useReplica";

const images=import.meta.glob<string>("./stickers/*.webp",{eager:true,import:"default",query:"?url"});
const faces=Array.from(new Set(Array.from("😀😃😄😁😆😅😂🤣🥲😊😇🙂🙃😉😌😍🥰😘😋😛😜🤪🤨🧐🤓😎🤩🥳😏😒😞😔😟😕🙁😣😖😫😩🥺😢😭😤😠😡🤯😳🥵🥶😱😨😰😥😓🤗🤔🤭🤫🤥😶😐😑😬🙄😮😲🥱😴🤤😪😵🤐🥴🤢🤮🤧😷🤒🤕🤑🤠😈👻💀👽🤖🎃😺😻😹🙈🙉🙊💋💌💘💝💖💗💓💕💟💔🧡💛💚💙💜🖤🤍💯💥💫💦💨💬💤👋🤚🖐✋🖖👌🤏🤞🤟🤘🤙👈👉👆👇👍👎👊🤛🤜👏🙌👐🤲🤝🙏💪👀🧠👑💎🦊🐱🦉🐶🐭🐼🐵🐸🐣🐝🐞🦋🐬🐳🌲🍀🌻🌈🌙⭐🌟✨🔥🌊🍎🍇🍓🍒🍍🥑🥞🥗🍕🌭🍔🍟🍿🍫🍰🎂🍯☕🍵🍹🎁🎈🎊🎉🎮🎬🎵🎶🎤🎧🎸🎹🎻🎯🏆🥇⚽🚀🚂🚲🚗🚦🌍🏠🏔💡💻📷📱💿🔋🧩💰📚📌📎🔒🔑📢🔔📦📮✅❌❓❗💤")));
const replace=(s:string)=>s.replace(/(^|\s)(:\)|:\(|:D|;\)|<3)(?=$|\s)/g,(_,space,code:string)=>space+({":)":"🙂",":(":"🙁",":D":"😃",";)":"😉","<3":"❤️"} as Record<string,string>)[code]);
const label=(key:string)=>(key.startsWith("bitty-")?"Bitty":"Nocta")+" · "+catalog[key];
function Art({id}:{id:string}){
  return <img loading="lazy" decoding="async" className="dm-art" src={images["./stickers/"+id+".webp"]} alt={label(id)}/>;
}
function Mark({id,auto,send}:{id:string;auto:boolean;send:()=>Promise<boolean>}){
  const el=useRef<HTMLButtonElement>(null);
  const action=useRef(send);
  useEffect(()=>{action.current=send;},[send]);
  useEffect(()=>{
    const button=el.current;
    if(!auto||!button||!window.IntersectionObserver)return;
    const row=button.closest("article");
    if(!row)return;
    let visible=false,pending=false;
    const read=()=>{
      if(!visible||pending||document.visibilityState!=="visible"||!document.hasFocus()||!button.isConnected)return;
      const rect=row.getBoundingClientRect();
      if(!row.contains(document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2)))return;
      pending=true;void action.current().then(ok=>{pending=ok;});
    };
    const observer=new IntersectionObserver(([entry])=>{visible=entry.intersectionRatio>=.99;read();},{threshold:.99});
    observer.observe(row);
    window.addEventListener("focus",read);document.addEventListener("visibilitychange",read);
    return ()=>{visible=false;observer.disconnect();window.removeEventListener("focus",read);document.removeEventListener("visibilitychange",read);};
  },[auto,id]);
  return <button type="button" ref={el} onClick={()=>void send()}>Подтвердить прочтение</button>;
}

export default function DirectChat({profile,to,name}:{profile:Profile;to:Pair;name:string}){
  const {data,error}=useReplica(profile);
  const origin=accountService.getSnapshot().profiles?.[profile].deviceId??"";
  const prefs=data?.preferences[to.contact]??defaults();
  const [clock,refresh]=useState(Date.now);
  const own=data?.moments[momentKey(to,true)],incoming=data?.moments[momentKey(to,false)];
  const moment=incoming&&incoming.issued+86400000>clock&&(incoming.status||incoming.story)?incoming:undefined;
  const mine=own&&own.issued+86400000>clock?own:undefined;
  useEffect(()=>{
    const next=Math.min(mine?.issued??Infinity,moment?.issued??Infinity)+86400000;
    if(!Number.isFinite(next))return;
    const timer=window.setTimeout(()=>refresh(Date.now()),Math.max(1,next-Date.now()));
    return ()=>window.clearTimeout(timer);
  },[mine?.issued,moment?.issued]);
  const lines=(data?.messages??[]).filter(r=>r.contact===to.contact&&r.device===to.device);
  const sources=new Set(lines.map(r=>r.origin));
  const rows=[...sources].flatMap(by=>timeline(channel(lines,by,to))).sort((a,b)=>a.event.time-b.event.time);
  type Row=typeof rows[number];
  const text=(r:Row)=>r.event.kind==="sticker"?label(r.body):r.body;
  const [draft,setDraft]=useState(""),[query,search]=useState(""),[pins,onlyPins]=useState(false);
  const [target,select]=useState<{id:string;edit:boolean}>(),[menu,toggle]=useState(""),[panel,show]=useState("");
  const [busy,wait]=useState(false),[notice,hint]=useState("");
  const input=useRef<HTMLTextAreaElement>(null),flow=useRef<HTMLDivElement>(null),bottom=useRef(true);
  const targetRow=rows.find(r=>r.origin===origin&&r.event.id===target?.id);
  const filtered=rows.filter(r=>(!pins||prefs.pins.includes(r.event.id))&&text(r).toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  useEffect(()=>{window.dispatchEvent(new CustomEvent(wakeDialog,{detail:to.device}));},[to.device]);
  useEffect(()=>{
    if(flow.current&&bottom.current&&!pins&&!query)flow.current.scrollTop=flow.current.scrollHeight;
  },[rows.length,pins,query]);
  function update(change:Partial<Preferences>){
    void configure(profile,to,change).catch(()=>hint("Не удалось сохранить настройки."));
  }
  async function send(action:Action,peer=to){
    try{
      await post(profile,peer,action);
      return true;
    }catch{hint("Не удалось сохранить сообщение. Проверьте размер, место и доступность карточки.");return false;}
  }
  const submitting=useRef(false);
  async function submit(art?:string){
    if(submitting.current||(!art&&!draft.trim()))return;
    submitting.current=true;wait(true);hint("");
    const ok=await send({kind:art?"sticker":target?.edit?"edit":"text",target:target?.id??"",text:art??(prefs.replace?replace(draft.trim()):draft.trim())});
    if(ok){if(!art)setDraft("");select(undefined);show("");toggle("");bottom.current=true;search("");onlyPins(false);}
    wait(false);submitting.current=false;
  }
  async function share(status:string,story:string){
    try{
      await publishStory(profile,to,status,story);
      show("");hint(status||story?"Обновление в очереди · 24 часа":"Очистка в очереди");
    }catch{hint("Проверьте длину статуса и истории.");}
  }
  const flip=(tab:string)=>show(panel===tab?"":tab);
  return <div className="dm-live" data-motion={prefs.motion}>
    <div className="dm-tools">
      <label><Search size={16}/><input aria-label="Найти в переписке" value={query} placeholder="Поиск в диалоге" onChange={e=>search(e.target.value)}/></label>
      <button type="button" title="Статус и история" aria-expanded={panel==="moment"} onClick={()=>flip("moment")}><CircleDashed size={17}/></button>
      <button type="button" aria-pressed={pins} title="Закреплённые" onClick={()=>onlyPins(!pins)}><Pin size={16}/>{prefs.pins.length}</button>
      <button type="button" title="Настройки диалога" aria-expanded={panel==="settings"} onClick={()=>flip("settings")}><Settings2 size={17}/></button>
    </div>
    {moment&&<details className="dm-story"><summary><CircleDashed size={16}/> {name} · {moment.status||"История"}</summary>
      <p dir="auto">{moment.story}</p><small>До {new Date(moment.issued+86400000).toLocaleString()}</small></details>}
    {panel==="moment"&&<form key={mine?.issued} className="dm-story" onSubmit={e=>{
      e.preventDefault();const form=new FormData(e.currentTarget);
      void share(String(form.get("status")),String(form.get("story")));
    }}>
      <strong>Для {name} · 24 часа</strong>
      <input placeholder="Статус" aria-label="Статус" name="status" defaultValue={mine?.status} maxLength={64}/>
      <input placeholder="Текст истории" aria-label="Текст истории" name="story" defaultValue={mine?.story} maxLength={500}/>
      <small>Только этому устройству. Получатель может сохранить копию. Очистка передаётся при следующей связи.</small>
      <button type="submit">Поделиться</button>
      {mine&&(mine.story||mine.status)&&<button type="button" onClick={()=>void share("","")}>Очистить</button>}
    </form>}
    {panel==="settings"&&<div className="dm-settings">
      <label>Папка <input maxLength={32} placeholder="Например, семья" key={prefs.folder} defaultValue={prefs.folder} onBlur={e=>update({folder:e.target.value.trim()})} onKeyDown={e=>{if(e.key==="Enter")e.currentTarget.blur();}}/></label>
      {([["archive","В архиве"],["read","Отправлять прочтение при просмотре"],["motion","Анимация стикеров"],["large","Крупные эмодзи"],["replace","Заменять :) и <3 на эмодзи"]] as const).map(([k,title])=>
        <label key={k}>{title}<input type="checkbox" checked={prefs[k]} onChange={e=>update({[k]:e.target.checked})}/></label>)}
      <small>Автоматические отметки действуют для этого контакта. Синхронизация настроек и истории включается в профиле.</small>
    </div>}
    <div className="dm-flow" role="log" ref={flow} onScroll={e=>{const f=e.currentTarget;bottom.current=f.scrollHeight-f.clientHeight-f.scrollTop<52;}}>
      {!filtered.length&&<p>{query||pins?"Нет совпадений":"Напишите "+name+". Сообщение сохранится даже без сети."}</p>}
      {filtered.map(r=>{
        const {event:e,sent}=r,local=r.origin===origin,isArt=e.kind==="sticker",pinned=prefs.pins.includes(e.id);
        const quote=rows.find(q=>q.origin===r.origin&&q.event.id===e.target);
        const key=r.origin+e.id;
        return <article key={key} data-mine={sent}>
          {quote&&<blockquote>{quote.sent?"Вы":name} · {text(quote).slice(0,120)}</blockquote>}
          {e.kind==="forward"&&<small>Переслано</small>}
          {isArt?<Art id={r.body}/>:<p dir="auto" className={prefs.large&&/^(?:\p{Extended_Pictographic}\uFE0F?){1,3}$/u.test(r.body)?"dm-large":""}>{r.body}</p>}
          <footer>
            {pinned&&<Pin size={12}/>}{r.edited&&"изменено · "}{!local&&"другое устройство · "}
            <time title={new Date(e.time).toLocaleString()}>{new Date(e.time).toLocaleTimeString("ru-RU",{hour:"2-digit",minute:"2-digit"})}</time>
            {sent?<span className="dm-status" data-seen={r.seen}>{r.ack?<CheckCheck size={14}/>:<Clock3 size={13}/>}{r.ack?r.seen?"Прочитано":"Доставлено":"В очереди"}</span>:
              local&&!r.seen&&<Mark key={r.version} id={r.version} auto={prefs.read} send={()=>send({kind:"seen",target:r.version,text:""})}/>}
            {r.mine}{r.theirs}
            <button type="button" aria-label="Действия с сообщением" onClick={()=>toggle(menu===key?"":key)}>•••</button>
          </footer>
          {menu===key&&<div className="dm-operations">
            {local&&<><div>{reactions.map(emoji=><button type="button" key={emoji} aria-pressed={r.mine===emoji} onClick={()=>{void send({kind:"react",target:e.id,text:r.mine===emoji?"":emoji});toggle("");}}>{emoji}</button>)}</div>
            <button type="button" onClick={()=>{select({id:e.id,edit:false});toggle("");input.current?.focus();}}><Reply size={14}/>Ответить</button>
            {sent&&!isArt&&<button type="button" onClick={()=>{select({id:e.id,edit:true});setDraft(r.body);toggle("");input.current?.focus();}}>Изменить</button>}</>}
            <button type="button" onClick={()=>{update({pins:pinned?prefs.pins.filter(i=>i!==e.id):[...prefs.pins,e.id]});toggle("");}}>{pinned?"Открепить":"Закрепить"}</button>
            <label><Forward size={15}/><select aria-label="Переслать проверенному контакту" value="" onChange={async event=>{
              const p=helperDevices(profile,[to.contact]).find(p=>p.device===event.target.value);
              if(p&&await send({kind:isArt?"sticker":"forward",text:r.body,target:""},{contact:p.id,device:p.device})){toggle("");hint("Переслано в очередь");}
            }}><option value="" disabled>Переслать…</option>{helperDevices(profile,[to.contact]).map(p=><option key={p.device} value={p.device}>{p.label}</option>)}</select></label>
          </div>}
        </article>;
      })}
    </div>
    {targetRow&&<div className="dm-reply">{target?.edit?"Изменение":"Ответ"} · {text(targetRow).slice(0,100)}
      <button type="button" title="Отмена" onClick={()=>{if(target?.edit)setDraft("");select(undefined);}}><X size={15}/></button></div>}
    {panel==="faces"&&<div className="dm-deck">{faces.map(f=><button type="button" key={f} onClick={()=>{setDraft(s=>s+f);input.current?.focus();}}>{f}</button>)}</div>}
    {panel==="packs"&&<div className="dm-deck dm-stickers">{stickers.map(k=><button type="button" key={k} title={label(k)} disabled={busy||target?.edit} onClick={()=>void submit(k)}><Art id={k}/></button>)}</div>}
    <form onSubmit={e=>{e.preventDefault();void submit();}}>
      <button type="button" title="Эмодзи" aria-expanded={panel==="faces"} onClick={()=>flip("faces")}><Smile size={19}/></button>
      <button type="button" title="Стикеры" aria-expanded={panel==="packs"} disabled={target?.edit} onClick={()=>flip("packs")}><Sticker size={19}/></button>
      <textarea data-dm-text="" aria-label="Сообщение" ref={input} rows={2} placeholder="Сообщение" disabled={busy} maxLength={4096} value={draft} onChange={e=>setDraft(e.target.value)}
        onKeyDown={e=>{if(e.key==="Enter"&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();void submit();}}}/>
      <button type="submit" data-dm-send="" disabled={busy||!draft.trim()} aria-label="Отправить"><ArrowUp size={20}/></button>
    </form>
    {(notice||error)&&<p role="status">{notice||error}</p>}
  </div>;
}
