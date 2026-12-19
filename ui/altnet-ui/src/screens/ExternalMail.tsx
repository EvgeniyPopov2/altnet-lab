import {useEffect,useRef,useState} from "react";
import {ArrowLeft,Download,Inbox,Mail,PenLine,Plus,Power,RefreshCw,Reply,Send,ShieldAlert,Trash2,X} from "lucide-react";
import {accountService,type ProfileView} from "../core/identity/accountService";
import {workspaceRecords} from "../core/nativeWorkspaceRecords";
import "./externalMail.css";

type Box={email:string;imap:string;smtp:string;gateway:string};
type Header={uid:number;subject:string;sender:string;date:string};
type Letter=Header&{text:string;truncated:boolean;files:{kind:string;size:number}[]};
type Page={items:Header[];count:number;offset:number;validity:number};
type Session={session:string;expires:number;box:Box};
type Draft={to:string;subject:string;text:string;file?:{kind:string;bytes:ArrayBuffer}};
type Vault=Awaited<ReturnType<typeof accountService.mailArchive>>;
const empty:Box={email:"",imap:"",smtp:"",gateway:""};
const labels={email:"Адрес почты",imap:"IMAP · TLS 993",smtp:"SMTP · TLS 465",gateway:"Адрес доверенного шлюза Yggdrasil"};
const examples={email:"name@example.org",imap:"imap.example.org",smtp:"smtp.example.org",gateway:"IPv6 · 2…"};
const errors:Record<string,string>={
  auth:"Сервер отклонил вход. Проверьте адрес и пароль приложения.",
  tls:"Не удалось проверить сертификат сервера. Подключение прервано.",
  route:"Шлюз или почтовый сервер недоступен. Проверьте Yggdrasil и список разрешённых серверов.",
  invalid:"Проверьте адреса и формат данных. Для входящих лимит письма 8 МиБ. Если список изменился, обновите его.",
  expired:"Время сеанса истекло. Откройте ящик снова.",
  closed:"Подключение закрыто. Войдите в ящик заново.",
  blocked:"Вложение заблокировано или антивирус недоступен.",
  refused:"Почтовый сервер отклонил отправку.",
  uncertain:"Сервер не подтвердил отправку. Перед повтором уточните у получателя, пришло ли письмо.",
  cancelled:"Действие отменено.",
};
function boxOf(input:Box){
  const box:Box={email:input.email.trim(),imap:input.imap.trim().toLowerCase(),
    smtp:input.smtp.trim().toLowerCase(),gateway:input.gateway.trim().toLowerCase()};
  if(!/^[a-zA-Z0-9_+.%=-]{1,64}@[a-zA-Z0-9.-]{3,189}$/.test(box.email) ||
     ![box.imap,box.smtp,box.email.split("@")[1].toLowerCase()].every(s=>
       s.length<=253&&/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/.test(s)&&
       !/\.(alt|onion|internal|local|localhost|invalid)$/.test(s)) ||
     !/^0?2[0-9a-f]{2}:[0-9a-f:]{2,35}$/.test(box.gateway))throw Error();
  return box;
}
async function request<T>(key:string,value:unknown){
  const [result]=await workspaceRecords()!.batch("external-mail",[{op:"external",key,value}]);
  return result as T&{error?:string};
}
const close=()=>void request("close",{}).catch(()=>{});
export default function ExternalMail({me,back}:{me:ProfileView;back:()=>void}){
  const [boxes,setBoxes]=useState<Box[]>([]),[edit,setEdit]=useState<Box>(),[index,select]=useState(-1);
  const [vault,ready]=useState<Vault>(),[message,say]=useState(""),[busy,setBusy]=useState("");
  const [session,login]=useState<Session>(),[page,list]=useState<Page>(),[letter,read]=useState<Letter>();
  const [draft,compose]=useState<Draft>(),[download,save]=useState<{url:string;name:string}>();
  const live=useRef(false);
  useEffect(()=>{
    const controller=new AbortController();
    live.current=true;
    void accountService.mailArchive("fast",me.id,me.deviceId,controller.signal,"external-mail").then(store=>{
      store.check();
      const raw=JSON.parse(store.data??"[]");
      if(!Array.isArray(raw)||raw.length>8)throw Error();
      const entries=raw.map(boxOf);
      setBoxes(entries);
      if(!entries.length)setEdit(empty);
      ready(store);
    }).catch(()=>{if(!controller.signal.aborted)say("Не удалось открыть зашифрованные настройки ящиков.");});
    return ()=>{live.current=false;controller.abort();close();};
  },[me.id,me.deviceId]);
  useEffect(()=>()=>{if(download)URL.revokeObjectURL(download.url);},[download]);
  function reset(){
    close();login(undefined);list(undefined);read(undefined);compose(undefined);save(undefined);
  }
  useEffect(()=>{
    if(!session)return;
    const timer=setTimeout(()=>{reset();say(errors.expired);},Math.max(0,session.expires-Date.now()));
    return ()=>clearTimeout(timer);
  },[session]);
  async function persist(remove=false){
    if(!vault||busy||!edit)return;
    setBusy("Сохранение…");say("");
    try{
      const next=[...boxes];
      if(remove)next.splice(index,1);
      else{
        const entry=boxOf(edit);
        if(next.some((b,i)=>i!==index&&b.email.toLowerCase()===entry.email.toLowerCase())){
          say("Этот адрес уже добавлен.");return;
        }
        next[index<0?next.length:index]=entry;
      }
      if(next.length>8)throw Error();
      await vault.save(JSON.stringify(next));vault.check();
      setBoxes(next);setEdit(next.length?undefined:empty);select(-1);
      say(remove?"Настройки удалены с этого устройства. Письма на сервере сохранены.":"Ящик сохранён. Для подключения нажмите на адрес.");
    }catch{if(live.current)say("Проверьте поля и доступ к хранилищу. Разрешены только обычные почтовые адреса и шлюз Yggdrasil.");}
    finally{if(live.current)setBusy("");}
  }
  async function act<T>(op:string,args:object,done:(value:T)=>void){
    if(!vault||busy)return;
    setBusy(op==="part"?"Проверка вложения…":op==="send"?"Проверка и отправка…":"Подключение…");say("");
    try{
      vault.check();
      const result=await request<T>(op,{...args,session:session?.session});
      vault.check();
      if(result.error){
        if(["auth","expired","closed","tls"].includes(result.error))reset();
        say(errors[result.error]??errors.closed);return;
      }
      if(session&&session.expires<=Date.now()){reset();say(op==="send"?errors.uncertain:errors.expired);return;}
      done(result);
    }catch{if(live.current){reset();say(op==="send"?errors.uncertain:errors.closed);}}
    finally{if(live.current)setBusy("");}
  }
  function changePage(offset:number){
    void act<Page>("list",{offset},p=>{list(p);read(undefined);save(undefined);});
  }
  function write(reply?:Letter){
    compose({to:reply?.sender??"",subject:reply?("Re: "+reply.subject).trim().slice(0,160):"",text:""});
    read(undefined);save(undefined);say("");
  }
  async function attach(file?:File){
    if(!draft||!file||busy)return;
    const kind=file.name.split(".").pop()?.toLowerCase()??"";
    compose({...draft,file:undefined});
    if(!["png","txt","pdf","zip","docx","xlsx","pptx","odt","ods","odp"].includes(kind)||!file.size||file.size>5242880){
      say("Выберите поддерживаемый непустой файл до 5 МиБ.");return;
    }
    setBusy("Чтение файла…");say("");
    try{
      const bytes=await file.arrayBuffer();
      vault!.check();
      if(session&&session.expires>Date.now())compose({...draft,file:{kind,bytes}});
    }catch{if(live.current)say("Не удалось прочитать файл.");}
    finally{if(live.current)setBusy("");}
  }
  const composing=!!draft,detail=!!(edit||letter||draft);
  return <section className="pm-mail em-mail" aria-label="Внешняя почта" data-detail={detail}>
    <header>
      <button aria-label="К почте AltNet" disabled={composing} onClick={back}><ArrowLeft size={17}/>AltNet</button>
      <div><h2>Внешняя почта</h2><small>Быстрый профиль · Yggdrasil · TLS</small></div>
      {session&&<>
        <button data-mail-logout disabled={composing} onClick={()=>{reset();say("Ящик закрыт.");}}><Power size={16}/>Выйти</button>
        <button data-mail-new className="pm-primary" disabled={!!busy||composing} onClick={()=>write()}><PenLine size={16}/>Написать</button>
      </>}
    </header>
    <div className="em-alert"><ShieldAlert size={18}/><span>Без сквозного шифрования AltNet. Провайдер видит письма, шлюз видит адреса серверов.
      {session?" Сеанс до "+new Date(session.expires).toLocaleTimeString("ru-RU")+". Черновик исчезнет при выходе.":""}</span></div>
    {(busy||message)&&<p role="status">{busy||message}</p>}
    <div className="pm-split">
      <aside>
        {session&&page?<><div className="pm-line"><b><Inbox size={16}/> Входящие · {page.count}</b>
          <button data-mail-refresh aria-label="Обновить" disabled={!!busy||composing} onClick={()=>changePage(0)}><RefreshCw size={16}/></button></div>
          <small>{session.box.email}</small>
          {!page.items.length&&<p>Здесь пока нет писем.</p>}
          <div className="pm-list">{page.items.map(row=><button key={row.uid} className="pm-item" disabled={!!busy||composing}
            aria-current={letter?.uid===row.uid} onClick={()=>void act<Letter>("read",{uid:row.uid,validity:page.validity},v=>{save(undefined);read(v);})}>
            <span>{row.sender||"Отправитель не определён"}</span><b>{row.subject||"Без темы"}</b><span>{row.date}</span></button>)}</div>
          <nav><button disabled={!!busy||composing||!page.offset} onClick={()=>changePage(Math.max(0,page.offset-20))}>Новее</button>
            <button disabled={!!busy||composing||page.offset+20>=page.count} onClick={()=>changePage(page.offset+20)}>Старше</button></nav>
        </>:<>
          <div className="pm-line"><b>Мои ящики · {boxes.length}/8</b><button data-mail-add disabled={!vault||!!busy||!!edit||boxes.length>=8}
            onClick={()=>{select(-1);setEdit(empty);say("");}}><Plus size={16}/>Добавить</button></div>
          {boxes.map((b,i)=><div className="em-entry" key={b.email}>
            <button data-mail-connect={i} className="pm-item" disabled={!!busy||!!edit} onClick={()=>void act<Session&Page>("open",{box:b},v=>{
              login({session:v.session,expires:v.expires,box:b});list(v);
            })}><span><Mail size={14}/> {b.imap}</span><b>{b.email}</b></button>
            <button data-mail-edit={i} disabled={!!busy||!!edit} aria-label={"Настроить "+b.email} onClick={()=>{select(i);setEdit(b);say("");}}><PenLine size={16}/></button>
          </div>)}
          <small>Нажмите на адрес, чтобы войти на 10 минут. Пароль приложения вводится в отдельном окне и не сохраняется.</small>
        </>}
      </aside>
      <article key={letter?.uid??(draft?"new":"start")}>
        {edit?<form autoComplete="off" onSubmit={e=>{e.preventDefault();void persist();}}>
          <div className="pm-line"><h2>{index<0?"Добавить ящик":"Настройки ящика"}</h2>
            {!!boxes.length&&<button type="button" disabled={!!busy} onClick={()=>{setEdit(undefined);select(-1);}} aria-label="Отменить"><X size={16}/></button>}</div>
          <fieldset disabled={!!busy}>{(Object.keys(labels) as (keyof Box)[]).map(k=><label key={k}>{labels[k]}
            <input data-mail-field={k} required spellCheck={false} autoCapitalize="none" maxLength={k==="gateway"?39:254} placeholder={examples[k]}
              value={edit[k]} onChange={e=>setEdit({...edit,[k]:e.target.value})}/></label>)}
            <small>Укажите имена серверов из настроек провайдера и IPv6 вашего почтового шлюза. Для обоих серверов используется один пароль приложения. Прямого подключения нет.</small>
            <div className="pm-line"><button data-mail-save className="pm-primary" type="submit">Сохранить</button>
              {index>=0&&<button type="button" onClick={()=>{if(window.confirm("Удалить настройки этого ящика с устройства?"))void persist(true);}}><Trash2 size={16}/>Удалить</button>}</div>
          </fieldset>
        </form>:session&&draft?<div className="pm-body">
          <div className="pm-line"><h2>Новое письмо</h2><button disabled={!!busy} onClick={()=>{compose(undefined);say("");}}><X size={16}/>Отменить</button></div>
          <small>От · {session.box.email}</small>
          <fieldset disabled={!!busy}>
            <label>Кому<input data-mail-to autoComplete="off" autoCapitalize="none" spellCheck={false} maxLength={254} value={draft.to} onChange={e=>compose({...draft,to:e.target.value})}/></label>
            <label>Тема<input data-mail-subject autoComplete="off" maxLength={160} value={draft.subject} onChange={e=>compose({...draft,subject:e.target.value})}/></label>
            <label>Письмо<textarea data-mail-text spellCheck={false} maxLength={50000} value={draft.text} onChange={e=>compose({...draft,text:e.target.value})}/></label>
            {draft.file?<button onClick={()=>compose({...draft,file:undefined})}><X size={15}/>Убрать вложение · {draft.file.kind}</button>:
              <label>Вложение до 5 МиБ · PNG, TXT, PDF, ZIP или офисный документ с преобразованием в PDF
                <input type="file" accept=".png,.txt,.pdf,.zip,.docx,.xlsx,.pptx,.odt,.ods,.odp" onChange={e=>{void attach(e.target.files?.[0]);e.target.value="";}}/></label>}
            <button className="pm-primary" data-mail-send disabled={!draft.to.trim()||!draft.subject.trim()||(!draft.text.trim()&&!draft.file)}
              onClick={()=>void act<{accepted:true}>("send",{...draft,to:draft.to.trim(),subject:draft.subject.trim().replace(/\s+/g," ")},v=>{
                if(!v.accepted)throw Error();
                compose(undefined);say("SMTP-сервер принял письмо. Доставка получателю ещё не подтверждена.");
              })}><Send size={16}/>Отправить</button>
          </fieldset>
        </div>:letter&&page?<div className="pm-body">
          <div className="pm-line"><button disabled={!!busy} onClick={()=>{read(undefined);save(undefined);}}><ArrowLeft size={16}/>К списку</button>
            {letter.sender&&<button disabled={!!busy} onClick={()=>write(letter)}><Reply size={16}/>Ответить</button>}</div>
          <h2>{letter.subject||"Без темы"}</h2><small>{letter.sender||"Отправитель не определён"} · {letter.date}</small>
          <p data-mail-body dir="auto">{letter.text||"Без текста"}</p>{letter.truncated&&<small>Текст показан частично.</small>}
          {letter.files.map((file,i)=><button disabled={!!busy||file.kind==="blocked"} key={i} onClick={()=>{
            save(undefined);
            void act<{kind:string;bytes:ArrayBuffer}>("part",{uid:letter.uid,validity:page.validity,part:i},v=>
              save({url:URL.createObjectURL(new Blob([v.bytes],{type:"application/octet-stream"})),name:"attachment-"+(i+1)+"."+v.kind}));
          }}><Download size={15}/>{file.kind==="blocked"?"Тип или размер запрещён":"Проверить · "+file.kind} · {Math.ceil(file.size/1024)} КиБ</button>)}
          {download&&<a className="pm-save" download={download.name} href={download.url}>Сохранить {download.name}</a>}
        </div>:<div className="pm-welcome"><Mail size={38}/><h2>{session?"Выберите письмо":"Открывайте нужный ящик"}</h2>
          <p>{session?"Письма открываются только для чтения. Картинки и ссылки не загружаются.":"Настройки зашифрованы на этом устройстве. В анонимном профиле внешняя почта отключена."}</p></div>}
      </article>
    </div>
  </section>;
}
