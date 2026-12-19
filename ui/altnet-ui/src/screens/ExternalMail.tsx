import {useCallback,useEffect,useRef,useState} from "react";
import {ArrowLeft,Download,Inbox,Mail,PenLine,Plus,Power,RefreshCw,Reply,Send,ShieldAlert,Trash2,X} from "lucide-react";
import {accountService,type ProfileView} from "../core/identity/accountService";
import {workspaceRecords} from "../core/nativeWorkspaceRecords";
import "./externalMail.css";

import {findLocal,freshBook,networkBox,record,rule,settings,spamReason,type Folder,type LetterInput as Draft,type LocalLetter,type Login,type MailBook,type MailBox as Box} from "../core/mail/external";

type Header={uid:number;hints?:string[];subject:string;sender:string;date:string};
type Letter=Header&{text:string;truncated:boolean;files:{kind:string;size:number}[]};
type Page={folder:string;query:string;move:boolean;folders?:Folder[];items:Header[];count:number;offset:number;validity:number};
type Session={session:string;expires:number;box:Box};
type Vault=Awaited<ReturnType<typeof accountService.mailArchive>>;
const empty:Box={email:"",imap:"",smtp:"",gateway:""};
const labels={email:"Адрес почты",imap:"IMAP · TLS 993",smtp:"SMTP · TLS 465",gateway:"Адрес доверенного шлюза Yggdrasil"};
const examples={email:"name@example.org",imap:"imap.example.org",smtp:"smtp.example.org",gateway:"IPv6 · 2…"};
const errors:Record<string,string>={
  denied:"Провайдер отклонил запрос OAuth. Проверьте регистрацию приложения и разрешения.",
  search:"Сервер не поддержал поиск по тексту UTF-8. Уточните запрос или очистите поиск.",
  auth:"Сервер отклонил вход. Проверьте адрес, способ входа и разрешения IMAP и SMTP.",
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
  const [folders,foldersOf]=useState<Folder[]>([]);
  const [view,viewAs]=useState<"server"|"drafts"|"sent">("server");
  const [offline,localOnly]=useState(""),[query,search]=useState(""),[current,showSent]=useState<LocalLetter>();
  const [spam,quarantine]=useState(false),[copy,copyTo]=useState("");
  const [name,folderName]=useState(""),[dest,moveTo]=useState("");
  const [saved,note]=useState("");
  const email=session?.box.email??offline;
  const book=boxes.find(b=>b.email===email)?.local??freshBook();
  const values=useRef<Box[]>([]),writes=useRef(Promise.resolve());
  const localRows=view==="server"?[]:findLocal(book[view],query);
  const localError="Не удалось сохранить изменения. Проверьте свободное место и откройте почту заново.";
  const storeBook=useCallback((change:(book:MailBook)=>MailBook)=>{
    if(!vault||!email)return Promise.reject(Error());
    const job=writes.current.then(async()=>{
      vault.check();
      if(!values.current.some(b=>b.email===email))throw Error();
      const next=values.current.map(b=>b.email===email?{...b,local:change(b.local??freshBook())}:b);
      const raw=JSON.stringify(next);
      if(new TextEncoder().encode(raw).length>3000000)throw Error();
      await vault.save(raw);
      vault.check();
      values.current=next;
      setBoxes(next);
    });
    writes.current=job.catch(()=>{});
    return job;
  },[vault,email]);
  function addressRule(sender:string,action:"allow"|"block"|"forget"){
    void storeBook(b=>({...b,rules:rule(b.rules,sender,action)})).then(()=>{
      read(undefined);save(undefined);
      say(action==="forget"?"Правило снято.":"Правило применено только к этому ящику на устройстве.");
    }).catch(()=>say(localError));
  }
  function viewFolder(next:typeof view){
    viewAs(next);showSent(undefined);read(undefined);save(undefined);quarantine(false);search(next==="server"?page?.query??"":"");
    moveTo("");say("");
  }
  function dropLocal(id:string){
    if(view==="server"||!window.confirm("Удалить эту локальную запись? Письма на сервере останутся."))return;
    void storeBook(b=>({...b,[view]:b[view].filter(x=>x.id!==id)})).then(()=>showSent(undefined)).catch(()=>say(localError));
  }
  function keep(d:Draft){
    setBusy("Сохранение…");
    void storeBook(b=>record(b,d,false)).then(()=>{
      compose(undefined);viewFolder("drafts");say("Черновик зашифрован и сохранён.");
    }).catch(()=>say(localError)).finally(()=>setBusy(""));
  }
  useEffect(()=>{
    if(!draft||busy||!(draft.subject||draft.text||draft.to||draft.file))return;
    let active=true;
    const timer=setTimeout(()=>{
      void storeBook(b=>record(b,draft,false)).then(()=>{if(active)note("Текст сохранён на устройстве");})
        .catch(()=>{if(active)note(localError);});
    },900);
    return ()=>{active=false;clearTimeout(timer);};
  },[draft,busy,storeBook]);
  function send(d:Draft){
    const {to,subject,text,file}=d;
    void act<{accepted:true;copied:boolean}>("send",{to:to.trim(),subject:subject.trim().replace(/\s+/g," "),text,file,sentFolder:copy||undefined},async v=>{
      if(!v.accepted)throw Error();
      let result="SMTP-сервер принял письмо.";
      if(copy&&!v.copied)result+=" Копия на IMAP-сервере не подтверждена. Не отправляйте письмо повторно.";
      try{await storeBook(b=>record(b,d,true));}
      catch{result+=" Локальная копия не сохранена. Проверьте черновики перед повтором.";}
      compose(undefined);viewFolder("sent");say(result);
    });
  }

  useEffect(()=>{
    const controller=new AbortController();
    live.current=true;
    void accountService.mailArchive("fast",me.id,me.deviceId,controller.signal,"external-mail").then(store=>{
      store.check();
      const raw=JSON.parse(store.data??"[]");
      if(!Array.isArray(raw)||raw.length>8)throw Error();
      const entries=raw.map(settings);
      values.current=entries;
      setBoxes(entries);
      if(!entries.length)setEdit(empty);
      ready(store);
    }).catch(()=>{if(!controller.signal.aborted)say("Не удалось открыть зашифрованные настройки ящиков.");});
    return ()=>{live.current=false;controller.abort();close();};
  },[me.id,me.deviceId]);
  useEffect(()=>()=>{if(download)URL.revokeObjectURL(download.url);},[download]);
  function reset(){
    foldersOf([]);viewAs("server");search("");showSent(undefined);quarantine(false);localOnly("");copyTo("");moveTo("");folderName("");note("");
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
      await writes.current;vault.check();
      const next=[...values.current];
      if(remove)next.splice(index,1);
      else{
        const entry=settings({...edit,local:next[index]?.local});
        if(next.some((b,i)=>i!==index&&b.email.toLowerCase()===entry.email.toLowerCase())){
          say("Этот адрес уже добавлен.");return;
        }
        next[index<0?next.length:index]=entry;
      }
      if(next.length>8)throw Error();
      await vault.save(JSON.stringify(next));vault.check();
      values.current=next;
      setBoxes(next);setEdit(next.length?undefined:empty);select(-1);
      say(remove?"Настройки и локальные письма удалены с устройства. Письма на сервере сохранены.":"Ящик сохранён. Для подключения нажмите на адрес.");
    }catch{if(live.current)say("Проверьте адреса, шлюз Yggdrasil и формат идентификатора приложения OAuth.");}
    finally{if(live.current)setBusy("");}
  }
  async function act<T>(op:string,args:object,done:(value:T)=>void|Promise<void>){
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
      await done(result);
    }catch{if(live.current){reset();say(op==="send"?errors.uncertain:errors.closed);}}
    finally{if(live.current)setBusy("");}
  }
  function changePage(offset:number,folder=page?.folder??"INBOX",q=query,refresh=false){
    const term=q.trim().replace(/\s+/g," ");
    void act<Page>("list",{offset,folder,query:term,refresh},p=>{
      if(p.folders)foldersOf(p.folders);list(p);viewFolder("server");search(term);if(folder===page?.folder)quarantine(spam);
    });
  }
  function write(reply?:Letter){
    showSent(undefined);note("");copyTo("");
    compose({id:crypto.randomUUID(),to:reply?.sender??"",subject:reply?("Re: "+reply.subject).trim().slice(0,160):"",text:""});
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
      if(!session||session.expires>Date.now())compose({...draft,fileKind:undefined,file:{kind,bytes}});
    }catch{if(live.current)say("Не удалось прочитать файл.");}
    finally{if(live.current)setBusy("");}
  }
  const composing=!!draft,detail=!!(edit||letter||draft||current);
  const items=page?.items??[],folder=folders.find(f=>f.key===page?.folder);
  const filtered=folder?.kind==="inbox"||page?.folder==="INBOX";
  const suspects=items.filter(x=>spamReason(x,book.rules));
  const rows=filtered?(spam?suspects:items.filter(x=>!spamReason(x,book.rules))):items;
  const methods=(auth:Login,email:string)=>{
    const domain=email.split("@")[1]?.trim().toLowerCase();
    if(auth==="gmail")return {imap:"imap.gmail.com",smtp:"smtp.gmail.com"};
    if(auth==="yandex")return {imap:"imap.yandex.com",smtp:"smtp.yandex.com"};
    if(auth==="microsoft")return {imap:"outlook.office365.com",smtp:!email||/@(outlook|hotmail|live|msn)\./i.test(email)?"smtp-mail.outlook.com":"smtp.office365.com"};
    if(auth==="domain")return {imap:domain?"imap."+domain:"",smtp:domain?"smtp."+domain:""};
    return {imap:"",smtp:""};
  };
  const oauth=!!edit?.auth&&edit.auth!=="password";
  return <section className="pm-mail em-mail" aria-label="Внешняя почта" data-detail={detail}>
    <header>
      <button aria-label="К почте AltNet" disabled={composing||busy==="Проверка и отправка…"} onClick={back}><ArrowLeft size={17}/>AltNet</button>
      <div><h2>Внешняя почта</h2><small>Быстрый профиль · Yggdrasil · TLS</small></div>
      {email&&<>
        <button data-mail-logout disabled={composing} onClick={()=>{reset();say("Ящик закрыт.");}}><Power size={16}/>Выйти</button>
        <button data-mail-new className="pm-primary" disabled={!!busy||composing} onClick={()=>write()}><PenLine size={16}/>Написать</button>
      </>}
    </header>
    <div className="em-alert"><ShieldAlert size={18}/><span>Без сквозного шифрования AltNet. Провайдер видит письма, шлюз видит адреса серверов.
      {session?" Сеанс до "+new Date(session.expires).toLocaleTimeString("ru-RU")+". Текст черновиков хранится на этом устройстве.":""}</span></div>
    {(busy||message)&&<p role="status">{busy||message}</p>}
    <div className="pm-split">
      <aside>
        {email?<><div className="pm-line"><small>{email}</small>
          {session&&<button data-mail-refresh aria-label="Обновить папки и письма" disabled={!!busy||composing} onClick={()=>changePage(0,page?.folder,page?.query??"",true)}><RefreshCw size={16}/></button>}</div>
          <div className="em-views">
            {session&&<button data-mail-server disabled={!!busy||composing} aria-pressed={view==="server"} onClick={()=>viewFolder("server")}><Inbox size={15}/>IMAP</button>}
            <button data-mail-drafts disabled={!!busy||composing} aria-pressed={view==="drafts"} onClick={()=>viewFolder("drafts")}>Черновики · {book.drafts.length}</button>
            <button data-mail-sent disabled={!!busy||composing} aria-pressed={view==="sent"} onClick={()=>viewFolder("sent")}>Отправленные · {book.sent.length}</button>
          </div>
          {view==="server"&&page?<select aria-label="Папка на сервере" data-mail-folders disabled={!!busy||composing} value={page.folder}
            onChange={e=>changePage(0,e.target.value,"")}>
            {folders.map(f=><option key={f.key} value={f.key}>{f.label}</option>)}
          </select>:<small>Только на этом устройстве · зашифровано</small>}
          <div className="em-search">
            <input data-mail-search type="search" autoComplete="off" disabled={!!busy||composing} maxLength={150} value={query} aria-label="Поиск писем"
              placeholder={view==="server"?"Искать в папке на сервере":"Поиск на устройстве"} onChange={e=>search(e.target.value)}
              onKeyDown={e=>{if(e.key==="Enter"&&view==="server"){e.preventDefault();changePage(0);}}}/>
            {view==="server"&&<button data-mail-find disabled={!!busy||composing} onClick={()=>changePage(0)}>Найти</button>}
          </div>
          {view==="server"&&page?<>{page.query&&<button disabled={!!busy||composing} onClick={()=>changePage(0,page.folder,"")}>Сбросить поиск «{page.query}»</button>}
            {filtered&&<div className="em-views">
              <button disabled={!!busy||composing} aria-pressed={!spam} onClick={()=>{quarantine(false);read(undefined);save(undefined);}}>Почта · {items.length-suspects.length}</button>
              <button data-mail-spam disabled={!!busy||composing} aria-pressed={spam} onClick={()=>{quarantine(true);read(undefined);save(undefined);}}>Спам на странице · {suspects.length}</button>
            </div>}
            <details className="em-controls"><summary>Папки и антиспам</summary>
              <fieldset disabled={!!busy||composing}>
                <label>Новая папка на сервере<input maxLength={100} data-folder-name value={name} onChange={e=>folderName(e.target.value)}/></label>
                <button data-folder-create disabled={!name.trim()} onClick={()=>void act<{folders:Folder[]}>("create",{label:name.trim()},v=>{
                  folderName("");if(v.folders)foldersOf(v.folders);say("Папка создана.");
                })}>Создать папку</button>
                <label className="em-check"><input type="checkbox" checked={book.rules.enabled} onChange={e=>{
                  const enabled=e.target.checked;
                  void storeBook(b=>({...b,rules:{...b.rules,enabled}})).catch(()=>say(localError));
                }}/>Проверять заголовки и тему</label>
                <small>Фильтр разделяет входящие на этой странице. Он не удаляет почту и не подтверждает личность отправителя.</small>
                {([...book.rules.blocked,...book.rules.allowed]).map(address=><button key={address} onClick={()=>addressRule(address,"forget")}>
                  <X size={14}/>{book.rules.blocked.includes(address)?"Спам":"Разрешён"} · {address}</button>)}
              </fieldset>
            </details>
            {!rows.length&&<p>{spam?"На этой странице спама нет.":"Здесь нет писем."}</p>}
            <div className="pm-list">{rows.map(row=><button key={row.uid} className="pm-item" disabled={!!busy||composing}
              aria-current={letter?.uid===row.uid} onClick={()=>void act<Letter>("read",{folder:page.folder,uid:row.uid,validity:page.validity},v=>{save(undefined);read(v);moveTo("");})}>
              <span>{row.sender||"Отправитель не определён"}</span><b>{row.subject||"Без темы"}</b><span>{row.date}</span></button>)}</div>
            <nav><button disabled={!!busy||composing||!page.offset} onClick={()=>changePage(Math.max(0,page.offset-20),page.folder,page.query)}>Новее</button>
              <small>{page.count?1+page.offset:0}–{Math.min(page.count,page.offset+20)} из {page.count}</small>
              <button disabled={!!busy||composing||page.offset+20>=page.count} onClick={()=>changePage(page.offset+20,page.folder,page.query)}>Старше</button></nav>
          </>:<>
            {!localRows.length&&<p>Записей нет.</p>}
            <div className="pm-list">{localRows.map(row=><button key={row.id} className="pm-item" disabled={!!busy||composing}
              onClick={()=>{say("");if(view==="drafts"){compose({...row});note("");copyTo("");}else showSent(row);}}>
              <span>{row.to||"Без адресата"}</span><b>{row.subject||"Без темы"}</b><span>{new Date(row.time).toLocaleString("ru-RU")}</span></button>)}</div>
          </>}
        </>:<>
          <div className="pm-line"><b>Мои ящики · {boxes.length}/8</b><button data-mail-add disabled={!vault||!!busy||!!edit||boxes.length>=8}
            onClick={()=>{select(-1);setEdit(empty);say("");}}><Plus size={16}/>Добавить</button></div>
          {boxes.map((b,i)=><div className="em-entry" key={b.email}>
            <button data-mail-connect={i} className="pm-item" disabled={!!busy||!!edit} onClick={()=>void act<Session&Page>("open",{box:networkBox(b)},v=>{
              login({session:v.session,expires:v.expires,box:networkBox(b)});list(v);foldersOf(v.folders??[]);
            })}><span><Mail size={14}/> {b.imap}</span><b>{b.email}</b></button>
            <button data-mail-edit={i} disabled={!!busy||!!edit} aria-label={"Настроить "+b.email} onClick={()=>{select(i);setEdit(b);say("");}}><PenLine size={16}/></button>
            <button className="em-local" data-local-box={i} disabled={!!busy||!!edit} onClick={()=>{localOnly(b.email);viewFolder("drafts");}}>На устройстве · {b.local?.drafts.length} черн. / {b.local?.sent.length} отпр.</button>
          </div>)}
          <small>Нажмите на адрес, чтобы войти на срок до 10 минут. Пароли и токены не сохраняются.</small>
        </>}
      </aside>
      <article key={letter?.uid??(draft?"new":"start")}>
        {edit?<form autoComplete="off" onSubmit={e=>{e.preventDefault();void persist();}}>
          <div className="pm-line"><h2>{index<0?"Добавить ящик":"Настройки ящика"}</h2>
            {!!boxes.length&&<button type="button" disabled={!!busy} onClick={()=>{setEdit(undefined);select(-1);}} aria-label="Отменить"><X size={16}/></button>}</div>
          <fieldset className="em-setup" disabled={!!busy}>
            <label>Способ входа<select data-mail-auth value={edit.auth??"password"} onChange={e=>{
              const auth=e.target.value as Login;
              setEdit({...edit,auth,clientId:"",...methods(auth,edit.email)});
            }}><option value="password">Пароль приложения</option>
              <option value="gmail">Gmail · OAuth 2.0</option>
              <option value="yandex">Яндекс Почта · OAuth 2.0</option>
              <option value="microsoft">Outlook / Microsoft 365 · OAuth 2.0</option>
              <option value="domain">Свой почтовый домен · OAuth 2.0</option></select></label>
            {oauth&&<>
              <label>Публичный Client ID приложения<input data-mail-client required autoComplete="off" spellCheck={false} maxLength={128}
                placeholder={edit.auth==="gmail"?"…apps.googleusercontent.com":edit.auth==="yandex"?"32 символа из Яндекс OAuth":edit.auth==="microsoft"?"UUID из регистрации Microsoft Entra":"Идентификатор приложения"} value={edit.clientId??""}
                onChange={e=>setEdit({...edit,clientId:e.target.value})}/></label>
              <small>{edit.auth==="gmail"?"Нужна регистрация Google для ПК. Ссылку откройте в обычном браузере на этом компьютере.":
                edit.auth==="yandex"?"Нужна регистрация в Яндекс OAuth с правами IMAP и SMTP. Вход по коду устройства.":
                "Вход по коду устройства. Подтвердите доступ к IMAP и SMTP у провайдера."}
                {(edit.auth==="gmail"||edit.auth==="yandex")&&" Client secret вводится отдельно в системном окне."}</small>
              {edit.auth==="microsoft"&&<label className="em-type">Вид ящика<select data-mail-microsoft value={edit.smtp}
                onChange={e=>setEdit({...edit,smtp:e.target.value})}>
                <option value="smtp-mail.outlook.com">Личный Outlook.com</option>
                <option value="smtp.office365.com">Рабочий или учебный Microsoft 365</option>
              </select></label>}
            </>}
            {(Object.keys(labels) as (keyof typeof labels)[]).map(k=><label key={k}>{k==="smtp"&&(edit.auth==="domain"||edit.auth==="microsoft")?"SMTP · STARTTLS 587":labels[k]}
            <input data-mail-field={k} required readOnly={(k==="email"&&index>=0)||(oauth&&(k==="smtp"||k==="imap"))} spellCheck={false} autoCapitalize="none" maxLength={k==="gateway"?39:254} placeholder={examples[k]}
              value={edit[k]} onChange={e=>setEdit({...edit,[k]:e.target.value,...(k==="email"&&edit.auth==="domain"?methods(edit.auth??"password",e.target.value):{})})}/></label>)}
            <small>{oauth?"Для почты и входа OAuth нужен доверенный шлюз Yggdrasil.":"Укажите серверы и IPv6 почтового шлюза. Оба сервера должны использовать один пароль приложения."}</small>
            <div className="pm-line"><button data-mail-save className="pm-primary" type="submit">Сохранить</button>
              {index>=0&&<button type="button" onClick={()=>{if(window.confirm("Удалить настройки, локальные черновики, отправленные и правила этого ящика с устройства?"))void persist(true);}}><Trash2 size={16}/>Удалить</button>}</div>
          </fieldset>
        </form>:current?<div className="pm-body">
          <div className="pm-line"><button onClick={()=>showSent(undefined)}><ArrowLeft size={16}/>К списку</button>
            <button onClick={()=>dropLocal(current.id)}><Trash2 size={15}/>Удалить копию</button></div>
          <h2>{current.subject}</h2><small>Кому · {current.to} · {new Date(current.time).toLocaleString("ru-RU")}</small>
          <p data-local-body>{current.text}</p>
          {current.fileKind&&<small>Вложение · {current.fileKind}. Файл не хранится в локальной копии.</small>}
        </div>:draft?<div className="pm-body">
          <div className="pm-line"><h2>Новое письмо</h2><button disabled={!!busy} onClick={()=>{if(draft.to||draft.text||draft.subject||draft.file)keep(draft);else compose(undefined);}}><X size={16}/>Закрыть</button></div>
          <small>От · {email} · {saved||"Текст сохраняется на устройстве"}</small>
          <fieldset disabled={!!busy}>
            <label>Кому<input data-mail-to autoComplete="off" autoCapitalize="none" spellCheck={false} maxLength={254} value={draft.to} onChange={e=>{note("");compose({...draft,to:e.target.value});}}/></label>
            <label>Тема<input data-mail-subject autoComplete="off" maxLength={160} value={draft.subject} onChange={e=>{note("");compose({...draft,subject:e.target.value});}}/></label>
            <label>Письмо<textarea data-mail-text spellCheck={false} maxLength={50000} value={draft.text} onChange={e=>{note("");compose({...draft,text:e.target.value});}}/></label>
            {draft.file?<button onClick={()=>compose({...draft,file:undefined,fileKind:undefined})}><X size={15}/>Убрать вложение · {draft.file.kind}</button>:
              <label>Вложение до 5 МиБ · PNG, TXT, PDF, ZIP или офисный документ с преобразованием в PDF
                <input type="file" accept=".png,.txt,.pdf,.zip,.docx,.xlsx,.pptx,.odt,.ods,.odp" onChange={e=>{void attach(e.target.files?.[0]);e.target.value="";}}/></label>}
            <small>Вложение хранится только до закрытия письма. При повторном открытии его нужно выбрать заново.</small>
            {draft.fileKind&&!draft.file&&<button onClick={()=>compose({...draft,fileKind:undefined})}>Продолжить без прежнего вложения · {draft.fileKind}</button>}
            {session&&<label>Серверная копия отправленного
              <select data-sent-folder value={copy} onChange={e=>copyTo(e.target.value)}>
                <option value="">Не добавлять копию по IMAP</option>
                {folders.filter(f=>f.key!=="INBOX").map(f=><option key={f.key} value={f.key}>{f.label}</option>)}
              </select>
              {copy&&<small>Если провайдер уже создаёт копию, на сервере появится дубль.</small>}
            </label>}
            <div className="pm-line">
              <button data-mail-save-draft disabled={!draft.to&&!draft.subject&&!draft.text&&!draft.file} onClick={()=>keep(draft)}>В черновики</button>
              <button aria-label="Удалить черновик" onClick={()=>{
                if(window.confirm("Удалить этот черновик?"))void storeBook(b=>({...b,drafts:b.drafts.filter(x=>x.id!==draft.id)}))
                  .then(()=>{compose(undefined);say("");}).catch(()=>say(localError));
              }}><Trash2 size={15}/></button>
              {session?<button className="pm-primary" data-mail-send disabled={!draft.to.trim()||!draft.subject.trim()||(!draft.text.trim()&&!draft.file)||!!draft.fileKind}
                onClick={()=>send(draft)}><Send size={16}/>Отправить</button>:<small>Для отправки войдите в ящик.</small>}
            </div>
          </fieldset>
        </div>:letter&&page?<div className="pm-body">
          <div className="pm-line"><button disabled={!!busy} onClick={()=>{read(undefined);save(undefined);}}><ArrowLeft size={16}/>К списку</button>
            {letter.sender&&<button disabled={!!busy} onClick={()=>write(letter)}><Reply size={16}/>Ответить</button>}</div>
          <h2>{letter.subject||"Без темы"}</h2><small>{letter.sender||"Отправитель не определён"} · {letter.date}</small>
          {spamReason(letter,book.rules)&&<div className="em-alert"><ShieldAlert size={16}/>{spamReason(letter,book.rules)}</div>}
          <div className="em-views">
            {letter.sender&&<button data-mail-classify disabled={!!busy} onClick={()=>addressRule(letter.sender,spamReason(letter,book.rules)?"allow":"block")}>
              {spamReason(letter,book.rules)?"Не спам":"В спам"} · этот отправитель</button>}
            {page.move&&folders.length>1&&<>
              <select aria-label="Куда переместить" data-mail-destination value={dest} disabled={!!busy} onChange={e=>moveTo(e.target.value)}>
                <option value="">Выберите папку</option>
                {folders.filter(f=>f.key!==page.folder).map(f=><option key={f.key} value={f.key}>{f.label}</option>)}
              </select>
              <button data-mail-move disabled={!dest||!!busy} onClick={()=>void act("move",{folder:page.folder,uid:letter.uid,validity:page.validity,dest},()=>{
                list({...page,count:Math.max(0,page.count-1),items:page.items.filter(x=>x.uid!==letter.uid)});
                read(undefined);save(undefined);say("Письмо перемещено на сервере.");
              })}>Переместить</button>
            </>}
          </div>
          <p data-mail-body dir="auto">{letter.text||"Без текста"}</p>{letter.truncated&&<small>Текст показан частично.</small>}
          {letter.files.map((file,i)=><button disabled={!!busy||file.kind==="blocked"} key={i} onClick={()=>{
            save(undefined);
            void act<{kind:string;bytes:ArrayBuffer}>("part",{folder:page.folder,uid:letter.uid,validity:page.validity,part:i},v=>
              save({url:URL.createObjectURL(new Blob([v.bytes],{type:"application/octet-stream"})),name:"attachment-"+(i+1)+"."+v.kind}));
          }}><Download size={15}/>{file.kind==="blocked"?"Тип или размер запрещён":"Проверить · "+file.kind} · {Math.ceil(file.size/1024)} КиБ</button>)}
          {download&&<a className="pm-save" download={download.name} href={download.url}>Сохранить {download.name}</a>}
        </div>:<div className="pm-welcome"><Mail size={38}/><h2>{email?"Выберите письмо":"Открывайте нужный ящик"}</h2>
          <p>{email?"Вложения проверяются перед выдачей. Картинки и ссылки не загружаются.":"Настройки зашифрованы на этом устройстве. В анонимном профиле внешняя почта отключена."}</p></div>}
      </article>
    </div>
  </section>;
}
