import {archiveFile,replica} from "../core/communities/groupArchive";
import {download,read} from "./groupFiles";
import {FilePick} from "./GroupSuccession";
import {useState} from "react";
import {Check,ShieldCheck,Hourglass,UsersRound,KeyRound,SendHorizontal} from "lucide-react";
import {accountService,type RoomDispatch} from "../core/identity/accountService";
import {boardFrom,hosted,roles,type Peer} from "../core/communities/rooms";
import {abilities,lease} from "../core/communities/management";
import {powers} from "../core/communities/governance";
import {electionVotes,voteLife,voteOf,type CouncilAction,type Motion} from "../core/communities/council";
import {useGroupClock} from "../core/communities/useGroupClock";
import {icons} from "../core/communities/forum";
import type {GroupRow} from "../core/communities/groups";
import type {Communities} from "../core/communities/useCommunities";
const date=(n:number)=>new Date(n).toLocaleString("ru-RU",{day:"numeric",month:"long",hour:"2-digit",minute:"2-digit"});
function summary(m:Motion,name:(p:Peer)=>string,channel:(n:number)=>string){
  const a=m.edit;
  switch(a.op){
    case "guard":return a.strict?"Включить строгую защиту от спама":"Вернуть обычную защиту от спама";
    case "policy":return roles[a.role]+" · разрешить действия — "+(a.allow.map(k=>abilities[k]).join(", ")||"нет");
    case "delegate":return name(a.peer)+" · "+(a.allow.map(k=>powers[k]).join(", ")||"Отозвать полномочия");
    case "grant":return name(a.peer)+" · "+roles[a.role]+(a.mesh?" · взаимное хранение":"");
    case "drop":return "Удалить канал #"+channel(a.channel);
    case "group":return "Обновить группу · "+icons[a.group.icon]+" "+a.group.name+" · "+a.group.about;
    case "release":return "Распустить совет и вернуть единоличное управление владельцу";
  }
}
type Props={hub:Communities;row:GroupRow;open:(id:string)=>void};
export function GroupCouncil({hub,row,open}:Props){
  const [file,select]=useState<File>();
  const [picked,pick]=useState<string[]>([]),[busy,wait]=useState(false),[armed,arm]=useState("");
  const [draft,ready]=useState<{item:RoomDispatch;label:string;version:number}>(),[note,tell]=useState(""),[error,fail]=useState("");
  const {owner,profile}=hub,s=hub.channels.state,tag=row.tag,root={id:row.person.id,device:row.device};
  const b=s&&!row.mine?boardFrom(s,tag,root):undefined,seat=b?.council?.seat;
  const now=useGroupClock(!!seat||!!s&&!!hosted(s,tag).council?.pending);
  if(!s||!owner?.primary||!row.joined||!row.mine&&!seat)return null;
  const h=hosted(s,tag),d=row.mine?h.council:undefined,version=b?.seq??h.seq;
  const a=h.archive,live=a?.live===version,copy=b?.stamp&&replica(s,root,b);
  const complete=!!copy&&copy.data.length===copy.size;
  const enough=!!a&&live&&a.offsets[0]===a.size&&a.offsets.slice(1).some(n=>n===a.size);
  const dispatch=draft?.version===version?draft:undefined;
  const blocked=accountService.getSnapshot().reputation?.[profile]??[];
  const contact=(p:Peer)=>owner.contacts.find(c=>c.id===p.id&&!blocked.some(m=>m.id===p.id&&m.mark==="blocked")&&c.devices.find(k=>!k.revoked)?.id===p.device);
  const name=(p:Peer)=>(p.id===owner.id?"Вы":contact(p)?.callsign??"Сверьте контакт")+" · "+p.device.slice(0,12);
  const candidates=h.members.filter(m=>m.role==="moderator"&&contact(m)&&(!m.pause||m.pause.until<=now));
  const members=picked.flatMap(k=>candidates.filter(m=>m.device===k).map(({id,device})=>({id,device})));
  const motion=d?.pending?.motion??seat?.motion;
  const votes=d?.members.map(p=>voteOf(d,contact(p)?.devices.find(k=>k.id===p.device)?.key))??[];
  const count=votes.filter(Boolean).length;
  const late=motion&&motion.start+voteLife<=now;
  const waiting=b&&now<b.seq+lease;
  const support=!!b&&electionVotes(s,root,b,now).length>0;
  const id=owner.id;
  const execute=async(fn:()=>Promise<void>)=>{
    wait(true);fail("");tell("");ready(undefined);arm("");
    try{await fn();}catch(e){fail(e instanceof Error?e.message:"Не удалось проверить решение.");}
    finally{wait(false);}
  };
  const act=(cmd:CouncilAction,msg:string)=>void execute(async()=>{
    const result=await accountService.rooms(profile,id,cmd);
    if(result.selected)open(id+":"+result.selected);
    if(result.prepared)ready({item:result.prepared,label:msg,version});
    else tell(msg);
  });
  const resolve=(action:"apply"|"release"|"cancel")=>act({op:"motion",tag,version,action},
    action==="apply"?"Решение принято. Разошлите новую версию участникам.":action==="cancel"?"Предложение отозвано.":"Предложение готово к отправке.");
  const vote=(decision:string,yes:boolean)=>act({op:"voteCouncil",root,tag,version,decision,yes},
    decision==="elect"?"Поддержать преемника":yes?"Голос за":"Голос против");
  const confirm=(label:string,action:()=>void)=>armed===label+version?
    <div className="gc-row"><button className="cm-btn cm-primary" disabled={busy} onClick={action}>Подтвердить</button>
      <button className="cm-btn" onClick={()=>arm("")}>Отмена</button></div>:
    <button className="cm-btn" disabled={busy} onClick={()=>arm(label+version)}>{label}</button>;
  const recover=()=>void execute(async()=>{
    const r=await accountService.rooms(profile,id,{op:"elect",root,tag,version,
      ...(b?.stamp&&!complete&&file?{file:await read(file)}:{})});
    if(r.selected)open(id+":"+r.selected);
  });
  return <details className="gc-shift gc-council" data-gc-council open={!!motion} onToggle={e=>{if(!e.currentTarget.open){arm("");ready(undefined);}}}>
    <summary><UsersRound size={17}/>Совет группы {motion?<span>{late?"Срок истёк":d?count+" из 2":"Нужен голос"}</span>:d||seat?<span>2 подписи</span>:null}</summary>
    {!d&&!seat&&<section className="gc-edit">
      <strong>Назначьте преемника и совет</strong>
      <small>Выберите двух или трёх модераторов. Первый станет преемником. Для изменения основных прав и роспуска совета нужны два голоса. Для восстановления нужны преемник и ещё один член совета.</small>
      {candidates.length<2?<small>Сначала назначьте двух модераторов на основных устройствах в разделе доступа.</small>:
        <>{candidates.map(m=>{
          const i=picked.indexOf(m.device);
          return <button key={m.device} className="gc-voter" aria-pressed={i>=0} disabled={busy||i<0&&picked.length>=3}
            onClick={()=>{arm("");pick(i>=0?picked.filter(x=>x!==m.device):[...picked,m.device]);}}>
            <span>{i===0?<KeyRound size={16}/>:i>0?<Check size={16}/>:null}</span><bdi>{name(m)}</bdi>
            <small>{i===0?"Преемник":i>0?"Совет":"Выбрать"}</small></button>;
        })}
        <small>Совет увидит идентификатор устройства преемника. При смене управления или роспуске участники смогут проверить публичные ключи подписавших. Убедитесь, что они подтвердили карточки друг друга. Если останется меньше двух действующих подписей, совет не сможет принять решение. Для восстановления нужен именно назначенный преемник.</small>
        {members.length>=2&&confirm("Создать совет",()=>act({op:"council",tag,version,members},"Совет создан. Отправьте актуальные каналы всем участникам."))}</>}
    </section>}
    {motion&&<section className="gc-edit gc-proposal">
      <small><Hourglass size={14}/> {late?"Голосование завершено":"До "+date(motion.start+voteLife)}</small>
      <strong dir="auto">{summary(motion,name,n=>(b??h).channels.find(c=>c.id===n)?.name??String(n))}</strong>
      <small>Решение № {motion.id.slice(0,10)} · {profile==="anon"?"Tor":"Yggdrasil"}</small>
      {seat&&!late&&!dispatch&&<><small>Учитывается первый полученный голос. Изменить его нельзя.</small>
        <div className="gc-row"><button className="cm-btn cm-primary" disabled={busy} onClick={()=>vote(motion.id,true)}>За</button>
          <button className="cm-btn" disabled={busy} onClick={()=>vote(motion.id,false)}>Против</button></div></>}
      {d&&<div className="gc-row">
        <button className="cm-btn cm-primary" disabled={busy||late||count<2} onClick={()=>resolve("apply")}>Применить решение</button>
        <button className="cm-btn" disabled={busy} onClick={()=>resolve("cancel")}>Снять с голосования</button>
      </div>}
    </section>}
    {d&&<section className="gc-edit">
      <strong><ShieldCheck size={16}/> Два голоса из {d.members.length}</strong>
      {d.members.map((p,i)=><div className="gc-voter" key={p.device}>
        <span>{i===0?<KeyRound size={16}/>:votes[i]?<Check size={16}/>:i+1}</span>
        <div><bdi>{name(p)}</bdi><small>{i===0?"Преемник":"Администратор"}{motion?" · "+(votes[i]===undefined?"Ждём голос":votes[i]?"За":"Против"):""}</small>
          {a&&live&&<small>Резерв · {a.offsets[i]===a.size?"подтверждён":Math.floor(a.offsets[i]*100/a.size)+" %"}</small>}
        </div>
        <button className="cm-btn" disabled={busy||!contact(p)} onClick={()=>void execute(async()=>{
          const item=(await accountService.rooms(profile,id,{op:"prepare",tag,peer:p})).prepared;
          if(item)ready({item,version,label:motion?"Решение и каналы":"Каналы и устав"});
        })}>Подготовить</button>
      </div>)}
      <small>Передайте устав всем участникам через обновление каналов. На голосование выносятся изменения профиля группы, прав ролей, модераторов, полномочий, антиспама и удаление каналов.</small>
      {!motion&&confirm("Предложить роспуск совета",()=>resolve("release"))}
    </section>}
    {d&&<section className="gc-edit gc-reserve" data-gc-reserve>
      <strong><ShieldCheck size={16}/> Резерв истории</strong>
      {a&&live?<><div className="gc-progress">{a.offsets.map((n,i)=><progress key={i} max={a.size} value={n} aria-label={name(d.members[i])}/>)}</div>
        <small className={enough?"gc-ready":""}>Подтверждено {a.offsets.filter(n=>n===a.size).length} из {a.offsets.length} · Сообщений · {h.posts.length}</small>
        <div className="gc-version"><code>{a.hash.slice(0,12)}</code><small>{date(a.at)}</small></div>
        {enough&&<small className="gc-ready"><Check size={14}/> Преемник и администратор подтвердили копии</small>}
        <small>Обновите каналы всем участникам. Для передачи по частям и подтверждения администраторы должны включить чат с владельцем.</small></>:
        <small>{a?"Копия устарела. После изменений она обновится автоматически. Если ожидание затянулось, проверьте доступ администраторов и место на устройстве.":
          "Зашифрованные копии получат члены совета. После одобрения преемник сможет открыть историю и состав группы. Жалобы, личные голоса и ключи профиля останутся у вас."}</small>}
      {confirm(a?"Обновить резерв":"Включить резерв",()=>act({op:"archive",tag,version},"Копия создана. Проверьте подтверждения от совета."))}
    </section>}
    {seat&&b&&<section className="gc-edit">
      <strong><KeyRound size={16}/> {seat.index===0?"Вы назначены преемником":"Преемник · "+name(seat.target)}</strong>
      {b.stamp&&<div className="gc-reserve" data-gc-copy>
        <strong>{complete?"Копия проверена":"Получение резерва"}</strong>
        <progress value={copy?.data.length??0} max={b.stamp.size} aria-label="Получено"/>
        <div className="gc-version"><code>{b.stamp.hash.slice(0,12)}</code>
          <small>{date(b.stamp.at)} · {Math.floor((copy?.data.length??0)*100/b.stamp.size)} %</small>
        </div>
        {complete?<button className="cm-btn" disabled={busy} onClick={()=>download(archiveFile(s,root,b),"AltNet-history-"+b.stamp!.hash.slice(0,12))}>Сохранить зашифрованную копию</button>:
          <small>Включите чат с владельцем для получения следующих частей.</small>}
        {complete&&<small>Сверьте номер копии с другим администратором перед восстановлением.</small>}
      </div>}
      <small>Отсутствие обновлений может означать обрыв связи. Сначала свяжитесь с владельцем. Если управление потеряно, преемнику понадобятся подтверждение ещё одного администратора и его проверенная карточка. Подпись действует сутки.</small>
      {waiting?<small>Через 48 часов без обновлений можно начать восстановление. Ближайший срок — {date(b.seq+lease)}.</small>:<>
        {b.stamp?<><small>Одобрение откроет преемнику сохранённую историю и роли проверенных контактов. Опросы закроются. Обновите каналы у участников и создайте новый совет.</small>
          {seat.index===0&&!complete&&<><small>Выберите копию той же версии от другого администратора.</small><FilePick select={select}/></>}</>:
          <small>Останутся доступные преемнику каналы, темы и до 64 сообщений. Опросы закроются. Доступ и совет потребуется выдать заново.</small>}
        {!dispatch&&(seat.index===0?support?confirm("Восстановить управление",recover):
          <small>Ждём подпись другого администратора.</small>:b.stamp&&!complete?<small>Для одобрения нужна полная копия.</small>:confirm("Поддержать преемника",()=>vote("elect",true)))}
      </>}
    </section>}
    {dispatch&&<section className="gc-edit" data-gc-ballot>
      <strong>К отправке · {dispatch.label}</strong><small>Получатель · {name(dispatch.item.peer)}</small>
      <div className="gc-row"><button className="cm-btn cm-primary" data-gc-dispatch disabled={busy} onClick={()=>void execute(async()=>{
        await dispatch.item.send();tell("Поставлено в защищённую очередь. Дождитесь получения.");
      })}><SendHorizontal size={15}/> Отправить</button>
      <button className="cm-btn" onClick={()=>ready(undefined)}>Отмена</button></div>
    </section>}
    {error&&<p role="alert">{error}</p>}{note&&<p role="status">{note}</p>}
  </details>;
}
