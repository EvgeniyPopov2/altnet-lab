import {grant as authorityGrant} from "../core/communities/succession";
import {GroupCouncil} from "./GroupCouncil";
import {GroupSuccession,RestoreGroup} from "./GroupSuccession";
import {JoinLink} from "./GroupManagement";
import {useState} from "react";
import {LockKeyhole,Plus,UsersRound,Settings2,LogOut} from "lucide-react";
import {accountService,type RoomDispatch} from "../core/identity/accountService";
import {newTag} from "../core/communities/directory";
import {icons,type Group} from "../core/communities/forum";
import type {Communities} from "../core/communities/useCommunities";
import {boardFrom,hosted,roles} from "../core/communities/rooms";
import {eventRows,roomKey} from "../core/communities/alerts";
import type {GroupRow} from "../core/communities/groups";
import RoomChannels from "./RoomChannels";
import {IconChoice} from "./GroupForum";
import "./groupChats.css";

type Common={hub:Communities;open:(id:string)=>void};
export function GroupRail({hub,rows,open,selection,query}:Common&{rows:GroupRow[];selection?:string;query:string}){
  const state=hub.channels.state;
  if(!state||!hub.owner)return null;
  return <section className="gc-rail" aria-label="Групповые чаты">
    <div><UsersRound size={16}/>Группы {hub.owner.primary&&<button type="button" aria-label="Создать группу" onClick={()=>open("new")}><Plus size={18}/></button>}</div>
    <JoinLink hub={hub} key={hub.scope}/>
    <RestoreGroup hub={hub} open={open} key={"restore"+hub.scope}/>
    {rows.filter(r=>r.name.toLowerCase().includes(query.trim().toLowerCase())).map(r=>{
      const feed=r.mine?hosted(state,r.tag):boardFrom(state,r.tag,{id:r.person.id,device:r.device});
      const unread=feed?.channels.reduce((n,c)=>{
        const seen=state.watches?.find(w=>roomKey(w)===r.id+":"+c.id)?.seen??0;
        return n+eventRows(feed,c.id).filter(e=>e.seq>seen).length;
      },0);
      return <button type="button" data-group-row key={r.id} aria-pressed={selection===r.id} onClick={()=>open(r.id)}>
        <span className="gc-icon">{icons[r.group.icon]}</span>
        <span><bdi>{r.name}</bdi><small>{!r.joined?"Приглашение":r.mine?(feed&&"outgoing" in feed&&feed.outgoing?"Передана":feed?.authority&&authorityGrant(feed.authority).mode==="shift"?"Управляю временно":"Моя группа"):r.person.callsign}</small></span>
        {r.joined&&!!unread&&<b>{unread}</b>}
      </button>;
    })}
  </section>;
}
function Details({group,save,busy}:{group?:Group;save:(g:Group)=>void;busy:boolean}){
  const [name,rename]=useState(group?.name??""),[about,describe]=useState(group?.about??""),[icon,pick]=useState(group?.icon??0);
  return <form className="gc-edit" onSubmit={e=>{e.preventDefault();save({name:name.trim(),about:about.trim(),icon});}}>
    <label>Название<input required maxLength={35} value={name} onChange={e=>rename(e.target.value)} placeholder="Например, Киноклуб"/></label>
    <IconChoice value={icon} onChange={pick}/>
    <label>Описание<input maxLength={160} value={about} onChange={e=>describe(e.target.value)} placeholder="О чём эта группа"/></label>
    <button disabled={busy||!name.trim()} className="cm-btn cm-primary">{group?"Сохранить группу":"Создать закрытую группу"}</button>
  </form>;
}
export function GroupChat({hub,row,open,creating}:Common&{row?:GroupRow;creating:boolean}){
  const [busy,wait]=useState(false),[error,fail]=useState(""),[edit,show]=useState(false),[sure,confirm]=useState(false);
  const [quit,ready]=useState<RoomDispatch>();
  const {owner,profile}=hub,state=hub.channels.state;
  if(!owner||!state)return <p role="status">Открываем группы…</p>;
  const id=owner.id;
  const peer=row&&{id:row.person.id,device:row.device};
  const board=row&&peer&&!row.mine?boardFrom(state,row.tag,peer):undefined;
  const frozen=row?.mine&&!!hosted(state,row.tag).outgoing;
  const proof=row?.mine?hosted(state,row.tag).authority:board?.authority;
  const acting=proof&&authorityGrant(proof).mode==="shift";
  const count=row?.mine?hosted(state,row.tag).members.filter(m=>m.role!=="removed").length:0;
  async function run(task:()=>Promise<void>){
    wait(true);fail("");
    try{await task();}catch(e){fail(e instanceof Error?e.message:"Не удалось сохранить.");ready(undefined);}
    finally{wait(false);}
  }
  function save(group:Group){
    const tag=row?.tag??newTag();
    void run(async()=>{
      await accountService.rooms(profile,id,{op:"edit",tag,edit:{op:"group",group,create:!row}});
      show(false);open(id+":"+tag);
    });
  }
  function join(accept:boolean){
    if(row&&peer&&board)void run(async()=>{
      await accountService.rooms(profile,id,{op:"joinGroup",peer,epoch:board.epoch,tag:row.tag,accept});
      if(!accept)open("");
    });
  }
  return <section className="an-explore gc-page" data-group-chat>
    {creating&&owner.primary?<div className="cr-panel gc-new">
      <header><span className="gc-icon"><LockKeyhole size={21}/></span><h2>Новая группа</h2></header>
      <p>Только по приглашению. Название и описание не попадут в витрину. После создания выберите проверенные контакты и их устройства.</p>
      <Details save={save} busy={busy}/>
      <button className="an-text-action" onClick={()=>open("")}>Отмена</button>
    </div>:row?<><div className="gc-cover">
      <span className="gc-icon">{icons[row.group.icon]}</span>
      <div><small><LockKeyhole size={13}/> Закрытая группа · {profile==="fast"?"Yggdrasil":"Tor"}</small>
        <h1 dir="auto">{row.name}</h1>{row.group.about&&<p dir="auto">{row.group.about}</p>}
        <small>{row.mine?"Участников с доступом · "+(1+count):(acting?"Управляющий · ":"Владелец · ")+row.person.callsign+" · "+(board?roles[board.role]:"")}</small>
      </div>
      {row.mine?!frozen&&<button className="cm-btn" aria-expanded={edit} onClick={()=>show(!edit)}><Settings2 size={16}/>Группа</button>:
        row.joined&&<button className="cm-btn" onClick={()=>void run(async()=>{
          if(peer)ready((await accountService.rooms(profile,id,{op:"prepare",tag:row.tag,peer,quit:true})).prepared);
        })} disabled={busy}><LogOut size={15}/>Выйти</button>}
    </div>
    {!frozen&&!acting&&!board?.offer&&<GroupCouncil key={"council"+hub.scope+row.id} hub={hub} open={open} row={row}/>}
    <GroupSuccession key={hub.scope+row.id} hub={hub} open={open} row={row}/>
    {row.mine&&!frozen&&edit&&<div className="cr-panel"><Details group={row.group} save={save} busy={busy}/>
      {count?<small>Чтобы удалить группу, сначала отзовите доступ у участников.</small>:<>
        <button className="an-text-action gc-danger" disabled={busy} onClick={()=>{
          if(!sure){confirm(true);return;}
          void run(async()=>{await accountService.rooms(profile,id,{op:"edit",tag:row.tag,edit:{op:"disband"}});open("");});
        }}>{sure?"Удалить группу с историей на этом устройстве":"Удалить группу"}</button>
        {sure&&<button className="an-text-action" onClick={()=>confirm(false)}>Отмена</button>}</>}
    </div>}
    {quit&&<div className="cr-panel"><p>Уведомить владельца и покинуть группу? Неотправленные действия будут сброшены. Уже полученные участниками копии сохранятся.</p>
      <button className="cm-btn" disabled={busy} onClick={()=>void run(async()=>{await quit.send();open("");})}>Подтвердить выход</button>
      <button className="cm-btn" onClick={()=>ready(undefined)}>Отмена</button></div>}
    {!row.joined?<div className="cr-panel">
      <h2>Приглашение в группу</h2><p>Проверьте владельца по отпечатку. Приём приглашения открывает историю. Исходящая автодоставка включается отдельно.</p>
      <code>{row.person.fingerprint}</code><div className="cm-actions">
        <button className="cm-btn cm-primary" disabled={busy} onClick={()=>join(true)}>Принять приглашение</button>
        <button className="cm-btn" disabled={busy} onClick={()=>join(false)}>Отклонить</button>
      </div></div>:!frozen&&!board?.offer&&<RoomChannels key={hub.scope+row.id} hub={hub} owner={owner} row={row}/>}
    </>:<p>Группа недоступна или доступ отозван. <button className="cm-btn" onClick={()=>open("")}>К беседам</button></p>}
    {error&&<p role="alert">{error}</p>}
  </section>;
}
