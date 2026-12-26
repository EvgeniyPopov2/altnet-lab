import MessageSiteText from "../components/MessageSiteText";
import {grant as authorityGrant} from "../core/communities/succession";
import {currentEntry,offlineUntil} from "../core/communities/rooms";
import {useGroupClock} from "../core/communities/useGroupClock";
import {AdminTools,PostActions} from "./GroupGovernance";
import {outcomes,type Control} from "../core/communities/governance";
import {ManagementPanel,ParticipantSettings} from "./GroupManagement";
import {allows,canConnect,type Ability} from "../core/communities/management";
import {previewGroup} from "../core/communities/preview";
import {ForumBar} from "./GroupForum";
import {WatchButton} from "./GroupAlerts";
import type {GroupRow} from "../core/communities/groups";
import type {Move} from "../core/communities/forum";
import CinemaLobby from "./CinemaLobby";
import type {WatchRequest} from "../core/communities/cinema";
import {ChannelNav,ServerStudio,ServerPost,DutyActions} from "./ServerStudio";
import {dutyPreview,portalWrite,type ServerRequest} from "../core/communities/server";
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
type Draft={value:string};
type Prepared=RoomDispatch&{replyDraft?:Draft};

export default function RoomChannels({hub,row,owner,watch,visit}:{visit?:{channel:number;agenda:boolean};watch?:(r:WatchRequest)=>void;hub:Communities;row:Community|GroupRow;owner:ProfileView}){
  const {profile}=hub,{tag}=row;
  const {state,error,status,refresh}=hub.channels;
  const [thread,focus]=useState(0),[filter,search]=useState("");
  const [newName,updateName]=useState("");
  const privateGroup="group" in row;
  const now=useGroupClock(true);
  const [selected,select]=useState(visit?.channel??1),[peerKey,choose]=useState("");
  const [choice,chooseMesh]=useState<boolean>();
  const [liveChoice,changeLive]=useState<boolean>();
  const [chosen,setRole]=useState<Role>(),[min,limit]=useState<Channel["min"]>("reader");
  const [name,rename]=useState("");
  // Черновики живут только в открытой комнате. Каждая правка создаёт
  // новую версию, даже когда пользователь набрал тот же текст повторно.
  const [drafts,setDrafts]=useState(()=>new Map<string,Draft>());
  const [pending,stage]=useState<Prepared>(),[busy,wait]=useState(false);
  const [studioNotice,showNotice]=useState(false);
  const [message,tell]=useState(""),[failure,fail]=useState(""),[sent,confirm]=useState(false);
  const destination=useRef<HTMLDivElement>(null);
  const sendButton=useRef<HTMLButtonElement>(null);
  const loaded=!!state;
  useLayoutEffect(()=>{
    if(!loaded||!visit)return;
    // A quick return from Travel may reuse the room during its exit transition.
    select(visit.channel);
    const frame=requestAnimationFrame(()=>destination.current?.scrollIntoView({block:"start"}));
    return ()=>cancelAnimationFrame(frame);
  },[loaded,visit]);
  if(!state)return error?<p role="alert">Не удалось открыть сохранённые каналы.</p>:null;
  const room=hosted(state,tag),admin=row.mine&&owner.primary;
  const letter=receivedBoard(state,row);
  const board=letter?.packet.kind==="board"?letter.packet:undefined;
  const marks=accountService.getSnapshot().reputation?.[profile]??[];
  const peers=owner.contacts.filter(c=>!marks.some(m=>m.id===c.id&&m.mark==="blocked")).flatMap(c=>
    c.devices.filter(d=>!d.revoked).map(d=>({id:c.id,device:d.id,key:c.id+":"+d.id,label:c.callsign+" · "+d.label+" · "+d.id.slice(0,8)})));
  const preview=board?.group&&letter?previewGroup(state,board,letter,peers,now):undefined;
  const feed=admin?room:preview?.feed??board;
  if(!feed||board?.role==="removed")return <div className="cr-note" data-room-access={board?.role??"waiting"}>
    <LockKeyhole size={17}/>{row.mine?"Управление каналами доступно на основном устройстве.":board?
      "Владелец закрыл доступ к каналам. Подписка на страницу сохранена.":
      "Вы подписаны на страницу. Каналы появятся по личному приглашению владельца."}
  </div>;
  const channel=feed.channels.find(c=>c.id===selected)??feed.channels[0];
  const topic=feed.forum?.topics.find(t=>t.id===thread&&t.channel===channel?.id);
  const tid=topic?.id??0;
  const draftKey=JSON.stringify([hub.scope,row.id,board?.epoch,channel?.id,tid]);
  const draft=drafts.get(draftKey);
  const text=draft?.value??"";
  function write(value:string){
    setDrafts(previous=>{
      const next=new Map(previous);
      if(value)next.set(draftKey,{value});else next.delete(draftKey);
      return next;
    });
  }
  function sentDraft(version:Draft|undefined){
    if(!version)return;
    setDrafts(previous=>{
      if(previous.get(draftKey)!==version)return previous;
      const next=new Map(previous);
      next.delete(draftKey);
      return next;
    });
  }
  const matches=(p:{topic?:number;text:string;author:string})=>(p.topic??0)===tid&&
    (p.author+" "+p.text).toLowerCase().includes(filter.trim().toLowerCase());
  const patrol=board?.portal?.duty&&letter?dutyPreview(state,board,letter,now):undefined;
  const posts=feed.posts.filter(p=>p.channel===channel?.id&&!patrol?.hidden.has(p.id)&&matches(p));
  const target=peers.find(x=>x.key===peerKey)??(!peerKey?peers[0]:undefined);
  const peer:Peer|undefined=admin?(target&&{id:target.id,device:target.device}):letter&&{id:letter.id,device:letter.device};
  const grant=peer&&room.members.find(m=>samePeer(m,peer));
  const role=chosen??grant?.role??"reader";
  const live=role!=="removed"&&(privateGroup||(liveChoice??(grant?.chat!==undefined)));
  const mesh=live&&role!=="reader"&&(choice??!!grant?.mesh);
  const stream=peer&&streamFor(state,tag,peer,admin);
  const automatic=admin?room.members.filter(m=>m.chat!==undefined&&streamFor(state,tag,m,true)?.epoch===m.epoch).length:0;
  const chat=admin?automatic>0:board?.chat!==undefined;
  const allowedTo=(k:Ability)=>admin||(board?.access?allows(board.access,k,now):
    board?.role==="moderator"||board?.role==="writer"&&!(["topics","erase","manage"] as string[]).includes(k));
  const hold=board&&letter?offlineUntil(state,board,letter,board.epoch,now):0;
  const layout=admin?room.server:board?.portal;
  const route=board?.portal?.routes.find(x=>x.channel===channel?.id);
  const canWrite=hold<=now&&allowedTo("post")&&(!board?.portal||portalWrite(board,channel?.id,false,now)),connectable=board&&canConnect(board);
  const paused=Math.max(board?.access?.until??0,board?.portal?.until??0,hold)>now;
  const waiting=stream?.pending.filter(e=>e.channel===channel?.id&&currentEntry(e,now))??[];
  const links=peer&&board&&stream?(board.links??[]).flatMap(l=>{
    const contact=peers.find(x=>samePeer(x,l));
    return contact?[{contact,link:l,k:keeperFor(state,tag,peer,l)}]:[];
  }):[];
  const direct=links.flatMap(({contact,k,link})=>(patrol?.until.get(link.epoch)??0)>now?[]:k?.saved.filter(e=>!e.srv&&!e.move&&!e.control&&e.channel===channel?.id)
    .map(e=>({...e,subject:link.epoch,key:contact.key+e.id,author:owner.contacts.find(c=>c.id===contact.id)!.callsign}))??[]);
  const recent=[...direct,...waiting.filter(e=>!e.srv&&!e.move&&!e.control).map(e=>({...e,key:"w"+e.id,author:owner.callsign}))].filter(matches).sort((a,b)=>a.id-b.id);
  const active=links.filter(x=>x.k?.seen&&x.link.channels.includes(channel?.id)).length;
  const remote=status?.peers.find(p=>p.issuer===peer?.id&&p.device===peer.device&&p.cards&&p.state==="paired");
  const job=remote?.roomJobs?.find(j=>j.tag===tag);
  const requests=state.inbox.filter(l=>l.packet.kind==="proposal"&&allowed(room,l,l.packet)&&peers.some(p=>samePeer(p,l)));
  function reset(){
    stage(undefined);fail("");tell("");confirm(false);showNotice(false);
  }
  async function perform(task:()=>Promise<void>){
    wait(true);fail("");
    try{await task();}catch(e){fail(e instanceof Error&&e.message?e.message:"Не удалось сохранить изменение.");}
    finally{wait(false);}
  }
  function edit(edit:Edit,done?:()=>void){
    reset();showNotice(edit.op==="server");
    void perform(async()=>{
      const result=await accountService.rooms(profile,owner.id,{op:"edit",tag,edit});
      const pending=hosted(result.state,tag).council?.pending;
      if(pending&&pending.motion.id!==room.council?.pending?.motion.id){
        tell("Предложение вынесено на голосование. Откройте «Совет группы» и передайте его администраторам.");return;
      }
      if(edit.op==="server")done?.();
      if(edit.op==="channel"){rename("");switchChannel(hosted(result.state,tag).seq);}
      if(edit.op==="rename")updateName("");
      if(edit.op==="post")sentDraft(draft);
      if(edit.op==="decide"&&edit.decision.kind==="admit"){
        tell(edit.decision.accept?"Заявка одобрена. Выберите участника и отправьте ему первую версию каналов.":"Заявка отклонена. Ссылка больше не действует.");
      }else if(edit.op==="grant"){
        setRole(undefined);changeLive(undefined);chooseMesh(undefined);
        tell(!peers.some(x=>samePeer(x,edit.peer))?"Доступ отозван локально. Устройство недоступно для уведомления.":"Роль сохранена. Подготовьте и отправьте "+(edit.role==="removed"?"отзыв.":"приглашение."));
      }else if(edit.op==="server"){
        tell(automatic?"Сохранено. Участники с автодоставкой получат обновление при подключении.":room.members.some(m=>m.role!=="removed")?"Сохранено. Передайте участникам обновлённые каналы.":"Сохранено на вашем устройстве.");
      }else if(!automatic)tell("Сохранено у вас. Чтобы обновить каналы у участника, передайте ему новую версию.");
    });
  }
  function switchChannel(id:number){
    reset();select(id);focus(0);search("");updateName("");
  }
  async function move(move:Move){
    if(!channel||busy)return false;
    reset();wait(true);
    try{
      if(admin){
        const {state:updated}=await accountService.rooms(profile,owner.id,{op:"edit",tag,edit:{op:"forum",channel:channel.id,move}});
        if(move.kind==="topic"&&!move.id){focus(hosted(updated,tag).seq);}
        if(!automatic)tell("Сохранено. Передайте обновлённую версию участникам без автодоставки.");
      }else if(peer&&stream){
        await accountService.rooms(profile,owner.id,{op:"say",tag,peer,channel:channel.id,text:"",move});
        tell("Действие поставлено в очередь. Результат появится после подтверждения владельцем.");
      }else return false;
      return true;
    }catch(e){fail(e instanceof Error?e.message:"Не удалось сохранить.");return false;}
    finally{wait(false);}
  }
  const actions=stream?.pending.flatMap(e=>e.control?[e.control.id]:[])??[];
  function sendServer(dest:number,srv:ServerRequest,done?:()=>void){
    if(!peer||!board?.portal||!stream||busy||admin||paused)return;
    reset();showNotice(true);
    void perform(async()=>{
      await accountService.rooms(profile,owner.id,{op:"say",tag,peer,channel:dest,text:"",srv});
      done?.();
      tell("Действие в очереди. Ждём подтверждения владельца.");
    });
  }
  function submitControl(control:Control){
    if(!peer||!channel||!board||!stream||busy||admin)return;
    const dest=control.kind==="admit"||control.kind==="review"?1:channel.id;
    reset();
    void perform(async()=>{
      await accountService.rooms(profile,owner.id,{op:"say",tag,peer,channel:dest,text:"",control});
      tell("Действие в очереди. Ждём подтверждения владельца.");
    });
  }
  function post(){
    if(busy||!text.trim()||!channel||topic?.closed)return;
    if(admin){edit({op:"post",channel:channel.id,text,topic:tid});return;}
    if(!chat){prepare();return;}
    if(!peer||!stream)return;
    reset();
    void perform(async()=>{
      await accountService.rooms(profile,owner.id,{op:"say",tag,peer,channel:channel.id,text,topic:tid});
      sentDraft(draft);
    });
  }
  function prepare(remove=0,connect=false){
    if(!peer)return;
    reset();
    void perform(async()=>{
      const reply=admin||connect?undefined:{channel:channel.id,text:remove?"":text,remove};
      const {prepared}=await accountService.rooms(profile,owner.id,{op:"prepare",tag,peer,reply,connect});
      if(connect)requestAnimationFrame(()=>sendButton.current?.focus());
      stage(prepared&&reply&&!remove?{...prepared,replyDraft:draft}:prepared);
      tell(connect?"Вы разрешаете автоматически передавать свои сообщения владельцу "+(privateGroup?"группы.":"сервера."):admin?(grant?.role==="removed"?"Будет передано уведомление об исключении.":"Подготовлены каналы для роли «"+roles[grant!.role]+"»."):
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
        "Разрешить обмен с "+label+"? Собеседник сможет читать сообщения общих каналов. "+
        (privateGroup?"Он также сможет передать владельцу зашифрованную очередь, в том числе ваши голоса, даже если вы офлайн.":"Резерв открывает только исходное устройство."));
    });
  }
  function send(){
    if(!pending||!peer||(!pending.keeper&&!samePeer(peer,pending.peer)))return;
    void perform(async()=>{
      await pending.send();
      sentDraft(pending.replyDraft);
      stage(undefined);confirm(true);refresh();
      if(pending.keeper){tell(pending.end?"Хранение отключено.":"Обмен разрешён. Ждём подтверждения собеседника.");return;}
      tell((admin?grant?.chat!==undefined:chat)?"Автодоставка включена.":"В очереди на отправку через "+(profile==="fast"?"Yggdrasil.":"Tor."));
    });
  }
  const access=admin?"owner":board?.role;
  return <section className="cr-panel" data-room-access={access} aria-label={privateGroup?"Каналы группы":"Каналы сервера"}>
    <header><Hash size={20}/><h2>Каналы</h2><span>{admin?room.authority&&authorityGrant(room.authority).mode==="shift"?"Управляющий":"Владелец":board&&roles[board.role]}</span></header>
    {visit?.agenda&&<div ref={destination}/>}
    {!privateGroup&&<ServerStudio agenda={visit?.agenda?visit:undefined} room={room} board={board} owner={owner} selected={channel?.id??1}
      admin={admin} connected={!!stream&&!paused} now={now} busy={busy} visit={switchChannel}
      save={(change,done)=>edit({op:"server",version:room.seq,change},done)} send={sendServer}/>}
    {studioNotice&&failure&&<p role="alert">{failure}</p>}
    {studioNotice&&message&&<p role="status">{message}</p>}
    {board?.portal?.duty&&<p className="sv-note">{board.portal.duty.expires<=now?"Автономные разрешения истекли. Ждём обновления от владельца.":
      "Модерация без владельца доступна до "+new Date(board.portal.duty.expires).toLocaleString("ru-RU")+". При взаимном хранении вы можете получить решение модератора и доставить его владельцу."}</p>}
    {!!patrol?.hidden.size&&<p role="status">До сверки с владельцем скрыто записей · {patrol.hidden.size}</p>}
    {chat&&<div className="cr-live" data-room-live={admin?automatic:stream?"active":"invited"}>
      <span/>Групповой чат · {profile==="fast"?"Yggdrasil":"Tor"}
      <small>{admin?"Автодоставка · "+automatic:active?"Хранителей · "+active:stream?"Через владельца":connectable&&!paused?"Можно подключиться":"Только чтение"}</small>
    </div>}
    {admin&&privateGroup&&<ManagementPanel room={room} owner={owner} edit={edit} busy={busy}/>}
    {!admin&&board?.desk&&!paused&&board.expires!>now&&(stream?
      <AdminTools desk={{...board.desk,requests:board.desk.requests.filter(r=>r.expires>now)}} pending={actions} send={submitControl} busy={busy} erase={allowedTo("erase")}/>:
      <p>Вам выданы полномочия администратора. Подключитесь к чату, чтобы рассматривать обращения.</p>)}
    {!admin&&board?.desk&&board.expires!<=now&&<p role="status">Для управления группой обновите права у владельца.</p>}
    {!!board?.receipts?.length&&<div className="gc-admin"><details>
      <summary>Мои жалобы · {board.receipts.length}</summary>
      {board.receipts.slice().reverse().map(r=><p key={r.post}>№ {r.post} · {outcomes[r.state]}</p>)}
    </details></div>}
    {!admin&&peer&&!!stream?.unsent?.length&&<details>
      <summary>Права изменились · не отправлено {stream.unsent.length}</summary>
      <p>Проверьте канал и его аудиторию. Если сообщение всё ещё актуально, скопируйте его в поле ввода и отправьте заново.</p>
      {stream.unsent.map(e=><div key={e.id}>
        <strong>{board?.channels.find(c=>c.id===e.channel)?.name??"Закрытый канал"}</strong>
        <p>{e.srv?.type==="schedule"?e.srv.event.title:e.srv&&"reason" in e.srv?e.srv.reason:e.srv?"Действие на сервере":e.text}</p>
        <button className="an-text-action" disabled={busy} onClick={()=>void perform(async()=>{
          await accountService.rooms(profile,owner.id,{op:"forgetUnsent",tag,peer,id:e.id});
        })}>Убрать из неотправленных</button>
      </div>)}
    </details>}
    {paused&&<p role="status">Только чтение до {new Date(Math.max(board?.access?.until??0,board?.portal?.until??0,hold)).toLocaleString("ru-RU")}</p>}
    {board?.group&&!!board.links?.length&&(!board.expires||now>=board.expires)&&<p role="status">Автономный обмен приостановлен. Ждём обновления прав от владельца.</p>}
    {visit&&!visit.agenda&&<div ref={destination}/>}
    {channel&&watch&&!privateGroup&&<CinemaLobby key={channel.id} hub={hub} row={row} channel={channel} watch={watch}
      busy={busy} connected={!!stream&&!paused} now={now}
      connect={!admin&&chat&&connectable&&!stream&&!paused?()=>{
        if(!pending)prepare(0,true);
        sendButton.current?.focus();
      }:undefined}
      pending={waiting.flatMap(e=>e.srv&&"id" in e.srv?[e.srv.id]:[])}
      save={(change,done)=>edit({op:"server",version:room.seq,change},done)} send={sendServer}/>}
    <div className="cr-grid" data-single={feed.channels.length===1&&!layout?.categories.length}>
      <ChannelNav channels={feed.channels} channel={channel} config={layout} visit={switchChannel}/>
      <div className="cr-log">
        {channel&&<div className="gc-channel"><strong>#{channel.name}</strong> <small>· {layout?"Доступ по ролям":roles[channel.min]+" и выше"}</small></div>}
        {channel&&<>
          <WatchButton key={"watch"+channel.id} hub={hub} target={{id:row.person.id,tag,channel:channel.id}} feed={feed}/>
          <ForumBar key={draftKey} channel={channel.id} feed={feed} topic={tid} choose={id=>{focus(id);search("");reset();}}
            write={admin||!!stream&&!!connectable&&!paused} allow={allowedTo} disabled={busy} send={move}/>
          {!!preview?.count&&<small>До сверки с владельцем изменения участников показаны предварительно.</small>}
          {preview?.drafts.map(({actor,entry})=>{
            const m=entry.move;
            if(entry.channel!==channel.id||!m||!("topic" in m?m.topic===tid:tid===0))return null;
            if(m.kind!=="poll"&&m.kind!=="tasks"&&m.kind!=="topic")return null;
            return <section className="gc-card gc-preview" key={actor+":"+entry.id}>
              <small>{actor?owner.contacts.find(c=>c.id===actor)?.callsign:"Вы"} · Ожидает подтверждения</small>
              <strong>{m.kind==="topic"?"Тема · "+m.name:m.title}</strong>
              {m.kind!=="topic"&&<ul>{(m.kind==="tasks"?m.items:m.options).map(x=><li key={x}>{x}</li>)}</ul>}
            </section>;
          })}
          {board?.declined&&<p role="alert">Часть действий отклонена. Проверьте права, ограничения антиспама и актуальность записи.</p>}
          {waiting.some(e=>e.move||e.srv)&&<small>Ожидают подтверждения · {waiting.filter(e=>e.move||e.srv).length}</small>}
          <input type="search" className="gc-search" aria-label="Поиск в теме" placeholder="Поиск в теме" value={filter} onChange={e=>search(e.target.value)}/>
        </>}
        {!posts.length&&!recent.length&&<p>{filter?"Совпадений нет":channel?"В канале пока нет сообщений.":"Вам пока не открыли ни одного канала."}</p>}
        <Conversation key={channel?.id+":"+tid}>
        {posts.slice(-64).map(post=><article key={post.id} data-room-post>
          <strong dir="auto">{post.author}</strong><p dir="auto"><MessageSiteText text={post.text}/></p>
          {board&&stream&&"reportable" in post&&post.reportable&&!paused&&!admin&&
            <PostActions now={now} board={board} post={post} busy={busy} pending={actions.includes(post.id)} send={submitControl}/>}

          {!admin&&board?.portal&&stream&&!paused&&!("self" in post&&post.self)&&
            <ServerPost board={board} id={post.id} busy={busy} send={r=>sendServer(post.channel,r)}/>}
          {!admin&&board?.portal?.duty&&stream&&!paused&&"subject" in post&&post.subject&&
            <DutyActions board={board} channel={post.channel} id={post.id} subject={post.subject} now={now} busy={busy} send={r=>sendServer(post.channel,r)}/>}
          {(admin||!board?.portal&&allowedTo("erase")&&(!chat||!!stream))&&<button className="an-text-action" disabled={busy}
            onClick={()=>admin?edit({op:"erase",id:post.id}):chat?void move({kind:"erase",id:post.id}):prepare(post.id)}>{admin||chat?"Удалить":"Запросить удаление"}</button>}
        </article>)}
        {recent.map(e=>{
          const copies=links.filter(x=>x.k&&x.link.channels.includes(e.channel)&&x.k.ack>=e.id).length;
          return <article key={e.key} data-room-waiting={e.key.startsWith("w")||undefined}
            data-room-direct={!e.key.startsWith("w")||undefined}>
            <strong dir="auto">{e.author}</strong><p dir="auto"><MessageSiteText text={e.text}/></p>
            {board?.portal?.duty&&!paused&&"subject" in e&&typeof e.subject==="number"&&
              <DutyActions board={board} channel={e.channel} id={0} subject={e.subject} now={now} busy={busy} send={r=>sendServer(e.channel,r)}/>}
            <small>{!e.key.startsWith("w")?"Получено от участника":copies?"Копий у участников · "+copies:"Ждёт подтверждения владельца"}</small>
          </article>;
        })}
        </Conversation>
        {channel&&(admin||letter)&&<RoomFiles key={tag+channel.id} profile={profile} owner={owner} tag={tag} state={state}
          channel={channel.id} root={admin?{id:owner.id,device:owner.deviceId}:{id:letter!.id,device:letter!.device}}/>}
        {admin&&channel&&channel.id!==1&&!feed.posts.some(p=>p.channel===channel.id)&&!tid&&<button className="an-text-action" disabled={busy} onClick={()=>edit({op:"drop",channel:channel.id})}>Удалить пустой канал</button>}
        {!admin&&chat&&connectable&&!stream&&!pending&&<button className="cm-btn cm-primary" data-room-connect disabled={busy} onClick={()=>prepare(0,true)}>Подключиться к чату</button>}
        {route&&!paused&&(!route.post?<p>Для вашей роли канал доступен только для чтения.</p>:route.slow>0&&<p>
          {route.next>now?"Следующая запись через "+Math.ceil((route.next-now)/1000)+" с":"Интервал между записями · "+route.slow+" с"}</p>)}
        {channel&&canWrite&&!topic?.closed&&(!tid||admin||stream)&&(admin||!chat||stream)&&<form onSubmit={e=>{e.preventDefault();post();}}>
          <input data-room-text placeholder={topic?"Сообщение в "+topic.name:chat?"Сообщение в #"+channel.name:admin?"Написать в канал":"Предложить сообщение"} aria-label="Сообщение" maxLength={800}
            value={text} onChange={e=>{reset();write(e.target.value);}}/>
          <button className="cm-btn cm-primary" data-room-post-add disabled={!text.trim()||busy}>{chat?<><Send size={14}/>Отправить</>:admin?"Добавить":"Подготовить"}</button>
        </form>}
      </div>
    </div>
    {!!links.length&&<details className="cr-backup">
      <summary data-room-storage><ShieldCheck size={16}/> Переписка без владельца
        <small>{links.filter(x=>x.k?.seen).length} из {links.length}</small></summary>
      {links.some(l=>(l.k?.filter?.until??0)>now)&&<p role="status">Антиспам приостановил показ частых публикаций до сверки с владельцем.</p>}
      <p>Выберите проверенный контакт. После согласия обоих устройств сообщения общих каналов пойдут друг другу. Зашифрованные копии хранятся до подтверждения владельцем.</p>
      {privateGroup&&<p>После обновления прав можно ещё 48 часов обмениваться сообщениями, темами и задачами без владельца. Собеседник может переслать владельцу зашифрованную очередь. Он не увидит ваш выбор в опросах и сообщения недоступных ему каналов.</p>}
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
      {channel&&<details><summary>Переименовать канал</summary>
        <form onSubmit={e=>{e.preventDefault();edit({op:"rename",channel:channel.id,name:newName});}}>
          <input aria-label="Новое название канала" placeholder={channel.name} value={newName} maxLength={40} onChange={e=>updateName(e.target.value)}/>
          <button className="cm-btn" disabled={busy||!newName.trim()}>Сохранить</button>
        </form></details>}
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
      {!!room.members.length&&<div className="gc-members">{room.members.map(m=>{
        const found=peers.find(x=>samePeer(x,m));
        if(!found&&m.role!=="removed")return <button type="button" className="cm-btn" key={m.id} disabled={busy}
          onClick={()=>edit({op:"grant",peer:{id:m.id,device:m.device},role:"removed"})}>
          Отозвать доступ локально · {m.device.slice(0,8)}</button>;
        return <button type="button" className="cm-btn" key={m.id} disabled={busy||!found} aria-pressed={!!peer&&samePeer(peer,m)}
          onClick={()=>{reset();choose(found!.key);setRole(undefined);changeLive(undefined);chooseMesh(undefined);}}>
          <bdi>{owner.contacts.find(c=>c.id===m.id)?.callsign??"Недоступен"}</bdi>
          <small>{roles[m.role]}{streamFor(state,tag,m,true)?.epoch===m.epoch?" · Автодоставка":m.role!=="removed"&&room.group?" · Отправьте приглашение":""}</small>
        </button>;
      })}</div>}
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
        {peer&&<ParticipantSettings key={peer.id+peer.device+role+":"+grant?.epoch} profile={profile} room={room} owner={owner}
          peer={peer} role={role} edit={edit} busy={busy}/>}
        {!privateGroup&&room.passes?.some(t=>t.expires>now)&&<details className="gc-admin">
          <summary>Действующие ссылки</summary>
          {room.passes.filter(t=>t.expires>now).map(t=><div key={t.seq} className="gc-row">
            <bdi>{owner.contacts.find(c=>c.id===t.id)?.callsign} · {t.device.slice(0,8)} · {roles[t.role]}</bdi>
            <small>До {new Date(t.expires).toLocaleString("ru-RU")}</small>
            <button disabled={busy} onClick={()=>edit({op:"cancel",seq:t.seq})}>Отозвать ссылку</button>
          </div>)}
        </details>}
        {role!=="removed"&&!privateGroup&&<label className="cr-toggle"><input data-room-auto type="checkbox" checked={live} disabled={busy}
          onChange={e=>{reset();changeLive(e.target.checked);}}/>Групповой чат с автодоставкой</label>}
        {live&&role!=="reader"&&<label className="cr-toggle"><input data-room-mesh type="checkbox" checked={mesh} disabled={busy}
          onChange={e=>{reset();chooseMesh(e.target.checked);}}/>Разрешить взаимное хранение без владельца</label>}
        {mesh&&<p>Участники этой группы получат идентификаторы профиля и устройства друг друга. Для обмена нужны проверенные контакты и согласие с обеих сторон.</p>}
        <p data-room-granted={grant?.role}>{grant?"Действующая роль · "+roles[grant.role]:"Доступ ещё не выдан"}. {live?
          "После отправки приглашения новые сообщения передаются автоматически. Доступные действия определяются правами роли.":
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
        <button className="cm-btn cm-primary" disabled={busy} ref={sendButton} data-room-send onClick={send}><Send size={15}/>Отправить через {profile==="anon"?"Tor":"Yggdrasil"}</button>
        <button className="cm-btn" disabled={busy} onClick={reset}>Отмена</button>
      </>}
      {peer&&profile==="fast"&&window.altNetVoice?.air&&(!admin||grant&&grant.role!=="removed")&&
        <button className="cm-btn" onClick={()=>inviteToAir(peer.id)}><Mic size={16}/>Личный вызов в «Эфир»</button>}
    </div>
    {!studioNotice&&message&&<p role="status" data-room-sent={sent||undefined}>{message}</p>}
    {job&&!chat&&<p>{job.saved?"Устройство подтвердило получение последней отправки.":job.outdated?"Предыдущая отправка устарела.":"Ожидаем подтверждения последней отправки."}</p>}
    {pending&&profile==="anon"&&!remote&&<p>Для отправки включите обмен карточками с этим устройством через Tor.</p>}
    {!studioNotice&&failure&&<p role="alert">{failure}</p>}
  </section>;
}
