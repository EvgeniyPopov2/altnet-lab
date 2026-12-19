import {QueueContext} from "../components/downloadContext";
import {useContext,useEffect,useRef,useState} from "react";
import {ArrowLeft,CheckCheck,Copy,Download,FilePenLine,Inbox,LockKeyhole,Mail,MailOpen,Paperclip,PenLine,RefreshCw,Reply,Save,Send,ShieldCheck,Trash2,X} from "lucide-react";
import type {Profile,ProfileView} from "../core/identity/accountService";
import {helperDevices} from "../core/identity/fileTransfer";
import {attachmentAccept,attachmentHint} from "../core/security/cdr";
import {workspaceRecords} from "../core/nativeWorkspaceRecords";
import {address,type Draft} from "../core/mail/letter";
import {openMail,sentAt,type MailBook,type MailSession,type Row} from "../core/mail/mailbox";
import Legacy from "./Mail";
import ExternalMail from "./ExternalMail";
import "./profileMail.css";

const empty=():Draft=>({address:"",device:"",subject:"",text:""});
const stamp=(time:number)=>new Date(time).toLocaleString("ru-RU",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
const short=(id:string)=>id.slice(0,8)+"…"+id.slice(-6);
const size=(n:number)=>n<1024?n+" Б":n<1048576?Math.ceil(n/1024)+" КиБ":(n/1048576).toFixed(1)+" МиБ";
const fail=(e:unknown)=>e instanceof Error&&/[а-яё]/i.test(e.message)?e.message:"Не удалось завершить операцию. Проверьте соединение и место в очереди.";
type Props={profile:Profile;me:ProfileView};
export default function ProfileMail(props:Props){
  const [outside,show]=useState(false);
  const allowed=props.profile==="fast"&&workspaceRecords()?.linuxSites;
  if(allowed&&outside)return <ExternalMail me={props.me} back={()=>show(false)}/>;
  return <InternalMail {...props} external={allowed?()=>show(true):undefined}/>;
}

function InternalMail({profile,me,external}:Props&{external?:()=>void}){
  const queue=useContext(QueueContext);
  const saved=useRef<Draft|undefined>(undefined);
  const [ready,setReady]=useState<{id:string;index:number;file:File;url:string}>();
  const [book,setBook]=useState<MailBook>(),[session,setSession]=useState<MailSession>();
  const [folder,setFolder]=useState<"inbox"|"sent">("inbox"),[active,setActive]=useState("");
  const [draft,setDraft]=useState<Draft>(),[files,setFiles]=useState<File[]>([]);
  const [notice,say]=useState(""),[status,info]=useState(""),[busy,setBusy]=useState(false),[polling,setPolling]=useState(false);
  const [filter,search]=useState(""),[legacy,showLegacy]=useState(false);
  const current=useRef<AbortSignal|null>(null),refresh=useRef(()=>{}),picker=useRef<HTMLInputElement>(null);
  const {id,deviceId}=me;
  const live=!!workspaceRecords()?.linuxSites;
  const self=address(profile,id),contacts=helperDevices(profile,[]);
  const route=profile==="anon"?"Tor":"Yggdrasil";
  const choices=contacts.filter(p=>address(profile,p.id)===draft?.address.trim().toLowerCase());
  const name=(key:string)=>me.contacts.find(c=>c.id===key)?.callsign??short(key);
  const row=book?.rows.find(r=>r.id===active);
  const rows=book?.rows.filter(r=>r.sent===(folder==="sent")&&
    [name(r.issuer),r.subject,r.text].join(" ").toLowerCase().includes(filter.trim().toLowerCase()))??[];
  const unread=book?.rows.filter(r=>!r.sent&&!r.read).length??0;
  useEffect(()=>{
    if(ready){
      const timer=window.setTimeout(()=>setReady(undefined),60000);
      return ()=>{window.clearTimeout(timer);URL.revokeObjectURL(ready.url);};
    }
  },[ready]);
  useEffect(()=>{
    const controller=new AbortController();
    const {signal}=controller;
    current.current=signal;
    openMail(profile,id,deviceId,signal,setBook,()=>{
      const s=queue?.snapshot();
      const r=s?.resources;
      if(s?.call||s?.budget?.blocked||r?.hold||r?.full)return 0;
      return s?.active||s?.limit||r?.weak?1:2;
    }).then(api=>{if(!signal.aborted)setSession(api);})
      .catch(e=>{if(!signal.aborted)say(fail(e));});
    return ()=>controller.abort();
  },[profile,id,deviceId,queue]);
  useEffect(()=>{
    if(!live||!session||legacy)return;
    let timer=0,running=false,done=false,next=0;
    async function run(manual=false){
      if(running||done)return;
      if(!manual&&document.hidden){window.clearTimeout(timer);timer=window.setTimeout(()=>void run(),180000);return;}
      running=true;
      window.clearTimeout(timer);
      setPolling(true);
      try{
        const peers=helperDevices(profile,[]);
        if(!peers.length){info("Добавьте контакт в профиле.");return;}
        const count=manual?peers.length:Math.min(3,peers.length);
        let added=0,partial=0,offline=0;
        for(let i=0;i<count&&!done;i++){
          const p=peers[next++%peers.length];
          try{
            const r=await session!.poll(p.id,p.device);
            added+=r.added;
            partial+=r.failed;
            if(!r.direct)offline++;
          }catch(e){if(!done)info(fail(e));return;}
        }
        if(!done)info([added?"Новых писем — "+added:"Проверено устройств — "+count,offline?"вне связи — "+offline:"",
          partial?"часть писем ожидает загрузки":""].filter(Boolean).join(" · "));
      }finally{
        running=false;
        if(!done){setPolling(false);timer=window.setTimeout(()=>void run(),document.hidden?180000:45000);}
      }
    }
    const start=()=>void run();
    refresh.current=()=>void run(true);
    timer=window.setTimeout(start,500);
    window.addEventListener("online",start);
    document.addEventListener("visibilitychange",start);
    return ()=>{document.removeEventListener("visibilitychange",start);done=true;window.clearTimeout(timer);window.removeEventListener("online",start);};
  },[session,profile,legacy,live]);
  async function act(work:()=>Promise<void>){
    if(busy)return;
    setBusy(true);say("");
    try{await work();}catch(e){say(fail(e));}finally{setBusy(false);}
  }
  function close(){setReady(undefined);saved.current=undefined;setActive("");setDraft(undefined);setFiles([]);}
  function compose(d:Draft){close();saved.current=d===book?.draft?d:undefined;setDraft(d);say("");}
  function select(r:Row){
    close();say("");setActive(r.id);
    if(!r.read)void act(()=>session!.mark(r.id));
  }
  function send(){
    if(!draft||!session)return;
    void act(async()=>{
      const result=await session.send(draft,files,saved.current);
      close();setFolder("sent");setActive(result.id);search("");
      say(!result.archived?"Конверт уже в очереди. Не отправляйте повторно. Проверьте архив.":
        result.helpers?"В очереди. Дождитесь подтверждения хранителя перед отключением.":
        "Хранитель не назначен. Оставайтесь в сети до получения письма.");
    });
  }
  function proof(r:Row){
    void act(async()=>{
      const p=await session!.proof(r);
      say(p.copies>=p.required?"Хранение подтверждено. Получатель сможет забрать письмо у доступных доверенных хранителей.":
        p.assigned?"Пока недостаточно подтверждений хранения. Оставайтесь в сети.":"Выдача только с этого устройства. Оставайтесь в сети.");
    });
  }
  function download(r:Row,i:number){
    void act(async()=>{
      const file=await session!.file(r,i);
      current.current!.throwIfAborted();
      setReady({id:r.id,index:i,file,url:URL.createObjectURL(file)});
      say("Проверка пройдена. Ссылка для сохранения доступна одну минуту.");
    });
  }
  if(legacy)return <div className="pm-legacy">
    <button onClick={()=>showLegacy(false)}>← Вернуться в защищённую почту</button>
    <p>Старый локальный раздел · демонстрационные статусы · без отправки в сеть</p>
    <Legacy profile={profile}/>
  </div>;
  return <section className="pm-mail" aria-label="Почта AltNet" data-detail={!!(draft||row)}>
    <header>
      <span className="pm-stamp"><Mail size={21}/></span>
      <div><h2>Почта</h2><small><LockKeyhole size={12}/>{route} · сквозное шифрование</small></div>
      {external&&<button disabled={busy||!!draft} data-external-mail onClick={external}>Внешняя почта</button>}
      <button title={self} onClick={()=>void act(async()=>{await navigator.clipboard.writeText(self);say("Адрес профиля скопирован.");})}>
        <Copy size={15}/><span className="pm-copy">{short(id)}@{profile}.alt</span></button>
      <button className="pm-primary" disabled={busy||!session||!!draft} onClick={()=>compose(empty())}><PenLine size={16}/>Написать</button>
    </header>
    {!live&&<p role="status">Сетевая доставка и проверка вложений работают в установленном клиенте Ubuntu. Здесь доступны черновики.</p>}
    {(notice||busy)&&<p role="status">{busy?"Выполняется проверка…":notice}</p>}
    <div className="pm-split">
      <aside>
        <nav>
          <button disabled={busy||!!draft} aria-pressed={folder==="inbox"} onClick={()=>{close();setFolder("inbox");}}><Inbox size={15}/>Входящие {unread||""}</button>
          <button disabled={busy||!!draft} aria-pressed={folder==="sent"} onClick={()=>{close();setFolder("sent");}}><Send size={14}/>Исходящие</button>
          <button disabled={!session||!live||polling} title="Проверить все контакты" aria-label="Проверить все контакты" onClick={()=>refresh.current()}><RefreshCw size={15} className={polling?"pm-spin":""}/></button>
        </nav>
        <input type="search" placeholder="Поиск по письмам" aria-label="Поиск по письмам" value={filter} onChange={e=>search(e.target.value)}/>
        {book?.draft&&<div className="pm-line">
          <button disabled={busy||!!draft} onClick={()=>compose(book.draft!)}><FilePenLine size={16}/>Черновик · {book.draft.subject||"Без темы"}</button>
          <button disabled={busy||!!draft} aria-label="Удалить черновик" onClick={()=>{if(window.confirm("Удалить сохранённый черновик?"))void act(()=>session!.save());}}><Trash2 size={15}/></button>
        </div>}
        <div className="pm-list">{rows.map(r=>
          <button key={r.id} className="pm-item" disabled={busy||!!draft} aria-current={r===row} onClick={()=>select(r)}>
            <span>{r.read?<MailOpen size={14}/>:<Mail size={15}/>} {name(r.issuer)} <time>{stamp(sentAt(r))}</time></span>
            <b>{r.files.length>0&&<Paperclip size={13}/>} {r.subject}</b>
            <span>{r.text||"Вложение"}</span>
          </button>)}
          {!rows.length&&<p>{filter?"Ничего не найдено":folder==="sent"?"Нет исходящих писем":"Входящих писем пока нет"}</p>}
        </div>
        <small aria-live="polite">{polling?"Проверяем почту…":status}</small>
        {localStorage.getItem("altnet.mail.store.v1")&&<button disabled={busy||!!draft} onClick={()=>showLegacy(true)}>Локальный архив прежней версии</button>}
      </aside>
      <article>
        {draft?<form onSubmit={e=>{e.preventDefault();send();}} autoComplete="off">
          <div className="pm-line"><h2>Новое письмо</h2><button type="button" disabled={busy} aria-label="Закрыть письмо" onClick={()=>{
            if(!(draft.text||draft.subject||files.length)||window.confirm("Закрыть без сохранения изменений?"))close();
          }}><X size={17}/></button></div>
          <fieldset disabled={busy}>
            <label>Контакт и устройство
              <select value={choices.some(p=>p.device===draft.device)?draft.address+"|"+draft.device:""} onChange={e=>{
                const [email,device]=e.target.value.split("|");
                setDraft({...draft,address:email,device:device??""});
              }}>
                <option value="">Выберите получателя</option>
                {contacts.map(p=><option key={p.id+p.device} value={address(profile,p.id)+"|"+p.device}>{p.label} · {short(p.id)}</option>)}
              </select>
            </label>
            <label>Кому
              <input value={draft.address} placeholder={"Адрес @"+profile+".alt"} spellCheck={false} maxLength={120} onChange={e=>{
                const email=e.target.value.trim().toLowerCase(),list=contacts.filter(p=>address(profile,p.id)===email);
                setDraft({...draft,address:email,device:list.length===1?list[0].device:""});
              }}/>
            </label>
            {draft.address&&!draft.device&&<small>{choices.length?"Выберите устройство контакта выше.":external?"Здесь нужен адрес проверенного контакта. Для обычного адреса закройте письмо и выберите «Внешняя почта».":"Нужен адрес проверенного контакта этого профиля. Обычная почта не подключена."}</small>}
            <input aria-label="Тема" placeholder="Тема" maxLength={160} value={draft.subject} onChange={e=>setDraft({...draft,subject:e.target.value})}/>
            <textarea aria-label="Текст письма" placeholder="Напишите письмо…" maxLength={24000} value={draft.text} onChange={e=>setDraft({...draft,text:e.target.value})}/>
            {files.map((f,i)=><button type="button" key={i} onClick={()=>setFiles(files.filter((_,j)=>i!==j))}><X size={14}/>{f.name} · {size(f.size)}</button>)}
            <input type="file" ref={picker} multiple hidden accept={attachmentAccept()} onChange={e=>{
              const next=[...files,...Array.from(e.target.files??[])];e.target.value="";
              if(next.length>4||next.reduce((n,f)=>n+f.size,0)>10*1024*1024)say("Выберите до четырёх файлов общим размером до 10 МиБ.");
              else{setFiles(next);say("");}
            }}/>
            <small>До 4 файлов. {attachmentHint()} Черновик сохраняет только адрес и текст.</small>
            <div className="pm-line">
              <button type="button" disabled={!live} onClick={()=>picker.current?.click()}><Paperclip size={15}/>Прикрепить</button>
              <button type="button" disabled={!session} onClick={()=>void act(async()=>{
                if(book?.draft&&saved.current!==book.draft&&!window.confirm("Заменить сохранённый черновик?"))return;
                await session!.save(draft);saved.current=draft;say("Черновик зашифрован и сохранён.");
              })}><Save size={15}/>Сохранить</button>
              <button className="pm-primary" type="submit" disabled={!live||!session||!choices.some(p=>p.device===draft.device)||!draft.subject.trim()||(!draft.text.trim()&&!files.length)}><Send size={15}/>Отправить</button>
            </div>
          </fieldset>
        </form>:row?<div className="pm-body">
          <div className="pm-line"><button onClick={close} disabled={busy}><ArrowLeft size={16}/>К списку</button>
            <time>{stamp(sentAt(row))}</time>
            <button disabled={busy} title="Удалить у себя" aria-label="Удалить у себя" onClick={()=>void act(async()=>{
              if(!window.confirm("Удалить письмо и локальную копию? Уже переданные копии останутся у других участников."))return;
              await session!.remove(row);close();
            })}><Trash2 size={16}/></button></div>
          <h2>{row.subject}</h2>
          <b>{row.sent?"Кому":"От кого"} · {name(row.issuer)}</b>
          <details><summary>{short(row.issuer)}@{profile}.alt</summary>{address(profile,row.issuer)}<br/>Устройство · {row.device}</details>
          <p>{row.text}</p>
          {row.files.map((f,i)=>ready?.id===row.id&&ready.index===i&&row.expires>Date.now()?
            <a key={i} className="pm-save" href={ready.url} download={ready.file.name}><Download size={15}/>Сохранить · {ready.file.name}</a>:
            <button key={i} disabled={busy||row.sent||row.expires<=Date.now()||!live} onClick={()=>download(row,i)}>
            <Paperclip size={15}/>{row.sent?"Вложение":"Проверить"} {i+1} · {f.kind.toUpperCase()} · {size(f.size)}
          </button>)}
          <small>{row.expires<=Date.now()?"Срок выдачи истёк":(row.sent?"В очереди до ":row.files.length?"Вложения доступны до ":"Письмо сохранено · ")+stamp(row.sent||row.files.length?row.expires:sentAt(row))}</small>
          {row.sent?<button disabled={busy||!live||row.expires<=Date.now()} onClick={()=>proof(row)}><CheckCheck size={16}/>Проверить хранение</button>:
            <button className="pm-primary" disabled={busy} onClick={()=>compose({...empty(),address:address(profile,row.issuer),device:row.device,
              subject:(row.subject.startsWith("Re: ")?row.subject:"Re: "+row.subject).slice(0,160)})}><Reply size={15}/>Ответить</button>}
        </div>:<div className="pm-welcome">
          <ShieldCheck size={44} strokeWidth={1.4}/>
          <h2>Личная почта AltNet</h2>
          <p>Передача через {route}. Пока раздел открыт, почта проверяет письма у контактов и доверенных хранителей.</p>
          <p>Очередь действует 7 дней. Если вы оба бываете вне сети, проверьте хранение перед выходом. Получателю тоже нужен доступ к хранителю.</p>
          <details><summary>Мой адрес</summary>{self}</details>
        </div>}
      </article>
    </div>
  </section>;
}
