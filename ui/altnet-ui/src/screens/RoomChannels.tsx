import CinemaLobby from "./CinemaLobby";
import type {WatchRequest} from "../core/communities/cinema";
import RoomFiles from "./RoomFiles";
import {useLayoutEffect,useRef,useState} from "react";
import {Hash,LockKeyhole,Mic,Send,ShieldCheck,UsersRound} from "lucide-react";
import {accountService,type ProfileView,type RoomDispatch} from "../core/identity/accountService";
import {inviteToAir} from "../core/rtc/contactAir";
import {hosted,roles,samePeer,allowed,streamFor,type Edit,type Peer,type Role,type Channel} from "../core/communities/rooms";
import {keeperFor} from "../core/communities/keepers";
import {receivedBoard} from "../core/communities/useChannels";
import type {Community} from "../core/communities/directory";
import type {Communities} from "../core/communities/useCommunities";

function Conversation({children}: {children:React.ReactNode}){
  const scroll=useRef<HTMLDivElement>(null),pinned=useRef(true);
  useLayoutEffect(()=>{
    const el=scroll.current;
    if(el&&pinned.current)el.scrollTop=el.scrollHeight;
  },[children]);
  return <div ref={scroll} className="cr-scroll" role="log" aria-label="Переписка" onScroll={e=>{
    const el=e.currentTarget;
    pinned.current=el.scrollHeight-el.scrollTop-el.clientHeight<48;
  }}>{children}</div>;
}

