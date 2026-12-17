import {useState} from "react";
import {Hash,LockKeyhole,Mic,Send,ShieldCheck,UsersRound} from "lucide-react";
import {accountService,type ProfileView,type RoomDispatch} from "../core/identity/accountService";
import {inviteToAir} from "../core/rtc/contactAir";
import {hosted,roles,samePeer,allowed,type Edit,type Peer,type Role,type Channel} from "../core/communities/rooms";
import {receivedBoard,useChannels} from "../core/communities/useChannels";
import type {Community} from "../core/communities/directory";
import type {Communities} from "../core/communities/useCommunities";

const options=(all:boolean)=>Object.entries(roles).map(([v,label])=>v!=="removed"||all?<option key={v} value={v}>{label}</option>:null);
export default function RoomChannels({hub,row,owner}:{hub:Communities;row:Community;owner:ProfileView}){
  const {profile}=hub,{tag}=row;
  const {state,error,status,refresh}=useChannels(hub);
  const [selected,select]=useState(1),[peerKey,choose]=useState("");
  const [chosen,setRole]=useState<Role>(),[min,limit]=useState<Channel["min"]>("reader");
  const [name,rename]=useState(""),[text,write]=useState("");
  const [pending,stage]=useState<RoomDispatch>(),[busy,wait]=useState(false);
  const [message,tell]=useState(""),[failure,fail]=useState(""),[sent,confirm]=useState(false);
  if(!state)return error?<p role="alert">Не удалось открыть сохранённые каналы.</p>:null;
  const room=hosted(state,tag),admin=row.mine&&owner.primary;
  const letter=receivedBoard(state,row);
  const board=letter?.packet.kind==="board"?letter.packet:undefined;
  const feed=admin?room:board;
  if(!feed||board?.role==="removed")return <div className="cr-note" data-room-access={board?.role??"waiting"}>
    <LockKeyhole size={17}/>{row.mine?"Управление каналами доступно на основном устройстве.":board?
      "Владелец закрыл доступ к каналам. Подписка на страницу сохранена.":
      "Вы подписаны на страницу. Каналы появятся по личному приглашению владельца."}
  </div>;
  const channel=feed.channels.find(c=>c.id===selected)??feed.channels[0];
  const posts=feed.posts.filter(p=>p.channel===channel?.id);
  const marks=accountService.getSnapshot().reputation?.[profile]??[];
  const peers=owner.contacts.filter(c=>!marks.some(m=>m.id===c.id&&m.mark==="blocked")).flatMap(c=>
    c.devices.filter(d=>!d.revoked).map(d=>({id:c.id,device:d.id,key:c.id+":"+d.id,label:c.callsign+" · "+d.label+" · "+d.id.slice(0,8)})));
  const target=peers.find(x=>x.key===peerKey)??(!peerKey?peers[0]:undefined);
  const peer:Peer|undefined=admin?(target&&{id:target.id,device:target.device}):letter&&{id:letter.id,device:letter.device};
  const grant=peer&&room.members.find(m=>samePeer(m,peer));
  const role=chosen??grant?.role??"reader";
  const remote=status?.peers.find(p=>p.issuer===peer?.id&&p.device===peer.device&&p.cards&&p.state==="paired");
  const job=remote?.roomJobs?.find(j=>j.tag===tag);
  const requests=state.inbox.filter(l=>l.packet.kind==="proposal"&&allowed(room,l,l.packet)&&peers.some(p=>samePeer(p,l)));
  function reset(){
    stage(undefined);fail("");tell("");confirm(false);
  }
  async function perform(task:()=>Promise<void>){
    wait(true);fail("");
    try{await task();}catch(e){fail(e instanceof Error&&e.message?e.message:"Не удалось сохранить изменение.");}
    finally{wait(false);}
  }
  function edit(edit:Edit){
    reset();
    void perform(async()=>{
      const result=await accountService.rooms(profile,owner.id,{op:"edit",tag,edit});
      if(edit.op==="channel"){rename("");select(hosted(result.state,tag).seq);}
      if(edit.op==="post")write("");
      if(edit.op==="grant")setRole(undefined);
      tell("Сохранено у вас. Чтобы обновить каналы у участника, передайте ему новую версию.");
    });
  }
  function prepare(remove=0){
    if(!peer)return;
    reset();
    void perform(async()=>{
      const reply=admin?undefined:{channel:channel.id,text:remove?"":text,remove};
      const {prepared}=await accountService.rooms(profile,owner.id,{op:"prepare",tag,peer,reply});
      stage(prepared);
      tell(admin?(grant?.role==="removed"?"Будет передано уведомление об исключении.":"Подготовлены каналы для роли «"+roles[grant!.role]+"»."):
        remove?"Владелец получит запрос на удаление.":"Владелец проверит предложение перед публикацией.");
    });
  }
  function send(){
    if(!pending||!peer||!samePeer(peer,pending.peer))return;
    void perform(async()=>{
      await pending.send();
      if(!admin)write("");
      stage(undefined);confirm(true);refresh();
      tell("В очереди на отправку через "+(profile==="fast"?"Yggdrasil.":"Tor."));
    });
  }
  const access=admin?"owner":board?.role;
  return <section className="cr-panel" data-room-access={access} aria-label="Каналы сервера">
    <header><Hash size={20}/><h2>Каналы</h2><span>{admin?"Владелец":board&&roles[board.role]}</span></header>
    <div className="cr-grid">
      <nav aria-label="Выбор канала">
        {feed.channels.map(c=><button type="button" className="cm-btn" key={c.id} data-room-channel={c.id}
          aria-pressed={c===channel} title={roles[c.min]} onClick={()=>{reset();select(c.id);write("");}}>
          {c.min==="reader"?<Hash size={16}/>:<LockKeyhole size={15}/>}<bdi>{c.name}</bdi>
        </button>)}
      </nav>
      <div className="cr-log">
        {channel&&<><strong>{channel.name}</strong> <small>· {roles[channel.min]} и выше</small></>}
        {!posts.length&&<p>{channel?"В канале пока нет сообщений.":"Вам пока не открыли ни одного канала."}</p>}
        {posts.map(post=><article key={post.id} data-room-post>
          <strong dir="auto">{post.author}</strong><p dir="auto">{post.text}</p>
          {(admin||board?.role==="moderator")&&<button className="an-text-action" disabled={busy}
            onClick={()=>admin?edit({op:"erase",id:post.id}):prepare(post.id)}>{admin?"Удалить":"Запросить удаление"}</button>}
        </article>)}
        {admin&&channel?.id!==1&&!posts.length&&<button className="an-text-action" disabled={busy} onClick={()=>edit({op:"drop",channel:channel.id})}>Удалить пустой канал</button>}
        {channel&&(admin||board?.role!=="reader")&&<form onSubmit={e=>{e.preventDefault();if(!busy&&text.trim()){if(admin)edit({op:"post",channel:channel.id,text});else prepare();}}}>
          <input data-room-text placeholder={admin?"Написать в канал":"Предложить сообщение"} aria-label="Сообщение" maxLength={800}
            value={text} onChange={e=>{reset();write(e.target.value);}}/>
          <button className="cm-btn cm-primary" data-room-post-add disabled={!text.trim()||busy}>{admin?"Добавить":"Подготовить"}</button>
        </form>}
      </div>
    </div>
    {admin&&<>
      <details><summary data-room-create>Создать канал</summary>
        <form onSubmit={e=>{e.preventDefault();if(!busy&&name.trim())edit({op:"channel",name,min});}}>
          <input data-room-name placeholder="Название канала" aria-label="Название канала" maxLength={40} value={name} onChange={e=>rename(e.target.value)}/>
          <select aria-label="Минимальная роль" data-room-min value={min} onChange={e=>limit(e.target.value as Channel["min"])}>{options(false)}</select>
          <button className="cm-btn" data-room-create-add disabled={busy||!name.trim()}>Создать</button>
        </form>
      </details>
      {!!requests.length&&<div className="cr-review"><h3>На проверке · {requests.length}</h3>
        {requests.map(l=>{
          const p=l.packet;
          if(p.kind!=="proposal")return null;
          return <article key={l.id} data-room-review>
            <strong>{owner.contacts.find(c=>c.id===l.id)?.callsign} · #{room.channels.find(c=>c.id===p.channel)?.name}</strong>
            <p>{p.remove?"Удалить сообщение «"+room.posts.find(x=>x.id===p.remove)?.text+"»?":p.text}</p>
            <div className="cm-actions">{[true,false].map(allow=><button key={String(allow)} className="cm-btn" data-room-allow={allow}
              disabled={busy} onClick={()=>edit({op:"review",peer:{id:l.id,device:l.device},seq:p.seq,allow})}>
              {allow?(p.remove?"Удалить":"Опубликовать"):"Отклонить"}</button>)}</div>
          </article>;
        })}
      </div>}
      <header><UsersRound size={18}/><h3>Доступ по приглашению</h3></header>
      {!peers.length?<p>Для приглашения добавьте проверенный контакт в этом профиле.</p>:<>
        <form onSubmit={e=>{e.preventDefault();if(!busy&&peer)edit({op:"grant",peer,role});}}>
          <select data-room-peer aria-label="Участник и устройство" value={target?.key??""} onChange={e=>{
            reset();choose(e.target.value);setRole(undefined);
          }}>
            {!target&&<option value="">Выберите контакт</option>}
            {peers.map(p=><option key={p.key} value={p.key}>{p.label}</option>)}
          </select>
          <select data-room-role aria-label="Новая роль" value={role} onChange={e=>{reset();setRole(e.target.value as Role);}}>{options(!!grant)}</select>
          <button className="cm-btn" data-room-grant disabled={busy||!peer||grant?.role===role||(!grant&&role==="removed")}>Сохранить роль</button>
        </form>
        <p data-room-granted={grant?.role}>{grant?"Действующая роль · "+roles[grant.role]:"Доступ ещё не выдан"}. Автор предлагает сообщения, модератор также может запросить удаление. Решение за владельцем.</p>
        <p>Передавайте каждое обновление выбранному участнику отдельно. Исключение закрывает новые публикации. Ранее отправленные копии могут остаться у получателя.</p>
      </>}
    </>}
    {!admin&&board?.role!=="reader"&&<p>У владельца на проверке остаётся только последнее предложение от вас для этого сервера.</p>}
    <div className="cm-actions">
      {admin&&grant&&!pending&&<button className="cm-btn cm-primary" data-room-prepare disabled={busy||role!==grant.role} onClick={()=>prepare()}>
        <ShieldCheck size={16}/>{grant.role==="removed"?"Подготовить отзыв":"Подготовить отправку"}</button>}
      {pending&&peer&&samePeer(peer,pending.peer)&&<>
        <button className="cm-btn cm-primary" disabled={busy} data-room-send onClick={send}><Send size={15}/>Отправить через {profile==="anon"?"Tor":"Yggdrasil"}</button>
        <button className="cm-btn" disabled={busy} onClick={reset}>Отмена</button>
      </>}
      {peer&&profile==="fast"&&window.altNetVoice?.air&&(!admin||grant&&grant.role!=="removed")&&
        <button className="cm-btn" onClick={()=>inviteToAir(peer.id)}><Mic size={16}/>Личный вызов в «Эфир»</button>}
    </div>
    {message&&<p role="status" data-room-sent={sent||undefined}>{message}</p>}
    {job&&<p>{job.saved?"Устройство подтвердило получение последней отправки.":job.outdated?"Предыдущая отправка устарела.":"Ожидаем подтверждения последней отправки."}</p>}
    {pending&&profile==="anon"&&!remote&&<p>Для отправки включите обмен карточками с этим устройством через Tor.</p>}
    {failure&&<p role="alert">{failure}</p>}
  </section>;
}
