import {useState} from "react";
import {LockKeyhole,Plus,UsersRound,X} from "lucide-react";
import {accountService} from "../core/identity/accountService";
import {hosted,offlineUntil,streamFor} from "../core/communities/rooms";
import {jointEntry,jointFilms,jointTitle} from "../core/communities/jointFilms";
import {allows} from "../core/communities/management";
import {dutyPreview,portalWrite} from "../core/communities/server";
import {receivedBoard} from "../core/communities/useChannels";
import type {Communities} from "../core/communities/useCommunities";
import {videoKey,type VideoRow} from "../core/communities/videoCatalogue";
import {filmRef} from "../core/sites/filmJournal";
import {HoverPoster} from "./FilmPage";

function channels(hub?:Communities){
  const state=hub?.channels.state,owner=hub?.owner;
  if(!hub?.ready||hub.channels.error||!state||!owner)return [];
  return hub.rows.flatMap(row=>{
    if(!row.joined)return [];
    const admin=row.mine&&owner.primary,letter=receivedBoard(state,row);
    const board=letter?.packet.kind==="board"?letter.packet:undefined;
    const feed=admin?hosted(state,row.tag):board;
    if(!feed||(!admin&&(!letter||!board||board.role==="removed")))return [];
    const now=Date.now();
    const hidden=board?.portal?.duty&&letter?dutyPreview(state,board,letter,now).hidden:undefined;
    const peer=letter&&{id:letter.id,device:letter.device};
    const stream=peer&&board&&streamFor(state,row.tag,peer,false);
    return feed.channels.map(c=>{
      const write=admin||!!(board&&peer&&board.chat!==undefined&&stream?.epoch===board.epoch&&
        (!board.access||allows(board.access,"post",now))&&portalWrite(board,c.id,false,now)&&
        offlineUntil(state,board,peer,board.epoch,now)<=now);
      return {server:row.id,id:row.id+":"+c.id,name:row.name+" / #"+c.name,channel:c.id,tag:row.tag,admin,write,peer,
        lists:jointFilms(feed.posts.filter(p=>!hidden?.has(p.id)),c.id)};
    });
  });
}
export type JointSelection={room:string;focus:number};
type Props={openHall:(server:string,channel:number)=>void;value:JointSelection;setValue:(s:JointSelection)=>void;hub?:Communities;videos:VideoRow[];open:(r:VideoRow)=>void;query:string};
export function JointFilms({hub,videos,open,query,openHall,value:{room,focus},setValue}:Props){
  const pick=(id:number)=>setValue({room,focus:id});
  const [name,set]=useState(""),[film,select]=useState(""),[busy,wait]=useState(false),[notice,say]=useState("");
  const [erase,ask]=useState(0);
  const options=channels(hub),current=options.find(o=>o.id===room);
  const list=focus?current?.lists.find(l=>l.id===focus):current?.lists[0];
  const catalogue=new Map(videos.map(v=>[videoKey(v),v]));
  const available=[...catalogue].filter(([,v])=>v.kind==="film"&&
    !list?.items.some(i=>i.film.cid===v.clip.cid&&i.film.source===v.source));
  const selected=available.find(([k])=>k===film)?.[1];
  async function send(text:string,id?:number){
    if(!hub?.owner||!current?.write||busy)return;
    const {tag,channel,admin,peer}=current;
    wait(true);say("");
    try{
      if(admin){
        const result=await accountService.rooms(hub.profile,hub.owner.id,{op:"edit",tag,
          edit:id?{op:"erase",id}:{op:"post",channel,text}});
        if(!id&&text.startsWith("🎬 ")){pick(hosted(result.state,tag).seq);set("");}
        if(id&&id===list?.id)pick(0);
        say(id?"Запись удалена из канала.":"Сохранено в канале. Участники увидят изменения при обмене.");
      }else if(peer&&!id){
        await accountService.rooms(hub.profile,hub.owner.id,{op:"say",tag,peer,channel,text});
        say("В очереди канала. Запись появится после подтверждения владельцем.");
      }
      ask(0);select("");if(!id&&text.startsWith("🎬 "))set("");
    }catch{say("Канал не принял изменение. Проверьте права, доступность и свободное место в ленте.");}
    finally{wait(false);}
  }
  return <section className="vc fc fj-library" data-joint data-premiere-catalogue tabIndex={-1}>
    <header className="vc-head"><UsersRound size={27}/><div><h2>Смотрим вместе</h2>
      <small>Соберите программу сеанса с участниками своего сервера.</small></div>
      {!!options.length&&<select value={room} disabled={busy} aria-label="Канал подборки" onChange={e=>{
        setValue({room:e.target.value,focus:0});say("");ask(0);select("");set("");
      }}><option value="">Выберите канал</option>
        {options.map(o=><option key={o.id} value={o.id}>{o.name}</option>)}</select>}</header>
    {!options.length&&<p>{hub?.channels.error?"Не удалось открыть список каналов.":"Создайте сервер или вступите в канал по приглашению. Подборки можно открыть после получения прав на чтение."}</p>}
    {room&&!current&&<p role="status">Канал больше недоступен. Выберите другой.</p>}
    {current&&<>
      <div className="vh-row">
        <button className="vh-action" data-joint-hall onClick={()=>openHall(current.server,current.channel)}>В кинозал</button>
        <small>{current.admin?"Откройте «Кинозал» → «По расписанию», чтобы пригласить друзей и выбрать фильм.":"В канале вы можете ответить на приглашение и проголосовать."}</small>
      </div>
      <div className="fc-warn"><LockKeyhole size={17}/> Название и ссылки увидят читатели канала. Личные оценки и рецензии остаются у вас. Срок хранения зависит от истории канала.</div>
      {current.write?<form className="fj-form" onSubmit={e=>{
        e.preventDefault();
        if(name.trim())void send(jointTitle(name.trim()));
      }}><input aria-label="Новая совместная подборка" required maxLength={48} autoComplete="off" placeholder="Например, киновечер пятницы"
        value={name} onChange={e=>set(e.target.value.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu,""))}/>
        <button className="vh-action" data-create-joint disabled={!name.trim()||busy}><Plus size={16}/>Создать в канале</button></form>:
        <small>Только чтение. Для добавления нужны право писать и активная автодоставка канала.</small>}
      {notice&&<p role="status">{notice}</p>}
      <nav className="fj-lists">{current.lists.map(l=><button key={l.id} data-joint-list={l.id} disabled={busy}
        aria-pressed={l===list} onClick={()=>{pick(l.id);ask(0);say("");select("");}}><bdi>{l.name}</bdi> · {l.items.length} <small>{l.author}{current.lists.some(v=>v!==l&&v.author===l.author&&v.name===l.name)?" · №"+l.id:""}</small></button>)}</nav>
      {focus!==0&&!list&&<p role="status">Подборка недоступна. Выберите другую или создайте новую.</p>}
      {list&&<>
        {current.write&&<div className="fj-form">
          <select aria-label="Фильм для канала" value={selected?film:""} disabled={busy} onChange={e=>select(e.target.value)}>
            <option value="">{available.length?"Выберите фильм или серию":"Нет доступных дополнений"}</option>
            {available.map(([k,v])=><option key={k} value={k}>{v.label} · {v.author}</option>)}</select>
          <button className="vh-action vh-primary" data-joint-add disabled={!selected||busy}
            onClick={()=>selected&&void send(jointEntry(list.id,filmRef(selected)))}>Добавить в подборку</button>
        </div>}
        {current.admin&&<button className="vc-name" disabled={busy} onClick={()=>ask(list.id)}>Убрать подборку</button>}
        {current.admin&&!!erase&&<div className="vh-row">
          <span>{erase===list.id?"Заголовок исчезнет. Отдельные сообщения о фильмах останутся в канале.":"Удалить сообщение о фильме из канала?"}</span>
          <button className="vh-action" disabled={busy} onClick={()=>void send("",erase)}>Подтвердить удаление</button>
          <button className="vc-name" onClick={()=>ask(0)}>Отмена</button></div>}
        <div className="vh-grid">
          {list.items.map(({id,film:f,author})=>{
            const v=catalogue.get(f.source+":"+f.cid);
            if(query&&!(author+" "+(v?.label??f.title)).toLocaleLowerCase("ru").includes(query))return null;
            return <article key={id} data-joint-item={id}>
              {v?<button className="vh-open" onClick={()=>open(v)}><span className="vh-cover"><HoverPoster row={v}/></span>
                <strong dir="auto">{v.label}</strong></button>:<small>Нет в каталоге · <bdi>{f.title}</bdi></small>}
              <small>Выбор участника · <bdi>{author}</bdi></small>
              {current.admin&&<button className="vc-name" data-joint-remove disabled={busy} onClick={()=>ask(id)}><X size={15}/>Убрать</button>}
            </article>;
          })}
        </div>
      </>}
    </>}
  </section>;
}
