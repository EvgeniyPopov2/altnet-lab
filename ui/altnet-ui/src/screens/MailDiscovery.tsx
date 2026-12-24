import {useState} from "react";
import {ArrowLeft,RefreshCw,Search as Find,ShieldCheck} from "lucide-react";
import {helperDevices} from "../core/identity/fileTransfer";
import {trusted} from "../core/identity/custodians";
import {MAX_RELAYS} from "../core/identity/mailChain";
import type {MailPeer} from "../core/identity/mailIntroduction";
import type {Profile} from "../core/identity/accountService";
import type {MailSession} from "../core/mail/mailbox";
import type {Search} from "../core/mail/discovery";
import {messageError,short,stamp} from "../core/mail/presentation";
import {shortDestination} from "../core/mail/letter";

type Props={session:MailSession;profile:Profile};
type Done=(peer:MailPeer,name:string)=>void;
function Entry({session,row,done}:{session:MailSession;row:Search;done?:Done}){
  const [key,setKey]=useState(""),[busy,wait]=useState(false),[error,say]=useState("");
  const q=row.question,incoming=row.state==="incoming";
  const canAccept=!!row.peer&&(incoming||row.state==="found");
  const via=helperDevices(q.profile,[]).find(p=>p.device===q.via.device&&p.id===q.via.id);
  async function act(accept:boolean){
    wait(true);say("");
    try{
      if(!accept)await session.discovery.dismiss(q.nonce);
      else{
        const peer=await session.discovery.approve(q.nonce,key);
        if(!incoming)done?.(peer,q.name);
      }
    }catch(e){say(messageError(e));}
    finally{wait(false);}
  }
  return <div className="im-setting im-claim">
    <b>{incoming?"Вас ищут":row.state==="waiting"?"Ожидаем ответ":row.state==="conflict"?"Совпадение имён":"Найден получатель"} · {q.name}@mail.alt</b>
    <small>Через {via?.label??short(q.via.id)} · до {stamp(q.until)}</small>
    {q.chain&&<small>Цепочка до {q.chain.limit} посредников. Ответ шифруется для отправителя запроса.
      Для доставки по цепочке включите её у обоих участников в настройках ящиков. Посредники должны разрешить пересылку.</small>}
    {row.state==="conflict"&&<p>Ключи различаются. Для отправки используйте проверенный полный адрес.</p>}
    {(canAccept||row.state==="waiting")&&<details>
      <summary>Мой отпечаток для сверки</summary>
      <code dir="ltr">{session.snapshot().owner}</code>
      <small>Передайте собеседнику по независимому каналу. Используйте ключ только этого профиля.</small>
    </details>}
    {canAccept&&<><b>Отпечаток собеседника · <bdi>{row.display}</bdi></b><code dir="ltr">{row.peer!.id}</code>
      <small>Сверьте отпечаток с человеком по независимому каналу. Само имя не доказывает личность.
        {incoming?" При согласии контакт будет добавлен. Ему вернётся полная карточка с витриной, без маршрута звонков.":" При согласии контакт будет добавлен, а ключ закреплён за именем."}</small>
      <label>Отпечаток от собеседника<input aria-label="Отпечаток от собеседника" dir="ltr" spellCheck={false} autoComplete="off"
        value={key} maxLength={160} onChange={e=>setKey(e.target.value)} placeholder="64 знака SHA-256"/></label></>}
    <div className="im-bar">
      {canAccept&&<button type="button" className="pm-primary" disabled={busy||!key.trim()} onClick={()=>void act(true)}>
        <ShieldCheck/>{incoming?"Подтвердить и ответить":"Добавить и закрепить"}</button>}
      <button type="button" disabled={busy} onClick={()=>void act(false)}>{incoming?"Отклонить":"Закрыть запрос"}</button>
    </div>
    {error&&<small role="alert">{error}</small>}
  </div>;
}
export function SearchAddress({profile,session,address,done}:Props&{address:string;done:Done}){
  const [limit,depth]=useState(1);
  const [selected,select]=useState(""),[busy,wait]=useState(false),[msg,say]=useState("");
  let name:string|undefined;
  try{name=shortDestination(address)?.name;}catch{return null;}
  if(!name)return null;
  const book=session.snapshot();
  const result=book.searches.find(r=>["waiting","found","conflict"].includes(r.state)&&
    r.question.name===name&&r.question.until>Date.now());
  const contacts=helperDevices(profile,[]).filter(p=>!book.settings.blocked.includes(p.id)&&trusted(profile,p));
  const contact=contacts.find(p=>p.id+"|"+p.device===selected);
  if(result)return <Entry key={result.question.nonce} {...{session,done}} row={result}/>;
  if(!contacts.length)return <small>Для поиска нужен доверенный контакт с доступным маршрутом в этом профиле.</small>;
  return <div className="im-setting im-claim">
    <b>Поиск по короткому адресу</b>
    <label>Как искать<select aria-label="Как искать" value={limit} onChange={e=>depth(Number(e.target.value))}>
      <option value="1">Через общего знакомого</option>
      {Array.from({length:MAX_RELAYS-1},(_,i)=><option key={i} value={i+2}>По цепочке · до {i+2} посредников</option>)}
    </select></label>
    <small>{limit===1?"Только выбранный посредник получит запрос и увидит ответ.":
      "Каждый посредник выбирает одного доверенного соседа. По пути видно искомое имя и вашу базовую карточку. Карточку из ответа сможете открыть только вы."}
      {" "}Запрос действует 12 часов. Ваши письма, витрина и адресная книга в него не входят.</small>
    <select aria-label="Посредник" value={selected} onChange={e=>select(e.target.value)}>
      <option value="">Выберите доверенный контакт</option>
      {contacts.map(p=><option key={p.id+p.device} value={p.id+"|"+p.device}>{p.label} · {short(p.id)}</option>)}
    </select>
    <button type="button" disabled={!contact||busy} onClick={async()=>{
      if(!contact)return;
      wait(true);say("");
      try{await session.discovery.ask(address,contact,limit);}catch(e){say(messageError(e));}finally{wait(false);}
    }}><Find/>Найти получателя</button>
    {msg&&<small role="alert">{msg}</small>}
  </div>;
}

export default function MailDiscovery({profile,session,done,close,refresh,polling,live,status}:Props&
  {done:Done;close:()=>void;refresh:()=>void;polling:boolean;live:boolean;status:string}){
  const {searches,settings}=session.snapshot();
  const list=searches.filter(r=>!["closed","forwarded"].includes(r.state)&&r.question.until>Date.now());
  return <section className="pm-mail im"><section className="im-prefs" data-theme={settings.theme}>
    <div className="im-bar"><button onClick={close} aria-label="Вернуться в почту"><ArrowLeft/></button>
      <h2>Поиск адресов</h2>
      <button aria-label="Проверить ответы" disabled={!live||polling} onClick={refresh}><RefreshCw className={polling?"im-spin":""}/></button>
    </div>
    <div className="im-scroll"><div className="im-options im-requests">
      <small role="status">{!live?"Открыт локальный архив. Для поиска и проверки ответов откройте почту в приложении AltNet.":polling?"Проверяем ответы…":status}</small>
      {live&&<small>{profile==="anon"?"Tor":"Yggdrasil"} · Для поиска нажмите «Написать» и введите адрес в поле «Кому». Запросы передаются при проверке почты, пока клиенты на связи. Ответы от незнакомых людей требуют сверки ключа.</small>}
      {list.length===0&&<b>Нет активных запросов</b>}
      {list.map(row=><Entry key={row.question.nonce} {...{row,session,done}}/>)}
    </div></div>
  </section></section>;
}
