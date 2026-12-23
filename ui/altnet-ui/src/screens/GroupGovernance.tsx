import {useState} from "react";
import {Flag,ShieldCheck,UserRoundCheck,ShieldAlert} from "lucide-react";
import {powers,requests,reports,reasons,outcomes,type Reason,type Control,type Decision,type Desk,type Power} from "../core/communities/governance";
import {roles,type Peer,type Hosted,type Board,type Edit} from "../core/communities/rooms";
import type {ProfileView} from "../core/identity/accountService";

type Settings={room:Hosted;busy:boolean;edit:(e:Edit)=>void};
type Queue={data:Omit<Desk,"revision">;pending:number[];erase:boolean;disabled:boolean;decide:(d:Decision)=>void};
const date=(n:number)=>new Date(n).toLocaleString("ru-RU",{day:"2-digit",month:"short",hour:"2-digit",minute:"2-digit"});
function ReviewQueue({data,pending,disabled,erase,decide}:Queue){
  const desk=data.allow;
  return <>
    {desk.includes("admit")&&<details data-gc-applications>
      <summary><UserRoundCheck size={16}/>Заявки на вступление · {data.requests.length}</summary>
      {!data.requests.length?<p>Нет заявок. При создании ссылки оставьте включённым одобрение входа.</p>:
        <p>Сверьте номер заявки. После одобрения владелец отправит участнику каналы.</p>}
      {data.requests.map(r=><div key={r.id} className="gc-case">
        <div><bdi>{r.name}</bdi><small>{roles[r.role]} · № {r.id.toString(36).toUpperCase()} · до {date(r.expires)}</small></div>
        {pending.includes(r.id)?<small>Ожидает подтверждения</small>:<div className="gc-row">
          <button disabled={disabled} className="cm-btn cm-primary" onClick={()=>decide({kind:"admit",id:r.id,accept:true})}>Одобрить</button>
          <button disabled={disabled} onClick={()=>decide({kind:"admit",id:r.id,accept:false})}>Отклонить</button>
        </div>}
      </div>)}
    </details>}
    {desk.includes("review")&&<details data-gc-reports>
      <summary><Flag size={16}/>Жалобы · {data.reports.length}</summary>
      {!data.reports.length?<p>Новых жалоб нет</p>:<p>Показаны фрагменты сообщений. Решение об удалении затронет всю группу.</p>}
      {data.reports.map(r=><div key={r.id} className="gc-case">
        <div><strong>{reasons[r.reason]}</strong><small>№ {r.post} · <bdi>{r.author}</bdi></small>
          <bdi>{r.excerpt}</bdi></div>
        {pending.includes(r.id)?<small>Ожидает подтверждения</small>:<div className="gc-row">
          {erase&&<button disabled={disabled} onClick={()=>decide({kind:"review",id:r.id,result:"erase"})}>Удалить сообщение</button>}
          <button disabled={disabled} onClick={()=>decide({kind:"review",id:r.id,result:"dismiss"})}>Отклонить жалобу</button>
        </div>}
      </div>)}
    </details>}
  </>;
}