const options=(all:boolean)=>Object.entries(roles).map(([v,label])=>v!=="removed"||all?<option key={v} value={v}>{label}</option>:null);
export default function RoomChannels({hub,row,owner,watch}:{watch?:(r:WatchRequest)=>void;hub:Communities;row:Community;owner:ProfileView}){
  const {profile}=hub,{tag}=row;
  const {state,error,status,refresh}=hub.channels;
  const [selected,select]=useState(1),[peerKey,choose]=useState("");
  const [choice,chooseMesh]=useState<boolean>();
  const [liveChoice,changeLive]=useState<boolean>();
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
  const live=role!=="removed"&&(liveChoice??(grant?.chat!==undefined));
  const mesh=live&&role!=="reader"&&(choice??!!grant?.mesh);
  const stream=peer&&streamFor(state,tag,peer,admin);
  const automatic=admin?room.members.filter(m=>m.chat!==undefined&&streamFor(state,tag,m,true)?.epoch===m.epoch).length:0;
  const chat=admin?automatic>0:board?.chat!==undefined;
  const canWrite=admin||board?.role==="writer"||board?.role==="moderator";
  const waiting=stream?.pending.filter(e=>e.channel===channel?.id)??[];
  const links=peer&&board&&stream?(board.links??[]).flatMap(l=>{
    const contact=peers.find(x=>samePeer(x,l));
    return contact?[{contact,link:l,k:keeperFor(state,tag,peer,l)}]:[];
  }):[];
  const direct=links.flatMap(({contact,k})=>k?.saved.filter(e=>e.channel===channel?.id)
    .map(e=>({...e,key:contact.key+e.id,author:owner.contacts.find(c=>c.id===contact.id)!.callsign}))??[]);
  const recent=[...direct,...waiting.map(e=>({...e,key:"w"+e.id,author:owner.callsign}))].sort((a,b)=>a.id-b.id);
  const active=links.filter(x=>x.k?.seen&&x.link.channels.includes(channel?.id)).length;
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
      if(edit.op==="grant"){
        setRole(undefined);changeLive(undefined);chooseMesh(undefined);
        tell("Роль сохранена. Подготовьте и отправьте "+(edit.role==="removed"?"отзыв.":"приглашение."));
      }else if(!automatic)tell("Сохранено у вас. Чтобы обновить каналы у участника, передайте ему новую версию.");
    });
  }
  function post(){
    if(busy||!text.trim()||!channel)return;
    if(admin){edit({op:"post",channel:channel.id,text});return;}
    if(!chat){prepare();return;}
    if(!peer||!stream)return;
    reset();
    void perform(async()=>{
      await accountService.rooms(profile,owner.id,{op:"say",tag,peer,channel:channel.id,text});
      write("");
    });
  }
  function prepare(remove=0,connect=false){
    if(!peer)return;
    reset();
    void perform(async()=>{
      const reply=admin||connect?undefined:{channel:channel.id,text:remove?"":text,remove};
      const {prepared}=await accountService.rooms(profile,owner.id,{op:"prepare",tag,peer,reply,connect});
      stage(prepared);
      tell(connect?"Вы разрешаете автоматически передавать свои сообщения владельцу сервера.":admin?(grant?.role==="removed"?"Будет передано уведомление об исключении.":"Подготовлены каналы для роли «"+roles[grant!.role]+"»."):
        remove?"Владелец получит запрос на удаление.":"Владелец проверит предложение перед публикацией.");
    });
  }
  function keeper(contact:Peer,action:"start"|"stop"|"restore"){
    if(!peer)return;
    const dest={id:contact.id,device:contact.device};
    reset();
    void perform(async()=>{
      if(action==="restore"){
        await accountService.rooms(profile,owner.id,{op:"restore",tag,peer:dest,root:peer});
        return;
      }
      const {prepared}=await accountService.rooms(profile,owner.id,{op:"prepare",tag,peer:dest,root:peer,end:action==="stop"});
      stage(prepared);
      const label=peers.find(p=>samePeer(p,dest))?.label;
      tell(action==="stop"?"Остановить обмен с "+label+" и убрать временные копии этой пары?":
        "Разрешить обмен с "+label+"? Собеседник сможет читать сообщения общих каналов. Резерв открывает только исходное устройство.");
    });
  }
  function send(){
    if(!pending||!peer||(!pending.keeper&&!samePeer(peer,pending.peer)))return;
    void perform(async()=>{
      await pending.send();
      if(!admin&&!pending.keeper)write("");
      stage(undefined);confirm(true);refresh();
      if(pending.keeper){tell(pending.end?"Хранение отключено.":"Обмен разрешён. Ждём подтверждения собеседника.");return;}
      tell((admin?grant?.chat!==undefined:chat)?"Автодоставка включена.":"В очереди на отправку через "+(profile==="fast"?"Yggdrasil.":"Tor."));
    });
  }
  const access=admin?"owner":board?.role;
  return <section className="cr-panel" data-room-access={access} aria-label="Каналы сервера">
    <header><Hash size={20}/><h2>Каналы</h2><span>{admin?"Владелец":board&&roles[board.role]}</span></header>
    {chat&&<div className="cr-live" data-room-live={admin?automatic:stream?"active":"invited"}>
      <span/>Групповой чат · {profile==="fast"?"Yggdrasil":"Tor"}
      <small>{admin?"Автодоставка · "+automatic:active?"Хранителей · "+active:stream?"Через владельца":canWrite?"Можно подключиться":"Только чтение"}</small>
    </div>}
    {channel&&watch&&<CinemaLobby key={channel.id} hub={hub} row={row} channel={channel} watch={watch}/>}
    <div className="cr-grid">
      <nav aria-label="Выбор канала">
        {feed.channels.map(c=><button type="button" className="cm-btn" key={c.id} data-room-channel={c.id}
          aria-pressed={c===channel} title={roles[c.min]} onClick={()=>{reset();select(c.id);write("");}}>
          {c.min==="reader"?<Hash size={16}/>:<LockKeyhole size={15}/>}<bdi>{c.name}</bdi>
        </button>)}
      </nav>
      <div className="cr-log">
        {channel&&<><strong>{channel.name}</strong> <small>· {roles[channel.min]} и выше</small></>}
        {!posts.length&&!recent.length&&<p>{channel?"В канале пока нет сообщений.":"Вам пока не открыли ни одного канала."}</p>}
        <Conversation key={channel?.id}>
        {posts.slice(-64).map(post=><article key={post.id} data-room-post>
          <strong dir="auto">{post.author}</strong><p dir="auto">{post.text}</p>
          {(admin||board?.role==="moderator"&&!chat)&&<button className="an-text-action" disabled={busy}
            onClick={()=>admin?edit({op:"erase",id:post.id}):prepare(post.id)}>{admin?"Удалить":"Запросить удаление"}</button>}
        </article>)}
        {recent.map(e=>{
          const copies=links.filter(x=>x.k&&x.link.channels.includes(e.channel)&&x.k.ack>=e.id).length;
          return <article key={e.key} data-room-waiting={e.key.startsWith("w")||undefined}
            data-room-direct={!e.key.startsWith("w")||undefined}>
            <strong dir="auto">{e.author}</strong><p dir="auto">{e.text}</p>
            <small>{!e.key.startsWith("w")?"Получено от участника":copies?"Копий у участников · "+copies:"Ждёт подтверждения владельца"}</small>
          </article>;
        })}
        </Conversation>
        {channel&&(admin||letter)&&<RoomFiles key={tag+channel.id} profile={profile} owner={owner} tag={tag} state={state}
          channel={channel.id} root={admin?{id:owner.id,device:owner.deviceId}:{id:letter!.id,device:letter!.device}}/>}
        {admin&&channel?.id!==1&&!posts.length&&<button className="an-text-action" disabled={busy} onClick={()=>edit({op:"drop",channel:channel.id})}>Удалить пустой канал</button>}
        {!admin&&chat&&canWrite&&!stream&&!pending&&<button className="cm-btn cm-primary" data-room-connect disabled={busy} onClick={()=>prepare(0,true)}>Подключиться к чату</button>}
        {channel&&canWrite&&(admin||!chat||stream)&&<form onSubmit={e=>{e.preventDefault();post();}}>
          <input data-room-text placeholder={chat?"Сообщение в #"+channel.name:admin?"Написать в канал":"Предложить сообщение"} aria-label="Сообщение" maxLength={800}
            value={text} onChange={e=>{reset();write(e.target.value);}}/>
          <button className="cm-btn cm-primary" data-room-post-add disabled={!text.trim()||busy}>{chat?<><Send size={14}/>Отправить</>:admin?"Добавить":"Подготовить"}</button>
        </form>}
      </div>
    </div>
    {!!links.length&&<details className="cr-backup">
      <summary data-room-storage><ShieldCheck size={16}/> Переписка без владельца
        <small>{links.filter(x=>x.k?.seen).length} из {links.length}</small></summary>
      <p>Выберите проверенный контакт. После согласия обоих устройств сообщения общих каналов пойдут друг другу. Зашифрованные копии хранятся до подтверждения владельцем.</p>
      {links.map(({contact,k,link})=><div key={contact.key} className="cr-pair">
        <strong dir="auto">{contact.label}</strong>
        <small>{board?.channels.filter(c=>link.channels.includes(c.id)).map(c=>"#"+c.name).join(" · ")}</small>
        {k&&<small data-room-paired={k.seen?"yes":"waiting"}>{k.seen?"Связь подтверждена · у вас копий "+k.saved.length:"Ожидаем согласия участника"}</small>}
        {k?.ask?<small role="status">Запрошена история…</small>:k?.restored?<small role="status" data-room-restored={k.restored}>Проверено копий · {k.restored}</small>:null}
        <div className="cm-actions">
          {k?<><button className="cm-btn" data-room-restore disabled={busy||!k.seen} onClick={()=>keeper(contact,"restore")}>Восстановить историю</button>
            <button className="an-text-action" disabled={busy} data-room-stop onClick={()=>keeper(contact,"stop")}>Отключить хранение</button></>:
            <button className="cm-btn" data-room-volunteer disabled={busy} onClick={()=>keeper(contact,"start")}>Хранить друг у друга</button>}
        </div>
      </div>)}
    </details>}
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
        <form onSubmit={e=>{e.preventDefault();if(!busy&&peer)edit({op:"grant",peer,role,chat:live,mesh});}}>
          <select data-room-peer aria-label="Участник и устройство" value={target?.key??""} onChange={e=>{
            reset();choose(e.target.value);setRole(undefined);changeLive(undefined);chooseMesh(undefined);
          }}>
            {!target&&<option value="">Выберите контакт</option>}
            {peers.map(p=><option key={p.key} value={p.key}>{p.label}</option>)}
          </select>
          <select data-room-role aria-label="Новая роль" value={role} onChange={e=>{reset();setRole(e.target.value as Role);}}>{options(!!grant)}</select>
          <button className="cm-btn" data-room-grant disabled={busy||!peer||grant?.role===role&&live===(grant.chat!==undefined)&&mesh===!!grant.mesh||(!grant&&role==="removed")}>Сохранить роль</button>
        </form>
        {role!=="removed"&&<label className="cr-toggle"><input data-room-auto type="checkbox" checked={live} disabled={busy}
          onChange={e=>{reset();changeLive(e.target.checked);}}/>Групповой чат с автодоставкой</label>}
        {live&&role!=="reader"&&<label className="cr-toggle"><input data-room-mesh type="checkbox" checked={mesh} disabled={busy}
          onChange={e=>{reset();chooseMesh(e.target.checked);}}/>Разрешить взаимное хранение без владельца</label>}
        {mesh&&<p>Участники этой группы получат идентификаторы профиля и устройства друг друга. Для обмена нужны проверенные контакты и согласие с обеих сторон.</p>}
        <p data-room-granted={grant?.role}>{grant?"Действующая роль · "+roles[grant.role]:"Доступ ещё не выдан"}. {live?
          "После отправки приглашения новые сообщения передаются автоматически. Авторы и модераторы пишут без предварительной проверки. Читатели только получают сообщения.":
          "Передавайте обновления вручную. Автор предлагает сообщения, модератор также может запросить удаление."}</p>
        <p>Исключение закрывает новые публикации. Ранее отправленные копии могут остаться у получателя.</p>
      </>}
    </>}
    {chat&&!links.length&&<p>Владелец передаёт переписку участникам. При отключении сообщения ждут в очереди. В ленте видны последние сообщения.</p>}
    {!admin&&!chat&&board?.role!=="reader"&&<p>У владельца на проверке остаётся только последнее предложение от вас для этого сервера.</p>}
    <div className="cm-actions">
      {admin&&grant&&!pending&&<button className="cm-btn cm-primary" data-room-prepare disabled={busy||role!==grant.role||live!==(grant.chat!==undefined)||mesh!==!!grant.mesh} onClick={()=>prepare()}>
        <ShieldCheck size={16}/>{grant.role==="removed"?"Подготовить отзыв":"Подготовить отправку"}</button>}
      {pending&&peer&&(pending.keeper||samePeer(peer,pending.peer))&&<>
        <button className="cm-btn cm-primary" disabled={busy} data-room-send onClick={send}><Send size={15}/>Отправить через {profile==="anon"?"Tor":"Yggdrasil"}</button>
        <button className="cm-btn" disabled={busy} onClick={reset}>Отмена</button>
      </>}
      {peer&&profile==="fast"&&window.altNetVoice?.air&&(!admin||grant&&grant.role!=="removed")&&
        <button className="cm-btn" onClick={()=>inviteToAir(peer.id)}><Mic size={16}/>Личный вызов в «Эфир»</button>}
    </div>
    {message&&<p role="status" data-room-sent={sent||undefined}>{message}</p>}
    {job&&!chat&&<p>{job.saved?"Устройство подтвердило получение последней отправки.":job.outdated?"Предыдущая отправка устарела.":"Ожидаем подтверждения последней отправки."}</p>}
    {pending&&profile==="anon"&&!remote&&<p>Для отправки включите обмен карточками с этим устройством через Tor.</p>}
    {failure&&<p role="alert">{failure}</p>}
  </section>;
}
