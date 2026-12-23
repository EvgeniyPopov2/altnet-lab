import MessageSiteText from "../components/MessageSiteText";
import {useEffect,useRef,useState} from "react";
import {Bold,CalendarClock,Eye,Italic,Paperclip,PenLine,Quote,Save,Send,Trash2,X} from "lucide-react";
import {helperDevices} from "../core/identity/fileTransfer";
import type {Profile} from "../core/identity/accountService";
import {attachmentAccept,attachmentHint} from "../core/security/cdr";
import {registeredOwner} from "../core/mail/nameRegistry";
import {address,shortDestination,MAIL_BYTES,MAIL_FILES} from "../core/mail/letter";
import {localDate,type Editing,type Settings} from "../core/mail/organizer";
import type {MailSession} from "../core/mail/mailbox";

import {SearchAddress} from "./MailDiscovery";
import {messageError,size,short} from "../core/mail/presentation";
export function MailText({text,c}:{text:string;c:Settings}){
  return <div className="im-copy" data-font={c.font} style={{fontSize:c.size}}>
    {c.markup?text.split("\n").map((s,i)=><div key={i} className={s.startsWith("> ")?"im-quote":""}>
      {s.replace(/^> /,"").split(/(\*\*[^*\n]{1,2048}\*\*|_[^_\n]{1,2048}_)/g).map((w,j)=>j%2?
        (w.startsWith("_")?<em key={j}><MessageSiteText text={w.slice(1,-1)}/></em>:<strong key={j}><MessageSiteText text={w.slice(2,-2)}/></strong>):<MessageSiteText key={j} text={w}/>)}{!s&&<br/>}
    </div>):<MessageSiteText text={text}/>}
  </div>;
}
type Props={profile:Profile;alias:(id:string)=>string|undefined;initial:Editing;session:MailSession;live:boolean;c:Settings;close:(msg?:string,id?:string)=>void};
export default function MailComposer({profile,alias,initial,session,live,c,close}:Props){
  const [d,set]=useState(initial),[files,attach]=useState<File[]>([]);
  const [pending,wait]=useState(false),[preview,show]=useState(false),[later,plan]=useState(""),[status,say]=useState("");
  const [undo,setUndo]=useState<{finish:()=>void;seconds:number}>();
  const picker=useRef<HTMLInputElement>(null),editor=useRef<HTMLTextAreaElement>(null);
  const controls=useRef<HTMLFormElement>(null);
  const busy=pending||!!undo;
  const peers=helperDevices(profile,[]).filter(p=>!c.blocked.includes(p.id));
  function resolve(value:string){
    try{
      const target=session.lookup(value);
      return {target,list:peers.filter(p=>p.id===target.id)};
    }catch(e){return {list:[],reason:messageError(e)};}
  }
  const {target,list:choices,reason}=resolve(d.address),peer=choices.find(p=>p.device===d.device);
  const registry=session.snapshot().network??session.snapshot().registry;
  const aliasQuery=registry&&/^[a-z0-9+_@.-]{1,120}$/.test(d.address)?shortDestination(d.address)?.name:undefined;
  const search=live&&!target&&session.discovery.canAsk(d.address);
  const changed=target?.alias&&d.boundId&&target.id!==d.boundId;
  const valid=!!peer&&target?.pinned&&(!target.alias||d.boundId===target.id)&&live&&(!d.from||c.boxes.includes(d.from))&&!!d.subject.trim()&&!!(d.text.trim()||files.length);
  const change=(patch:Partial<Editing>)=>{set({...d,...patch,updated:Date.now()});say("");};
  useEffect(()=>{
    if(!c.autosave||pending||d===initial)return;
    const t=setTimeout(()=>void session.saveDraft(d).then(()=>say("Черновик сохранён"),e=>say(messageError(e))),500);
    return ()=>clearTimeout(t);
  },[c.autosave,d,initial,session,pending]);
  async function act(run:()=>Promise<void>){
    wait(true);say("");
    try{await run();}catch(e){say(messageError(e));}
    finally{wait(false);}
  }
  async function deliver(archive:boolean){
    await act(async()=>{
      if(!valid)throw Error("Проверьте адрес и поля письма.");
      const archiveId=archive?d.reply:undefined;
      if(later){
        if(files.length)throw Error("Для отложенной отправки уберите вложения.");
        await session.schedule(d,new Date(later).getTime(),archiveId);
        close("Запланировано. Отправка при запущенном приложении и разблокированном профиле.");
        return;
      }
      const result=await session.send(d,files,d,archiveId);
      close(!result.archived?"Конверт уже в очереди. Не отправляйте повторно. Проверьте архив.":result.routed?
        "В очереди на пересылку. Дождитесь подтверждения получателя.":result.helpers?
        "В очереди. Проверьте хранение перед отключением.":"Хранитель не назначен. Оставайтесь в сети до получения письма.",result.id);
    });
  }
  function send(archive:boolean){
    if(!valid||busy)return;
    if(!later&&c.undo)setUndo({finish:()=>void deliver(archive),seconds:c.undo});
    else void deliver(archive);
  }
  useEffect(()=>{
    if(!undo)return;
    const timer=setTimeout(()=>{
      if(undo.seconds>1)setUndo({...undo,seconds:undo.seconds-1});
      else{setUndo(undefined);undo.finish();}
    },1000);
    return ()=>clearTimeout(timer);
  },[undo]);
  function insert(prefix:string,suffix=""){
    const input=editor.current;
    const a=input?.selectionStart??d.text.length,b=input?.selectionEnd??a;
    const selected=d.text.slice(a,b);
    const value=prefix==="> "?selected.split("\n").map(s=>"> "+s).join("\n"):prefix+selected+suffix;
    const text=d.text.slice(0,a)+value+d.text.slice(b);
    if(text.length>24000){say("Письмо длиннее 24 000 знаков.");return;}
    change({text});
    requestAnimationFrame(()=>{input?.focus();input?.setSelectionRange(a+prefix.length,a+value.length-suffix.length);});
  }
  return <form className="im-write" ref={controls} autoComplete="off" onSubmit={e=>{e.preventDefault();send(false);}}
    onKeyDown={e=>{if(c.hotkeys&&e.key==="Enter"&&(e.ctrlKey||e.metaKey)){e.preventDefault();send(false);}}}>
    <div className="im-bar"><PenLine/><h2>{d.reply?"Ответ":"Новое письмо"}</h2>
      <button type="button" disabled={busy} aria-label="Закрыть письмо" onClick={()=>void act(async()=>{
        if(files.length&&!window.confirm("Закрыть письмо? Файлы придётся выбрать заново."))return;
        if(d!==initial){
          if(c.autosave)await session.saveDraft(d);
          else if(!window.confirm("Закрыть без сохранения изменений?"))return;
        }
        close();
      })}><X/></button></div>
    <fieldset disabled={busy}>
      {c.boxes.length>0&&<label>От кого<select value={d.from??""} onChange={e=>change({from:e.target.value})}>
        <option value="">Основной ящик</option>{c.boxes.map(box=><option key={box}>{box}</option>)}</select></label>}
      {d.from&&!c.boxes.includes(d.from)&&<button type="button" onClick={()=>change({from:""})}>Ящик удалён. Выбрать основной</button>}
      <label>Контакт и устройство<select value={peer?peer.id+"|"+peer.device:""} onChange={e=>{
        const [id,device]=e.target.value.split("|");
        const keep=!!id&&choices.some(p=>p.id===id);
        change({address:id?(keep?d.address:address(profile,id)):"",device:device??"",reply:undefined,boundId:keep?d.boundId:undefined});
      }}>
        <option value="">Выберите получателя</option>
        {peers.map(p=><option key={p.id+p.device} value={p.id+"|"+p.device}>{p.label}{alias(p.id)?" · "+alias(p.id)+"@mail.alt":""} · {short(p.id)}</option>)}
      </select></label>
      <label>Кому<input value={d.address} placeholder="Адрес @mail.alt" spellCheck={false} maxLength={120} onChange={e=>{
        const email=e.target.value.replace(/[A-Z]/g,x=>x.toLowerCase()),{list,target}=resolve(email);
        change({address:email,device:list.length===1?list[0].device:"",reply:undefined,boundId:target?.alias?target.id:undefined});
      }}/></label>
      {d.address&&!peer&&!search&&<small>{choices.length?"Выберите устройство контакта выше.":reason??"Нужен проверенный контакт этого профиля."}</small>}
      {registry&&aliasQuery&&!registeredOwner(registry,aliasQuery)&&<div className="im-bar">
        <button type="button" disabled={!live||busy} onClick={()=>void act(async()=>{
          if(session.snapshot().network){
            await session.names.request(aliasQuery,false);
            say("Имя подтверждено. Сверьте ключ в карточке получателя.");
          }else{
            await session.registry.request(aliasQuery,false);
            say("Проверяем имя через участников реестра. Ответ поступит при проверке почты.");
          }
        })}>Проверить имя в реестре</button><small>Проверяющие увидят запрос имени.</small>
      </div>}
      {search&&<SearchAddress key={d.address} profile={profile} session={session} address={d.address}
        done={peer=>set(prev=>({...prev,boundId:peer.id,device:peer.device,updated:Date.now()}))}/>}
      {target?.alias&&<div className="im-setting im-claim" role="status">
        <b>{target.alias}@mail.alt · <bdi>{target.display}</bdi></b>
        <code dir="ltr">{target.id}</code>
        {changed?<small>Получатель в черновике изменился. Проверьте владельца и введите адрес заново.</small>:
          target.pinned&&d.boundId===target.id?<small>Ключ совпадает с закреплённым на этом устройстве.</small>:<>
            <small>Перед первой отправкой сверьте отпечаток с получателем. Привязка действует для всех его ящиков в этом профиле.</small>
            <button type="button" onClick={()=>void act(async()=>{
              await session.pinAddress(d.address,target.id);change({boundId:target.id});
            })}>Закрепить ключ</button>
          </>}
      </div>}
      <input aria-label="Тема" placeholder="Тема" maxLength={160} value={d.subject} onChange={e=>change({subject:e.target.value})}/>
      <div className="im-bar im-tools">
        {c.markup&&<>
          <button type="button" aria-label="Полужирный" disabled={preview} onClick={()=>insert("**","**")}><Bold/></button>
          <button type="button" aria-label="Курсив" disabled={preview} onClick={()=>insert("_","_")}><Italic/></button>
          <button type="button" aria-label="Цитата" disabled={preview} onClick={()=>insert("> ")}><Quote/></button>
          <button type="button" aria-label="Предпросмотр" aria-pressed={preview} onClick={()=>show(!preview)}><Eye/></button>
        </>}
        {(["signatures","templates"] as const).map(key=>c[key].length>0&&<select key={key} aria-label={key==="signatures"?"Подпись":"Шаблон"} disabled={preview} value="" onChange={e=>{
          const s=c[key].find(s=>s.key===e.target.value);
          if(s)insert((key==="signatures"?"\n\n—\n":"")+s.text);
        }}><option value="">{key==="signatures"?"Подпись":"Шаблон"}</option>
          {c[key].map(s=><option key={s.key} value={s.key}>{s.name}</option>)}</select>)}
      </div>
      {preview?<MailText text={d.text} c={c}/>:<textarea ref={editor} data-font={c.font} style={{fontSize:c.size}} spellCheck={false}
        aria-label="Текст письма" placeholder="Напишите письмо…" maxLength={24000} value={d.text} onChange={e=>change({text:e.target.value})}/>}
      {files.map((f,i)=><button type="button" key={i} onClick={()=>attach(files.filter((_,j)=>i!==j))}><X/>{f.name} · {size(f.size)}</button>)}
      <input type="file" ref={picker} multiple hidden accept={attachmentAccept()} onChange={e=>{
        const next=[...files,...Array.from(e.target.files??[])];e.target.value="";
        if(next.length>MAIL_FILES||next.reduce((n,f)=>n+f.size,0)>MAIL_BYTES)say("До четырёх вложений общим размером до 10 МиБ.");
        else{attach(next);say("");}
      }}/>
      <details><summary>До 4 файлов · 10 МиБ · Условия проверки</summary>{attachmentHint()} Вложения не сохраняются в черновике.</details>
      {later&&<label>Отправить при открытом AltNet<input type="datetime-local" value={later} onChange={e=>plan(e.target.value)}/></label>}
      <div className="pm-line im-bar">
        <button type="button" disabled={!live||!!later} onClick={()=>picker.current?.click()}><Paperclip/>Прикрепить</button>
        <button type="button" onClick={()=>void act(async()=>{await session.saveDraft(d);say("Черновик зашифрован и сохранён.");})}><Save/>Сохранить</button>
        <button type="button" aria-label="Запланировать отправку" title="Запланировать текстовое письмо" disabled={!!files.length}
          aria-pressed={!!later} onClick={()=>plan(later?"":localDate(Date.now()+3600000))}><CalendarClock/></button>
        <button type="button" aria-label="Удалить черновик" onClick={()=>void act(async()=>{
          if(window.confirm("Удалить черновик безвозвратно?")){await session.discard(d.key);close();}
        })}><Trash2/></button>
        {c.sendArchive&&d.reply&&<button type="button" disabled={!valid} onClick={()=>send(true)}>Отправить и архивировать</button>}
        <button className="pm-primary" type="submit" disabled={!valid}><Send/>{later?"Запланировать":"Отправить"}</button>
      </div>
    </fieldset>
    {undo?<div className="im-bar im-undo" role="status">Отправка через {undo.seconds} с <button type="button" onClick={()=>setUndo(undefined)}>Отменить отправку</button></div>:
      <small role="status">{pending?"Обрабатываем письмо…":status}</small>}
  </form>;
}
