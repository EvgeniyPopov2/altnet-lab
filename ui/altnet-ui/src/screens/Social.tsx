import {createContext,useContext,useState,type ReactNode} from "react";
import {Bell,Check,MessageCircle,Radio,UserRoundPlus} from "lucide-react";
import {accountService,type Profile,type ProfileView} from "../core/identity/accountService";
import type {NetworkView} from "../core/communities/catalogue";
import type {Comment} from "../core/communities/discussion";
import type {Change,Shelf} from "../core/sites/movieShelf";
import type {news} from "../core/communities/subscriptions";
import "./social.css";

type Session={open?:import("./Discovery").OpenSite;play?:(m:import("../core/communities/travel").Picked)=>void;mode:Profile;owner:ProfileView;view:NetworkView;data:Shelf;change:(action:Change)=>void};
const Social=createContext<Session|null>(null);
export function SocialScope({children,...session}:Session&{children:ReactNode}){
  return <Social.Provider value={session}>{children}</Social.Provider>;
}

export function Permissions(){
  const s=useContext(Social);
  const [notice,set]=useState(""),[busy,wait]=useState(false);
  if(!s)return null;
  const {mode,owner,view}=s;
  function update(command:{op:"talk";value:boolean}|{op:"mute";author:string;hide:false}){
    set("");wait(true);
    void accountService.discovery(mode,owner.id,command).catch(()=>set("Не удалось обновить настройки обсуждений.")).finally(()=>wait(false));
  }
  return <div className="so-consent">
    <h2><MessageCircle size={19}/>Обсуждения</h2>
    <p>Открытые комментарии видны участникам сети. Включение разрешает получать и пересылать их через устройства, которые тоже согласились. Для чтения писать не обязательно.</p>
    <label><input type="checkbox" disabled={busy} checked={!!view.talk} onChange={e=>update({op:"talk",value:e.target.checked})}/>Разрешить обмен комментариями</label>
    {view.talk&&<small>Подключённых устройств с обсуждениями · {view.partners??0}. Публикации и комментарии подписаны одним ключом этого профиля на устройстве.</small>}
    {!!view.muted?.length&&<details><summary>Скрытые авторы · {view.muted.length}</summary>
      {view.muted.map(id=><button key={id} title={id} onClick={()=>update({op:"mute",author:id,hide:false})}>Вернуть · {id.slice(0,12)}</button>)}</details>}
    {notice&&<p role="alert">{notice}</p>}
  </div>;
}

export function AuthorButton({id,name}:{id:string;name:string}){
  const s=useContext(Social);
  if(!s||s.owner.id===id)return null;
  const active=s.data.following.includes(id);
  return <button type="button" className="so-author" aria-label={(active?"Отписаться от автора ":"Подписаться на автора ")+name}
    aria-pressed={active} onClick={()=>s.change({op:"follow",id,value:!active})}>
    {active?<Check size={15}/>:<UserRoundPlus size={15}/>}{active?"Вы подписаны":"Подписаться"}</button>;
}

export function Discussion({cid}:{cid:string}){
  const s=useContext(Social);
  const [shown,open]=useState(false);
  if(!s||![s.view.own,...s.view.sources].some(a=>a?.items.some(i=>i.cid===cid)))return null;
  const comments=s.view.comments?.filter(c=>c.cid===cid)??[];
  return <div className="so-thread">
    <button className="so-control" type="button" aria-expanded={shown} onClick={()=>open(!shown)}><MessageCircle size={15}/>Комментарии {comments.length||""}</button>
    {shown&&(s.view.talk?<Composer key={cid} session={s} cid={cid} comments={comments}/>:
      <p>Чтобы участвовать, откройте «Публикации» → «Обмен каталогом» и разрешите обмен комментариями.</p>)}
  </div>;
}

