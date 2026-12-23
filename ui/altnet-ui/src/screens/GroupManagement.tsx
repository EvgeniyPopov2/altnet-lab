import {Delegate,OwnerTools} from "./GroupGovernance";
import {useState} from "react";
import {useGroupClock} from "../core/communities/useGroupClock";
import {BookOpenCheck,Clock3,Copy,Link2,ShieldCheck,X} from "lucide-react";
import {accountService,type Profile,type ProfileView,type RoomDispatch} from "../core/identity/accountService";
import {roles,samePeer,type Edit,type Hosted,type Peer} from "../core/communities/rooms";
import {abilities,auditTitles,ceilings,preset,linkPrefix,serverPrefix,type MemberRole,type Ticket} from "../core/communities/management";
import type {Communities} from "../core/communities/useCommunities";

type Management={room:Hosted;owner:ProfileView;edit:(edit:Edit)=>void;busy:boolean};
const time=(n:number)=>new Date(n).toLocaleString("ru-RU",{day:"2-digit",month:"short",hour:"2-digit",minute:"2-digit"});
const person=(owner:ProfileView,id:string)=>owner.id===id?owner.callsign:owner.contacts.find(c=>c.id===id)?.callsign??"Недоступен";
const stamp=(owner:ProfileView,id:string)=>person(owner,id)+" · "+id.slice(0,8);
const choices=Object.keys(ceilings) as MemberRole[];
function RuleEditor({room,role,edit,busy}:Management&{role:MemberRole}){
  const current=room.policy?.[role]?.allow??preset[role];
  const [rules,pick]=useState(current);
  return <form className="gc-edit" onSubmit={e=>{e.preventDefault();edit({op:"policy",role,allow:rules});}}>
    {ceilings[role].map(k=><label key={k} className="cr-toggle">
      <input type="checkbox" checked={rules.includes(k)} onChange={e=>pick(e.target.checked?[...rules,k]:rules.filter(x=>x!==k))}/>
      {abilities[k]}</label>)}
    <small>Новые правила действуют для всей роли. Участники получат обновление при связи. Действия со старой версией прав будут отклонены.</small>
    <div className="gc-row"><button className="cm-btn cm-primary" disabled={busy||current.length===rules.length&&current.every(k=>rules.includes(k))}>
      Сохранить права</button><button type="button" onClick={()=>pick(preset[role])}>По умолчанию</button></div>
  </form>;
}
export function ManagementPanel(props:Management){
  const {room,owner,busy,edit}=props;
  const [role,set]=useState<MemberRole>("writer"),[filter,search]=useState("");
  const now=useGroupClock(!!room.passes?.length);
  const links=room.passes?.filter(t=>!t.applied&&t.expires>now)??[];
  const history=room.log?.slice().reverse().map(l=>({l,title:[auditTitles[l.action],stamp(owner,l.actor),
    l.target&&"→ "+stamp(owner,l.target),l.role&&roles[l.role],l.until&&"до "+time(l.until),l.object?"№ "+l.object.toString(36).toUpperCase():undefined]
      .filter(Boolean).join(" · ")})).filter(({title})=>title.toLowerCase().includes(filter.toLowerCase()))??[];
  return <div className="gc-admin">
    <OwnerTools {...props}/>
    <details><summary><ShieldCheck size={16}/>Права ролей</summary>
      <div className="gc-row">{choices.map(r=><button type="button" key={r} aria-pressed={r===role} onClick={()=>set(r)}>{roles[r]}</button>)}</div>
      <RuleEditor key={role+":"+room.policy?.[role]?.revision} role={role} {...props}/>
    </details>
    <details><summary><BookOpenCheck size={16}/>Журнал модерации · {room.log?.length??0}</summary>
      <p>Последние 200 действий на основном устройстве. Тексты сообщений и выбор участников в опросах не записываются.</p>
      <input type="search" aria-label="Поиск по журналу" placeholder="Действие или позывной" value={filter} onChange={e=>search(e.target.value)}/>
      <ol className="gc-history">{history.map(({l,title},i)=><li key={l.at+"-"+i}><time dateTime={new Date(l.at).toISOString()}>{time(l.at)}</time>
        <bdi>{title}</bdi></li>)}</ol>
      {!history.length&&<p>Записей нет</p>}
    </details>
    <details><summary><Link2 size={16}/>Действующие ссылки · {links.length}</summary>
      {!links.length&&<p>Выберите устройство в блоке «Доступ по приглашению» и создайте персональную ссылку.</p>}
      {links.map(t=><div className="gc-row" key={t.seq}>
        <bdi>{stamp(owner,t.id)} · {roles[t.role]}</bdi><small>До {time(t.expires)}</small>
        <button disabled={busy} onClick={()=>edit({op:"cancel",seq:t.seq})}>Отозвать ссылку</button>
      </div>)}
    </details>
  </div>;
}
export function ParticipantSettings({room,owner,profile,edit,peer,role,busy}:Management&{peer:Peer;role:keyof typeof roles;profile:Profile}){
  const grant=room.members.find(m=>samePeer(m,peer)),until=grant?.pause?.until??0;
  const now=useGroupClock(true);
  const [review,requireReview]=useState(!!room.group);
  const [duration,pick]=useState(60),[lifetime,limit]=useState(1440),[saving,wait]=useState(false);
  const [issued,issue]=useState<{seq:number;link:string}>(),[note,report]=useState("");
  const active=room.passes?.find(p=>samePeer(p,peer)&&p.seq===issued?.seq&&p.expires>now);
  async function create(){
    if(role==="removed")return;
    wait(true);report("");
    try{
      const {state,link}=await accountService.rooms(profile,owner.id,{op:"issueLink",tag:room.tag,peer,role,review:review?true:undefined,minutes:lifetime});
      const pass=state.hosted.find(h=>h.tag===room.tag)?.passes?.find(t=>samePeer(t,peer));
      if(!link||!pass)throw Error();
      issue({seq:pass.seq,link});
    }catch{report("Ссылка не создана. Проверьте устройство, действующий доступ и лимит в 32 ссылки.");}
    finally{wait(false);}
  }
  if(!room.group&&(grant&&grant.role!=="removed"||role==="moderator"))return null;
  if(grant&&grant.role!=="removed")return <div className="gc-admin">
    {grant.role==="moderator"&&<Delegate key={grant.office?.revision??0} current={grant.office?.allow??[]} peer={peer} busy={busy} edit={edit}/>}
    <details><summary><Clock3 size={16}/>{until>now?"Запись ограничена до "+time(until):"Временно ограничить участника"}</summary>
      <p>Чтение сохранится. Сообщения, голоса и действия участника будут отклоняться. Ранее выданные автономные разрешения у других устройств действуют до обновления или истечения срока.</p>
      <div className="gc-row">
        <select aria-label="Длительность ограничения" value={duration} onChange={e=>pick(+e.target.value)}>
          <option value={5}>5 минут</option><option value={60}>1 час</option><option value={1440}>Сутки</option>
          <option value={10080}>Неделя</option><option value={43200}>30 дней</option>
        </select>
        <button disabled={busy} onClick={()=>edit({op:"pause",peer,minutes:duration})}>Ограничить запись</button>
        {until>now&&<button disabled={busy} onClick={()=>edit({op:"pause",peer,minutes:0})}>Снять ограничение</button>}
      </div>
    </details>
  </div>;
  if(role==="removed")return null;
  return <div className="gc-admin">
    <details><summary><Link2 size={16}/>Персональная ссылка</summary>
      <p>Только для выбранного устройства. Новая ссылка заменит прежнюю. В ней нет истории. После получения заявки отправьте участнику первую версию каналов.</p>
      {room.group&&<label className="cr-toggle"><input type="checkbox" checked={review} onChange={e=>{requireReview(e.target.checked);issue(undefined);}}/>Нужно одобрение заявки</label>}
      <small>{review?"Заявку рассмотрит владелец или уполномоченный администратор. Назначение модератора подтверждает только владелец.":"После проверки ссылки роль будет выдана автоматически."}</small>
      <div className="gc-row">
        <select aria-label="Срок ссылки" value={lifetime} onChange={e=>limit(+e.target.value)}>
          <option value={15}>15 минут</option><option value={60}>1 час</option><option value={1440}>Сутки</option><option value={10080}>Неделя</option></select>
        <button disabled={busy||saving} onClick={()=>void create()}>Создать ссылку</button>
      </div>
      {active&&issued&&<>
        <small>{roles[active.role]} · № {active.seq.toString(36).toUpperCase()} · до {time(active.expires)}</small>
        <input readOnly aria-label={room.group?"Ссылка группы":"Ссылка сервера"} value={issued.link} onFocus={e=>e.target.select()}/>
        <div className="gc-row"><button onClick={async()=>{
          try{await navigator.clipboard.writeText(issued.link);report("Скопировано");}
          catch{report("Выделите ссылку для копирования вручную.");}
        }}><Copy size={14}/>Копировать ссылку</button>
          <button onClick={()=>issue(undefined)}>Скрыть</button></div>
      </>}
      {note&&<small role="status">{note}</small>}
    </details>
  </div>;
}
export function JoinLink({hub,server=false}:{hub:Communities;server?:boolean}){
  const {owner,profile}=hub;
  const [open,show]=useState(false),[link,fill]=useState(""),[key,select]=useState("");
  const [ready,set]=useState<{send:RoomDispatch;ticket:Ticket}>(),[busy,wait]=useState(false),[status,tell]=useState("");
  if(!owner)return null;
  const blocked=accountService.getSnapshot().reputation?.[profile]??[];
  const peers=owner.contacts.filter(c=>!blocked.some(m=>m.id===c.id&&m.mark==="blocked")).flatMap(c=>c.devices
    .filter(d=>!d.revoked).map(d=>({key:c.id+d.id,id:c.id,device:d.id,name:c.callsign+" · "+d.id.slice(0,8)})));
  const target=peers.find(x=>x.key===(key||peers[0]?.key));
  function reset(){tell("");set(undefined);}
  async function submit(){
    if(!owner||!target||busy)return;
    wait(true);tell("");
    try{
      if(ready){
        await ready.send.send();fill("");set(undefined);
        tell(ready.ticket.review?"Заявка отправлена на рассмотрение. После одобрения дождитесь приглашения владельца.":"Вход поставлен в очередь. Дождитесь приглашения владельца.");
      }else{
        if(!link.trim().startsWith(server?serverPrefix:linkPrefix))throw Error();
        const {ticket,prepared}=await accountService.rooms(profile,owner.id,{op:"useLink",peer:{id:target.id,device:target.device},link:link.trim()});
        if(ticket&&prepared)set({ticket,send:prepared});
      }
    }catch{set(undefined);tell("Проверьте ссылку, устройство владельца, выбранный профиль и доступность защищённого маршрута.");}
    finally{wait(false);}
  }
  return <section className="gc-join">
    <button className="an-text-action" aria-expanded={open} onClick={()=>{reset();fill("");show(!open);}}>
      {open?<X size={14}/>:<Link2 size={14}/>} {open?"Закрыть":server?"На сервер по ссылке":"Войти по ссылке"}</button>
    {open&&<form onSubmit={e=>{e.preventDefault();void submit();}}>
      {!peers.length?<small>Сначала добавьте проверенный контакт владельца.</small>:<>
        <select aria-label="Устройство владельца" disabled={busy} value={target?.key??""} onChange={e=>{select(e.target.value);reset();}}>
          {peers.map(p=><option key={p.key} value={p.key}>{p.name}</option>)}</select>
        <input aria-label="Вставьте ссылку" maxLength={4700} placeholder={(server?serverPrefix:linkPrefix)+"…"} value={link} spellCheck={false}
          autoComplete="off" disabled={busy} onChange={e=>{fill(e.target.value);reset();}}/>
        {ready?.ticket.review&&<small>Вход после одобрения. Уполномоченные администраторы увидят ваш позывной и запрошенную роль.</small>}
        {server&&<small>Выберите устройство автора подписанной карточки сервера. Ссылка действует только для вашего профиля и устройства. Доступ подтверждает устройство владельца.</small>}
      {ready&&<strong><bdi>{ready.ticket.name}</bdi> · {roles[ready.ticket.role]} · № {ready.ticket.seq.toString(36).toUpperCase()} · до {time(ready.ticket.expires)}</strong>}
        <button className="cm-btn" disabled={busy||!target||!link.trim()}>{ready?"Запросить вход":"Проверить ссылку"}</button>
      </>}
      {status&&<small role="status">{status}</small>}
    </form>}
  </section>;
}
