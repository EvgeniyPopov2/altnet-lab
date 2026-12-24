import {useContext,useEffect,useLayoutEffect,useMemo,useRef,useState} from "react";
import {Archive,ArchiveRestore,ArrowLeft,Ban,CalendarClock,CheckCheck,ChevronLeft,ChevronRight,Clock3,Copy,Download,FilePenLine,Flag,Forward,Inbox,LockKeyhole,Mail,MailOpen,Menu,Paperclip,PenLine,Plus,RefreshCw,Reply,Search,Send,Settings2,ShieldCheck,SlidersHorizontal,Star,Tag,Trash2,X} from "lucide-react";
import {MailCopy} from "../components/identity/DeviceCopies";
import {QueueContext} from "../components/downloadContext";
import type {Profile,ProfileView} from "../core/identity/accountService";
import {helperDevices} from "../core/identity/fileTransfer";
import {workspaceRecords} from "../core/nativeWorkspaceRecords";
import {registeredOwner} from "../core/mail/nameRegistry";
import {address,shortAddress} from "../core/mail/letter";
import {openMail,sentAt,type MailBook,type MailSession,type Row} from "../core/mail/mailbox";
import {myBox,theirBox,threads,localDate,visible as normal,matchesFolder,matchesSearch,uid,type Editing,type Mark} from "../core/mail/organizer";
import {loadMailStore} from "../core/mail/storage";
import {messageError,short,stamp,size} from "../core/mail/presentation";
import MailComposer,{MailText} from "./MailComposer";
import MailDiscovery from "./MailDiscovery";
import MailPreferences from "./MailPreferences";
import "./internalMail.css";