function Composer({session,cid,comments}:{session:Session;cid:string;comments:Comment[]}){
  const {mode,owner,view}=session;
  const [alias,name]=useState(""),[text,write]=useState(""),[note,tell]=useState("");
  const [busy,wait]=useState(false),[reply,quote]=useState(""),[editing,edit]=useState(""),[remove,ask]=useState("");
  function reset(){edit("");quote("");write("");ask("");}
  async function act(op:"save"|"remove"|"mute",key=""){
    wait(true);tell("");
    try{
      if(op==="mute")await accountService.discovery(mode,owner.id,{op:"mute",author:key,hide:true});
      else await accountService.discovery(mode,owner.id,{op:"comment",cid,alias,text:op==="remove"?"":text,
        reply,edit:op==="remove"?key:editing});
      reset();
      tell(op==="mute"?"Автор скрыт.":op==="remove"?"Отзыв сохранён. Ранее полученные копии могут остаться.":
        view.partners?"Комментарий сохранён для отправки.":"Сохранено. Отправим, когда появится участник с включённым обменом.");
    }catch{tell("Не удалось сохранить. Проверьте текст, доступность публикации и лимит обсуждения.");}
    finally{wait(false);}
  }
  return <div className="so-talk">
    {comments.map(c=>{
      const original=comments.find(n=>n.key===c.reply);
      return <article key={c.key}>
        <strong dir="auto">{c.alias}</strong> <small title={c.author}>{c.mine?"Вы":c.author.slice(0,10)} · {new Date(c.issued).toLocaleString("ru-RU")}</small>
        {c.reply&&<blockquote>{original?original.alias+" · "+original.text.slice(0,80):"Ответ на недоступный комментарий"}</blockquote>}
        <p dir="auto">{c.text}</p>
        <div className="tr-choices">
          <button disabled={busy} onClick={()=>{quote(c.key);edit("");ask("");}}>Ответить</button>
          {c.mine?<><button disabled={busy} onClick={()=>{edit(c.key);name(c.alias);write(c.text);quote("");ask("");}}>Изменить</button>
            <button disabled={busy} onClick={()=>remove===c.key?void act("remove",c.key):ask(c.key)}>{remove===c.key?"Подтвердить отзыв":"Отозвать"}</button></>:
            <button disabled={busy} onClick={()=>void act("mute",c.author)}>Скрыть автора</button>}
        </div>
      </article>;
    })}
    <form onSubmit={e=>{e.preventDefault();if(!busy&&text.trim()&&alias.trim())void act("save");}}>
      <small>Открытая запись на 72 часа. У псевдонима тот же ключ, что у ваших публикаций. До четырёх записей на обсуждение с учётом отзывов.</small>
      {(reply||editing||remove)&&<button type="button" onClick={reset}>{editing?"Правка":reply?"Ответ · "+(comments.find(n=>n.key===reply)?.alias??""):"Отзыв"} · отменить</button>}
      <input required disabled={busy} placeholder="Псевдоним" aria-label="Подпись комментария" value={alias} maxLength={32} onChange={e=>name(e.target.value)} autoComplete="off" spellCheck={false}/>
      <textarea required disabled={busy} placeholder="Ваш комментарий" aria-label="Открытый комментарий" value={text} maxLength={480}
        onChange={e=>write(e.target.value.replace(/[\r\n\t]/g," "))} spellCheck={false} autoComplete="off"/>
      <button className="cm-btn cm-primary" disabled={busy||!alias.trim()||!text.trim()}>{editing?"Сохранить правку":"Опубликовать комментарий"}</button>
    </form>
    {note&&<p role="status">{note}</p>}
  </div>;
}

export function Arrivals({items}:{items:ReturnType<typeof news>}){
  const s=useContext(Social)!;
  const [author,select]=useState(""),[fresh,filter]=useState(false);
  const [limit,more]=useState(12);
  const names=new Map([...[s.owner,...s.owner.contacts].map(c=>[c.id,c.callsign] as const),...s.view.sources.map(c=>[c.id,c.alias] as const)]);
  const visible=items.filter(h=>(!author||author===h.source)&&(!fresh||!h.read));
  const unread=visible.filter(h=>!h.read);
  return <section className="so-arrivals">
    <div className="tr-title"><h2>Новинки · {visible.length}</h2><div className="tr-choices">
      <button aria-pressed={fresh} onClick={()=>filter(!fresh)}><Bell size={15}/>Непросмотренные</button>
      <button disabled={!unread.length} onClick={()=>s.change({op:"readNews",items:unread.map(h=>({author:h.source,cid:h.cid}))})}>Отметить просмотренными</button>
    </div></div>
    <p className="ds-tip">Сверху новые поступления на это устройство. {s.mode==="anon"&&"В анонимном профиле отметки просмотра действуют до блокировки."}</p>
    {!!s.data.following.length&&<div className="so-filter"><select value={author} aria-label="Автор новинок" onChange={e=>select(e.target.value)}>
      <option value="">Все подписки · {s.data.following.length}</option>
      {s.data.following.map(id=><option key={id} value={id}>{names.get(id)??"Недоступный автор"} · {id.slice(0,10)}</option>)}
    </select>{author&&<button className="cm-btn" onClick={()=>{s.change({op:"follow",id:author,value:false});select("");}}>Отписаться</button>}</div>}
    {!visible.length&&<p className="tr-info">{s.data.following.length?"Новых доступных материалов по этим условиям нет.":"Нажмите «Подписаться» у автора в публикациях, музыке или клипах."}</p>}
    <div className="tr-grid">{visible.slice(0,limit).map(h=><article key={h.key} className="ds-hit">
      <small>{h.read?"Просмотрено":"Новое"} · <bdi>{h.author}</bdi> · {h.source.slice(0,10)}</small>
      <h3 dir="auto">{h.label}</h3>
      <button className="an-text-action" onClick={e=>{
        s.change({op:"readNews",items:[{author:h.source,cid:h.cid}]});
        if(h.clip)s.play?.(h.clip);
        else s.open?.("ipfs://"+h.cid,e.currentTarget);
      }}>{h.clip?.kind==="music"?"Слушать":h.clip?"Смотреть":"Открыть в AltNet"}</button>
      <Discussion cid={h.cid}/>
    </article>)}</div>
    {visible.length>limit&&<button className="cm-btn" onClick={()=>more(limit+12)}>Показать ещё</button>}
  </section>;
}
export function RadioCard({start}:{start:()=>void}){
  return <section className="so-radio"><div><small><Radio size={18}/>ALT / РАДИО</small><h2>Своя волна</h2>
    <p>Музыка из доступных каналов. Когда очередь закончится, радио само подберёт новые треки.</p></div>
    <button className="tr-play" onClick={start}>Включить радио</button></section>;
}