export function OwnerTools({room,busy,edit,owner}:{owner:ProfileView}&Settings){
  const admins=room.members.filter(m=>m.office);
  return <>
    <ReviewQueue disabled={busy} pending={[]} erase decide={decision=>edit({op:"decide",decision})}
      data={{allow:["admit","review"],requests:requests(room,true),reports:reports(room,true)}}/>
    <details data-gc-admins><summary><ShieldCheck size={16}/>Администраторы · {admins.length}</summary>
      <p>В «Доступе по приглашению» назначьте модератора, затем выберите его дополнительные полномочия.</p>
      {admins.map(m=><div className="gc-case" key={m.id}>
        <div><bdi>{owner.contacts.find(c=>c.id===m.id)?.callsign??"Участник"} · {m.device.slice(0,8)}</bdi>
          <small>{m.office!.allow.map(k=>powers[k]).join(" · ")}</small></div>
        <button disabled={busy} onClick={()=>edit({op:"delegate",peer:{id:m.id,device:m.device},allow:[]})}>Отозвать полномочия</button>
      </div>)}
    </details>
    <details><summary><ShieldAlert size={16}/>Антиспам · {room.strict?"строгий":"обычный"}</summary>
      <p>При превышении лимита запись приостановится на 5 минут. Повторы считаются в канале, скорость — во всей группе, включая доставку из очереди.</p>
      <div className="gc-modes">{[false,true].map(strict=><button type="button" key={String(strict)} disabled={busy}
        aria-pressed={!!room.strict===strict} onClick={()=>{if(!!room.strict!==strict)edit({op:"guard",strict});}}>
        {strict?"Строгий":"Обычный"}<small>До {strict?10:20} публикаций за 10 секунд</small>
        <small>{strict?"Без повторов":"Один повтор"} за 30 секунд</small>
      </button>)}</div>
    </details>
  </>;
}
export function Delegate({peer,current,edit,busy}:{peer:Peer;current:Power[]}&Pick<Settings,"edit"|"busy">){
  const [picked,set]=useState(current);
  return <details>
    <summary><ShieldCheck size={16}/>Полномочия администратора</summary>
    <p>Можно совмещать полномочия. Назначения и изменения правил предлагает владелец. Если создан совет, нужны два одобрения.</p>
    <div className="gc-edit">{(Object.keys(powers) as Power[]).map(k=><label key={k} className="cr-toggle">
      <input type="checkbox" checked={picked.includes(k)} onChange={e=>set(e.target.checked?[...picked,k]:picked.filter(x=>x!==k))}/>{powers[k]}
    </label>)}
    <button className="cm-btn cm-primary" disabled={busy||picked.length===current.length&&current.every(k=>picked.includes(k))}
      onClick={()=>edit({op:"delegate",peer,allow:picked})}>Сохранить полномочия</button></div>
  </details>;
}
export function AdminTools({desk,send,busy,pending,erase}:{desk:Desk;send:(c:Control)=>void;busy:boolean;pending:number[];erase:boolean}){
  return <section className="gc-desk">
    <strong><ShieldCheck size={16}/> Администратор</strong>
    <small>{desk.allow.map(k=>powers[k]).join(" · ")}. Ограничения записи передаются и при автономном обмене. Итог сверит управляющий. За раз показано до шести обращений каждого вида.</small>
    <div className="gc-admin">
      <ReviewQueue data={desk} decide={d=>send({...d,revision:desk.revision})} disabled={busy} pending={pending} erase={erase}/>
    </div>
  </section>;
}
export function PostActions({post,board,pending,busy,send,now}:{
  now:number;post:Board["posts"][number];board:Board;pending:boolean;busy:boolean;send:(c:Control)=>void;
}){
  const [reason,select]=useState<Reason>("spam"),[minutes,duration]=useState(60);
  const receipt=board.receipts?.find(r=>r.post===post.id);
  if(pending)return <small>Действие в очереди</small>;
  return <div className="gc-post-tools">
    {receipt?<small>Жалоба · {outcomes[receipt.state]}</small>:<details>
      <summary><Flag size={14}/> Пожаловаться</summary>
      <small>Владелец увидит, кто пожаловался. Администраторам доступны причина и фрагмент сообщения.</small>
      <div className="gc-row"><select aria-label="Причина жалобы" value={reason} onChange={e=>select(e.target.value as Reason)}>
        {Object.entries(reasons).map(([k,v])=><option key={k} value={k}>{v}</option>)}
      </select>
      <button disabled={busy} onClick={()=>send({kind:"report",id:post.id,reason})}>Отправить жалобу</button></div>
    </details>}
    {post.restrictable&&board.expires!>now&&board.desk?.allow.includes("restrict")&&<details>
      <summary>Ограничить автора</summary>
      <div className="gc-row"><select aria-label="Срок ограничения автора" value={minutes} onChange={e=>duration(Number(e.target.value))}>
        <option value={5}>5 минут</option><option value={60}>1 час</option><option value={1440}>Сутки</option></select>
        <button disabled={busy} onClick={()=>send({kind:"restrict",id:post.id,minutes,revision:board.desk!.revision})}>Ограничить запись</button></div>
    </details>}
  </div>;
}