const folders=[
  ["inbox","Входящие",Inbox],["star","Отмеченные",Star],["important","Важные",Flag],
  ["snoozed","Отложенные",Clock3],["sent","Отправленные",Send],["drafts","Черновики",FilePenLine],
  ["plans","Запланированные",CalendarClock],["archive","Архив",Archive],["all","Вся почта",Mail],
  ["spam","Спам",Ban],["trash","Корзина",Trash2]
] as const;
type Props={profile:Profile;me:ProfileView;visible?:boolean};
const route=(profile:Profile)=>profile==="anon"?"Tor":"Yggdrasil";
export default function ProfileMail({profile,me,visible=true}:Props){
  const queue=useContext(QueueContext);
  const [book,setBook]=useState<MailBook>(),[session,setSession]=useState<MailSession>();
  const [syncError,warnSync]=useState("");
  const [status,info]=useState(""),[polling,setPolling]=useState(false),[error,fail]=useState("");
  const refresh=useRef(()=>{}),cursor=useRef(0),working=useRef(false);
  const live=!!workspaceRecords()?.linuxSites;
  const {id,deviceId}=me;
  useEffect(()=>{
    const controller=new AbortController();
    const {signal}=controller;
    openMail(profile,id,deviceId,signal,setBook,()=>{
      const s=queue?.snapshot(),r=s?.resources;
      if(s?.call||s?.budget?.blocked||r?.hold||r?.full)return 0;
      return s?.active||s?.limit||r?.weak?1:2;
    }).then(api=>{if(!signal.aborted)setSession(api);})
      .catch(e=>{if(!signal.aborted)fail(messageError(e));});
    return ()=>controller.abort();
  },[profile,id,deviceId,queue,me.revision]);
  useEffect(()=>{
    if(!session||!session.syncDevices)return;
    let active=true;
    const sync=()=>{void session.syncDevices().then(()=>{if(active)warnSync("");}).catch(e=>{if(active)warnSync("Обмен почтой · "+messageError(e));});};
    sync();
    window.addEventListener("altnet:private-replica",sync);
    return ()=>{active=false;window.removeEventListener("altnet:private-replica",sync);};
  },[session]);
  const interval=book?.settings.interval??0,background=book?.settings.background;
  useEffect(()=>{
    if(!live||!session||(!visible&&!background))return;
    let timer=0,done=false;
    const schedule=()=>{if(interval&&!done)timer=window.setTimeout(()=>void run(),document.hidden?Math.max(interval,180)*1000:interval*1000);};
    async function run(manual=false){
      if(done||!session)return;
      window.clearTimeout(timer);
      if(working.current||(!manual&&document.hidden&&!background)){schedule();return;}
      working.current=true;setPolling(true);
      try{
        const {blocked,alerts}=session.snapshot().settings;
        const peers=helperDevices(profile,[]).filter(p=>!blocked.includes(p.id));
        if(!peers.length){info("Нет доступных контактов");return;}
        const count=manual?peers.length:Math.min(3,peers.length);
        const before=new Set(session.snapshot().rows.map(r=>r.id));
        let added=0,partial=0,offline=0;
        for(let i=0;i<count&&!done;i++){
          const p=peers[cursor.current++%peers.length];
          try{
            const r=await session.poll(p.id,p.device);
            added+=r.added;
            partial+=r.failed;
            if(!r.direct)offline++;
          }catch(e){if(!done)info(messageError(e));return;}
        }
        if(done)return;
        info([added?"Новых писем — "+added:"Проверено устройств — "+count,offline?"вне связи — "+offline:"",
          partial?"часть писем ожидает загрузки":""].filter(Boolean).join(" · "));
        if(alerts!=="off"&&session.snapshot().settings.alerts===alerts&&"Notification" in window&&Notification.permission==="granted"&&
          session.snapshot().rows.some(r=>!r.sent&&!r.read&&normal(r)&&!before.has(r.id)&&(alerts==="all"||r.important))){
          try{new Notification("AltNet · Новая почта",{tag:"altnet-mail"});}catch{info("Уведомления системы недоступны.");}
        }
      }finally{working.current=false;setPolling(false);schedule();}
    }
    const start=()=>{if(interval)void run();};
    refresh.current=()=>void run(true);
    timer=window.setTimeout(start,500);
    window.addEventListener("online",start);
    document.addEventListener("visibilitychange",start);
    return ()=>{document.removeEventListener("visibilitychange",start);done=true;window.clearTimeout(timer);window.removeEventListener("online",start);};
  },[session,profile,live,visible,background,interval]);
  const due=book?.plans.find(p=>p.state==="waiting")?.at;
  useEffect(()=>{
    if(!session||!live||due===undefined)return;
    let done=false,timer=0;
    async function attempt(){
      if(done)return;
      try{
        if(Date.now()>=due!){
          const result=await session!.dispatch();
          if(!done&&result)info("Письмо передано в очередь.");
        }
      }catch(e){if(!done)info(messageError(e));}
      if(!done)timer=window.setTimeout(()=>void attempt(),30000);
    }
    timer=window.setTimeout(()=>void attempt(),Math.min(3600000,Math.max(0,due-Date.now())));
    return ()=>{done=true;window.clearTimeout(timer);};
  },[session,live,due,book?.plans]);
  if(!session||!book)return visible?<p role="status">{error||"Открываем защищённую почту…"}</p>:null;
  return <Mailbox {...{me,profile,visible,session,book,polling,live}} status={syncError||status} refresh={()=>refresh.current()}/>;
}
type MailProps=Props&{book:MailBook;session:MailSession;live:boolean;polling:boolean;status:string;refresh:()=>void};
function Mailbox({profile,me,visible,book,session,live,polling,status,refresh}:MailProps){
  const c=book.settings;
  const [folder,choose]=useState("inbox"),[active,setActive]=useState(""),[box,switchBox]=useState("*");
  const [prefs,settings]=useState(-1),[menu,toggle]=useState(false),[page,paginate]=useState(0);
  const [draft,compose]=useState<Editing>(),[query,search]=useState(""),[filter,filters]=useState(false);
  const [marked,select]=useState<string[]>([]),[time,tick]=useState(Date.now);
  const [notice,say]=useState(""),[busy,setBusy]=useState(false),[snooze,setSnooze]=useState("");
  const [ready,setReady]=useState<{id:string;index:number;file:File;url:string}>();
  const searchField=useRef<HTMLInputElement>(null),pane=useRef<HTMLElement>(null);
  const checkAttachment=useAttachmentCheck(visible && prefs<0 && !draft ? active : "",session,setReady);
  const name=(key:string)=>me.contacts.find(p=>p.id===key)?.callsign??short(key);
  const currentBox=box==="*"?c.primary:box;
  const alias=(id:string)=>{
    const value=(id===me.id?me:me.contacts.find(p=>p.id===id))?.mailName;
    const source=book.network??book.registry;
    return value&&(!source||registeredOwner(source,value)===id)?value:undefined;
  };
  const ownName=alias(me.id);
  const self=ownName?shortAddress(ownName,currentBox):address(profile,me.id,currentBox);
  const all=useMemo(()=>book.rows.filter(r=>box==="*"||myBox(r)===box),[book.rows,box]);
  const group=useMemo(()=>threads(all.filter(normal)),[all]);
  const row=all.find(r=>r.id===active);
  const copied=row&&book.copies?.includes(row.id);
  const delivery=row?.sent?book.routes.find(r=>r.to&&r.id===row.id):undefined;
  const history=(r:Row)=>c.group&&normal(r)?group(r):[r];
  const remind=(r:Row)=>!!c.remind&&normal(r)&&matchesFolder(r,"inbox",time)&&group(r)[0]===r&&time-sentAt(r)>=c.remind*86400000;
  const score=(r:Row)=>Number(remind(r))*2+Number(c.sort==="unread"?!r.read:c.sort==="important"&&r.important);
  const matches=(r:Row)=>matchesFolder(r,folder,time)&&matchesSearch(r,query,name(r.issuer)+(alias(r.issuer)?" "+shortAddress(alias(r.issuer)!,theirBox(r)):""));
  const seen=new Set<string>();
  const rows=all.filter(matches).sort((a,b)=>score(b)-score(a)||(c.sort==="old"?a.expires-b.expires:b.expires-a.expires))
    .filter(r=>{const key=history(r)[0].id;if(seen.has(key))return false;seen.add(key);return true;});
  const filterDraft=(d:Editing)=>(box==="*"||(d.from??"")===box)&&
    (d.address+" "+d.subject+" "+d.text).toLowerCase().includes(query.trim().toLowerCase());
  const drafts=book.drafts.filter(filterDraft),plans=book.plans.filter(p=>filterDraft(p.draft));
  const total=folder==="drafts"?drafts.length:folder==="plans"?plans.length:rows.length;
  const pages=Math.max(1,Math.ceil(total/c.pages)),at=Math.min(page,pages-1),start=at*c.pages;
  const slice=rows.slice(start,start+c.pages);
  const title=folders.find(([k])=>k===folder)?.[1]??c.tags.find(t=>"tag:"+t.key===folder)?.name;
  const count=(key:string)=>key==="drafts"?book.drafts.filter(d=>box==="*"||(d.from??"")===box).length:key==="plans"?
    book.plans.filter(p=>box==="*"||(p.draft.from??"")===box).length:
    all.filter(r=>matchesFolder(r,key,time)&&(key!=="inbox"||!r.read)).length;
  function open(id=""){setActive(id);setReady(undefined);setSnooze("");select([]);say("");toggle(false);pane.current?.scrollTo(0,0);}
  function navigate(key:string){choose(key);search("");paginate(0);filters(false);open();}
  async function act(run:()=>Promise<void>){
    if(busy)return;
    setBusy(true);say("");
    try{await run();}catch(e){say(messageError(e));}finally{setBusy(false);}
  }

  useEffect(()=>{
    const timer=setInterval(()=>tick(Date.now()),15000);
    return ()=>clearInterval(timer);
  },[]);
  useEffect(()=>{
    if(ready){
      const timer=window.setTimeout(()=>setReady(undefined),Math.min(60000,(row?.expires??0)-Date.now()));
      return ()=>{window.clearTimeout(timer);URL.revokeObjectURL(ready.url);};
    }
  },[ready,row?.expires]);
  const reading=visible&&prefs<0&&!draft?active:"";
  useEffect(()=>{
    if(!reading||c.readAfter<0)return;
    let timer=0;
    const arm=()=>{
      window.clearTimeout(timer);
      if(!document.hidden)timer=window.setTimeout(()=>{
        const r=session.snapshot().rows.find(x=>x.id===reading);
        if(r&&!r.read)void session.mark(reading).catch(e=>say(messageError(e)));
      },c.readAfter*1000);
    };
    arm();document.addEventListener("visibilitychange",arm);
    return ()=>{window.clearTimeout(timer);document.removeEventListener("visibilitychange",arm);};
  },[reading,c.readAfter,session]);
  function next(step:number){
    const i=rows.findIndex(r=>r.id===active);
    const index=i<0?start:i+step;
    const id=rows[index]?.id;
    if(id)paginate(Math.floor(index/c.pages));
    open(id);
  }
  function change(ids:string[],patch:Mark&{read?:boolean},label?:string){
    void act(async()=>{
      await session.change(ids,patch,label);
      select([]);
      if(active&&ids.includes(active)&&(patch.folder||patch.until||patch.read===false||label&&folder==="tag:"+label)){
        if(c.advance==="list"||patch.read===false)open();else next(c.advance==="next"?1:-1);
      }
    });
  }
  function write(r?:Row,forward=false,quick=""){
    const from=r?myBox(r):box==="*"?c.primary:box;
    const signature=c.signatures.find(s=>s.key===(r?c.replySignature:c.signature))?.text;
    const quote=r&&(forward||c.quote)?"\n\n"+stamp(sentAt(r))+" · "+(r.sent?"Я":name(r.issuer))+"\n> "+r.text.replace(/\n/g,"\n> "):"";
    const text=quick+(signature?"\n\n—\n"+signature:"")+quote;
    if(text.length>24000&&forward){say("Пересылаемый текст длиннее лимита. Выберите нужную часть вручную.");return;}
    const reply=r&&!forward;
    compose({key:uid(),updated:Date.now(),address:reply?address(profile,r.issuer,theirBox(r)):"",device:reply?r.device:"",
      from,reply:reply?r.id:undefined,subject:r?((forward?"Fwd: ":"Re: ")+r.subject.replace(/^re:\s*/i,"")).slice(0,160):"",
      text:text.length>24000?quick:text});
    setReady(undefined);toggle(false);
    say(text.length>24000?"Цитата слишком длинная и не вставлена.":forward&&r?.files.length?"Пересылается только текст. Выберите вложения заново.":"");
  }
  useEffect(()=>{
    if(!visible||!c.hotkeys||draft||prefs>=0)return;
    const key=(e:KeyboardEvent)=>{
      if(e.defaultPrevented||e.metaKey||e.ctrlKey||e.altKey||busy||(e.target as HTMLElement)?.closest?.("input,textarea,select,[contenteditable]"))return;
      switch(e.code){
        case "KeyC":write();break;
        case "Slash":searchField.current?.focus();break;
        case "KeyJ":next(1);break;
        case "KeyK":next(-1);break;
        case "KeyR":if(row)write(row);break;
        case "KeyE":if(row)change([row.id],{folder:"archive",until:0});break;
        case "KeyS":if(row)change([row.id],{star:!row.star});break;
        case "Escape":open();break;
        default:return;
      }
      e.preventDefault();
    };
    document.addEventListener("keydown",key);
    return ()=>document.removeEventListener("keydown",key);
  });
  function file(r:Row,index:number){
    void act(()=>checkAttachment(r,index,checked=>{
      const url=URL.createObjectURL(checked);
      setReady({id:r.id,index,file:checked,url});
      say("Проверка пройдена. Ссылка доступна до минуты или до закрытия письма.");
    }));
  }

  function showPrefs(i:number){toggle(false);settings(i);say("");}
  function updateQuery(s:string){search(s);paginate(0);open();}
  const ids=marked.length?marked:row?[row.id]:[];
  const items=all.filter(r=>ids.includes(r.id));
  const detail=!!(draft||row);
  if(!visible&&!draft)return null;
  const requests=book.searches.filter(r=>["found","incoming","conflict"].includes(r.state)&&r.question.until>time).length;
  if(prefs===21)return <MailDiscovery {...{profile,session,refresh,polling,live,status}} close={()=>settings(-1)}
    done={(peer,name)=>{settings(-1);write();compose(d=>d&&({...d,address:shortAddress(name),boundId:peer.id,device:peer.device}));}}/>;
  if(prefs===20)return <section className="pm-mail im"><button onClick={()=>settings(2)}>← К настройкам</button>
    <p>Локальный архив · только чтение</p><div className="im-scroll">
    {loadMailStore(Date.now(),true)?.messages.map(m=><details key={m.id}><summary>{m.subject}</summary><p>{m.from}</p><pre>{m.body}</pre></details>)}</div></section>;
  if(prefs>=0)return <section className="pm-mail im"><MailPreferences {...{me,profile,book,session}} start={prefs} close={()=>settings(-1)} legacy={()=>settings(20)}
    save={async(s,reapply)=>{await session.configure(s,reapply);settings(-1);
      if(box!=="*"&&box&&!s.boxes.includes(box))switchBox("*");
      if(folder.startsWith("tag:")&&!s.tags.some(t=>"tag:"+t.key===folder))navigate("inbox");
      say("Настройки сохранены.");}}/></section>;
  const actions=!!ids.length&&!draft&&<div className="im-bar im-tools">
    {marked.length>0&&<b>{marked.length}</b>}
    <button aria-label="Переключить прочтение" title="Прочитано / не прочитано" onClick={()=>change(ids,{read:items.some(i=>!i.read)})}>{items.some(i=>!i.read)?<MailOpen/>:<Mail/>}</button>
    <button title="Отметить" aria-label="Отметить" aria-pressed={items.every(i=>i.star)} onClick={()=>change(ids,{star:!items.every(i=>i.star)})}><Star/></button>
    <button title="Важное" aria-label="Важное" aria-pressed={items.every(i=>i.important)} onClick={()=>change(ids,{important:!items.every(i=>i.important)})}><Flag/></button>
    {items.some(i=>i.folder&&i.folder!=="normal"||i.until&&i.until>time)&&<button title="Восстановить" aria-label="Восстановить" onClick={()=>change(ids,{folder:"normal",until:0})}><ArchiveRestore/></button>}
    {items.some(i=>i.folder!=="archive")&&<button title="В архив" aria-label="В архив" onClick={()=>change(ids,{folder:"archive",until:0})}><Archive/></button>}
    {items.every(i=>!i.sent)&&<button title="Отложить" aria-label="Отложить" aria-pressed={!!snooze} onClick={()=>setSnooze(snooze?"":localDate(Date.now()+86400000))}><Clock3/></button>}
    {items.every(i=>!i.sent&&i.folder!=="spam")&&<button title="В спам" aria-label="В спам" onClick={()=>change(ids,{folder:"spam",until:0})}><Ban/></button>}
    {items.every(i=>i.folder==="trash")?<button onClick={()=>void act(async()=>{
      if(!window.confirm("Удалить выбранные письма безвозвратно с этого устройства?"))return;
      for(const r of items)await session.remove(r);
      open();
    })}>Удалить навсегда</button>:<button aria-label="В корзину" title="В корзину" onClick={()=>change(ids,{folder:"trash",until:0})}><Trash2/></button>}
    <select aria-label="Назначить ярлык" value="" onChange={e=>e.target.value==="+"?showPrefs(3):change(ids,{},e.target.value)}>
      <option value="">Ярлыки</option>{c.tags.map(t=><option key={t.key} value={t.key}>{items.every(i=>i.labels?.includes(t.key))?"Снять · ":""}{t.name}</option>)}
      <option value="+">Управление…</option>
    </select>
    {snooze&&<div className="im-bar"><input aria-label="Отложить до" type="datetime-local" value={snooze} onChange={e=>setSnooze(e.target.value)}/>
      <button disabled={!(Date.parse(snooze)>Date.now())} onClick={()=>{change(ids,{until:Date.parse(snooze),folder:"normal"});setSnooze("");}}>Готово</button></div>}
  </div>;
  const tags=(r:Row)=>c.tags.filter(t=>r.labels?.includes(t.key)).map(t=><span className="im-tag" key={t.key}><i style={{background:t.color}}/>{t.name}</span>);
  return <section className="pm-mail im" aria-label="Почта AltNet" data-theme={c.theme} data-density={c.density}
    data-detail={detail} data-single={!!draft||c.pane==="single"} data-menu={menu} hidden={!visible}>
    <header>
      <button className="im-menu" aria-expanded={menu} aria-label="Папки" disabled={!!draft} onClick={()=>toggle(!menu)}><Menu/></button>
      <span className="im-logo"><Mail/></span>
      <div className="im-brand"><h2>Почта</h2><small><LockKeyhole/>{route(profile)}<span>· {live?"сквозное шифрование":"локальный архив"}</span></small></div>
      <button className="im-address" title={self} aria-label="Копировать адрес" onClick={()=>void act(async()=>{
        await navigator.clipboard.writeText(self);say("Адрес профиля скопирован.");
      })}><Copy/><span>{ownName?self:(currentBox?currentBox+"+…"+me.id.slice(-6):short(me.id))+"@mail.alt"}</span></button>
      {!draft&&<>
        <button aria-label="Проверить почту" title="Проверить почту" disabled={!live||polling} onClick={refresh}><RefreshCw className={polling?"im-spin":""}/></button>
        <button aria-label="Настройки почты" title="Настройки почты" onClick={()=>showPrefs(0)}><Settings2/></button>
        <button className="pm-primary" aria-label="Написать" onClick={()=>write()}><PenLine/><span>Написать</span></button>
      </>}
    </header>
    {!draft&&requests>0&&<button className="im-notice" onClick={()=>showPrefs(21)}>Поиск адресов · требуют внимания — {requests}</button>}
    {notice&&<div className="im-notice" role="status">{notice}<button onClick={()=>say("")} aria-label="Скрыть"><X/></button></div>}
    <div className="im-grid">
      {!draft&&<nav aria-label="Папки писем">
        <div className="im-bar"><select value={box} aria-label="Ящик" onChange={e=>{switchBox(e.target.value);navigate("inbox");}}>
          <option value="*">Все ящики</option><option value="">Основной</option>{c.boxes.map(b=><option key={b}>{b}</option>)}</select>
          <button aria-label="Управление ящиками" onClick={()=>showPrefs(2)}><Plus/></button></div>
        {folders.map(([key,label,Icon])=><button key={key} data-folder={key} onClick={()=>navigate(key)} aria-current={folder===key}>
          <Icon/>{label}<small>{count(key)||""}</small></button>)}
        <button onClick={()=>showPrefs(21)}><Search/>Поиск адресов<small>{requests||""}</small></button>
        <button className="im-add" onClick={()=>showPrefs(3)}>Ярлыки<Plus/></button>
        {c.tags.map(t=><button key={t.key} aria-current={folder==="tag:"+t.key} onClick={()=>navigate("tag:"+t.key)}>
          <Tag style={{color:t.color}}/>{t.name}<small>{count("tag:"+t.key)||""}</small></button>)}
        <div className="im-safety"><ShieldCheck/><small>Только внутри AltNet</small></div>
      </nav>}
      {!draft&&<aside>
        <div className="im-find"><Search/><input ref={searchField} aria-label="Поиск в папке" placeholder="Поиск в папке" value={query} onChange={e=>updateQuery(e.target.value)}/>
          {query&&<button aria-label="Очистить поиск" onClick={()=>updateQuery("")}><X/></button>}
          <button aria-label="Фильтры поиска" aria-pressed={filter} onClick={()=>filters(!filter)}><SlidersHorizontal/></button>
        </div>
        {filter&&<div className="im-bar im-tools">
          {["is:unread","has:file","is:starred","from:","to:","subject:"].map((k,i)=><button key={k} onClick={()=>{
            updateQuery((query+" "+k).trim());searchField.current?.focus();
          }}>{["Непрочитанные","С файлом","Со звездой","От кого","Кому","Тема"][i]}</button>)}
        </div>}
        <div className="im-bar im-listhead">
          {!!slice.length&&<input type="checkbox" aria-label="Выбрать страницу" checked={slice.every(r=>marked.includes(r.id))} onChange={e=>{open();select(e.target.checked?slice.map(r=>r.id):[]);}}/>}
          <h3>{title}</h3><small>{total}</small>
          {pages>1&&<><button aria-label="Предыдущая страница" disabled={!at} onClick={()=>{open();paginate(at-1);}}><ChevronLeft/></button>
            {at+1}/{pages}<button aria-label="Следующая страница" disabled={at>=pages-1} onClick={()=>{open();paginate(at+1);}}><ChevronRight/></button></>}
        </div>
        {!!marked.length&&actions}
        <div className="im-list" key={folder+at}>
          {slice.map(r=><div key={r.id} className="im-entry" data-active={active===r.id||marked.includes(r.id)} data-unread={!r.read}>
            <input type="checkbox" aria-label={"Выбрать "+r.subject} checked={marked.includes(r.id)} onChange={e=>{
              setActive("");select(e.target.checked?[...marked,r.id]:marked.filter(id=>id!==r.id));
            }}/>
            <button className="pm-item" onClick={()=>open(r.id)}>
              <span><b>{name(r.issuer)}</b>{r.important&&<Flag/>}{r.files.length>0&&<Paperclip/>}
                {history(r).length>1&&<small>×{history(r).length}</small>}<time>{stamp(sentAt(r))}</time></span>
              <strong>{r.subject}</strong>
              {c.snippets&&<small>{r.text||"Вложение"}</small>}
              {(!!r.labels?.length||remind(r)||r.until&&r.until>time||myBox(r))&&<span className="im-tags">
                {remind(r)&&<small>Ждёт ответа</small>}{!!r.until&&r.until>time&&<small>До {stamp(r.until)}</small>}
                {myBox(r)&&<small>{myBox(r)}</small>}{tags(r)}</span>}
            </button>
            <button aria-label="Звезда" aria-pressed={!!r.star} onClick={()=>change([r.id],{star:!r.star})}><Star/></button>
            {c.hover&&r.folder!=="trash"&&<div className="im-hover">
              <button aria-label="Быстро архивировать" onClick={()=>change([r.id],{folder:"archive",until:0})}><Archive/></button>
              <button aria-label="Быстро удалить" onClick={()=>change([r.id],{folder:"trash",until:0})}><Trash2/></button>
            </div>}
          </div>)}
          {folder==="drafts"&&drafts.slice(start,start+c.pages).map(d=><div className="im-entry" key={d.key}><FilePenLine/>
            <button className="pm-item" onClick={()=>{say("");compose(d);}}><strong>{d.subject||"Без темы"}</strong><small>{d.text||d.address}</small><time>{stamp(d.updated)}</time></button>
            <button aria-label="Удалить черновик" onClick={()=>void act(async()=>{if(window.confirm("Удалить черновик?"))await session.discard(d.key);})}><Trash2/></button></div>)}
          {folder==="plans"&&plans.slice(start,start+c.pages).map(p=><div className="im-setting" key={p.draft.key}>
            <b>{p.auto?"Автоответ · ":""}{p.draft.subject}</b>
            <p>{p.state==="uncertain"?"Проверьте «Отправленные» перед повтором":p.state==="sending"?"Передаётся":stamp(p.at)}</p>
            <small>{p.draft.address}</small>
            <button disabled={p.state==="sending"} onClick={()=>void act(async()=>{await session.unschedule(p.draft.key);navigate("drafts");})}>Вернуть в черновики</button>
            <button disabled={p.state==="sending"} onClick={()=>void act(async()=>{if(window.confirm("Удалить из очереди?"))await session.unschedule(p.draft.key,true);})}>Удалить</button>
          </div>)}
          {!total&&<div className="im-empty"><Inbox/><h3>{query?"Ничего не найдено":"Здесь пока пусто"}</h3>
            <p>{query?"Проверьте запрос или откройте «Вся почта».":folder==="inbox"?"Письма от проверенных контактов появятся здесь.":folder==="plans"?"Задайте дату в редакторе письма.":title}</p></div>}
        </div>
        <small aria-live="polite">{polling?"Проверяем почту…":status||"Архив зашифрован на устройстве"}</small>
      </aside>}
      <article ref={pane} key={draft?.key??active}>
        {draft?<MailComposer {...{profile,session,live,c,alias}} initial={draft} close={(msg,id)=>{
          compose(undefined);
          if(id){switchBox("*");navigate("sent");setActive(id);}
          else if(msg)navigate("plans");
          say(msg??"");
        }}/>:row?<div className="im-body">
          <div className="im-bar"><button onClick={()=>open()}><ArrowLeft/>К списку</button>
            <button aria-label="Предыдущее письмо" onClick={()=>next(-1)}><ChevronLeft/></button>
            <button aria-label="Следующее письмо" onClick={()=>next(1)}><ChevronRight/></button></div>
          {actions}
          <h2>{row.subject}</h2>
          <div className="im-bar im-by"><span className="im-avatar">{name(row.issuer).slice(0,1).toUpperCase()}</span>
            <div><b>{row.sent?"Кому · ":""}{name(row.issuer)}</b><small>{stamp(sentAt(row))} · {route(profile)}</small></div>{tags(row)}</div>
          <details><summary>Адреса и устройство</summary>
            <p>Ваш ящик · {address(profile,me.id,myBox(row))}</p>
            {alias(row.issuer)&&<p>Имя в текущей карточке · {shortAddress(alias(row.issuer)!,theirBox(row))}</p>}
            <p>Контакт · {address(profile,row.issuer,theirBox(row))}</p>
            <p>Устройство контакта · {short(row.device)}</p></details>
          {history(row).filter(r=>r!==row).map(r=><details key={r.id}><summary>{r.sent?"Я":name(r.issuer)} · {stamp(sentAt(r))} · {r.subject}</summary>
            <MailText text={r.text} c={c}/><button onClick={()=>open(r.id)}>Открыть письмо</button></details>)}
          <MailText text={row.text} c={c}/>
          {copied&&<small>Копия с другого устройства.</small>}
          {row.files.map((f,i)=><div className="im-setting" key={i}>
            <span><Paperclip/> {f.kind.toUpperCase()} · {size(f.size)}</span>
            {copied&&<MailCopy key={row.id+i} profile={profile} id={row.id} index={i}/>}
            {!copied&&!row.sent&&(ready?.id===row.id&&ready.index===i?<a download={ready.file.name} href={ready.url}><Download/> Сохранить {ready.file.name}</a>:
              <button disabled={busy||!live||row.expires<=time} onClick={()=>file(row,i)}>Проверить {i+1} и скачать</button>)}
          </div>)}
          {!copied&&(row.sent||!!row.files.length)&&<small>{row.expires<=time?"Срок получения истёк":"Доступно для получения до "+stamp(row.expires)}</small>}
          {copied?null:row.delivered?<small role="status">Доставлено на устройство. Прочтение не подтверждается.</small>:
          delivery?<small role="status">{
            delivery.until<=time?"Время пересылки истекло. Подтверждения нет.":delivery.attempts.length?
            "Ждём подтверждения получателя. Маршрутов опробовано — "+delivery.attempts.length:"Пока нет доступного посредника."}</small>:
          row.sent&&<button disabled={busy||!live||row.expires<=time} onClick={()=>void act(async()=>{
            const p=await session.proof(row);
            say(p.copies>=p.required?"Хранение подтверждено. Это не подтверждает прочтение.":p.assigned?"Пока недостаточно копий. Оставайтесь в сети.":"Выдача только с этого устройства.");
          })}><CheckCheck/>Проверить хранение</button>}
          <div className="im-bar"><button className="pm-primary" onClick={()=>write(row)}><Reply/>Ответить</button>
            <button onClick={()=>write(row,true)}><Forward/>Переслать</button></div>
          {c.quick&&!row.sent&&normal(row)&&<div className="im-bar im-quick">{["Спасибо!","Хорошо","Отвечу позже"].map(t=>
            <button key={t} onClick={()=>write(row,false,t)}>{t}</button>)}</div>}
        </div>:<div className="im-empty im-welcome">
          <div className="im-badge"><Mail/><ShieldCheck/></div>
          <h2>{marked.length?"Выбрано писем · "+marked.length:"Защищённая почта"}</h2>
          <p>{marked.length?"Выберите действие над письмами.":"Откройте письмо или напишите проверенному контакту. Переписка останется внутри AltNet."}</p>
          {!marked.length&&<button onClick={()=>showPrefs(2)}>Мои ящики <ChevronRight/></button>}
        </div>}
      </article>
    </div>
  </section>;
}

// Пока идёт локальная проверка, пользователь может уйти и снова открыть то же письмо.
function useAttachmentCheck(id:string,session:MailSession,clear:(value:undefined)=>void){
  const generation=useRef(0);
  useLayoutEffect(()=>{
    const view=generation.current;
    clear(undefined);
    return ()=>{generation.current=view+1;};
  },[id,session,clear]);

  return async (row:Row,index:number,accept:(file:File)=>void)=>{
    if(!id||row.id!==id)return;
    const view=generation.current;
    try{
      const file=await session.file(row,index);
      if(generation.current!==view)return;
      if(row.expires<=Date.now())throw Error("Срок вложения истёк.");
      accept(file);
    }catch(error){
      if(generation.current===view)throw error;
    }
  };
}
