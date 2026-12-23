import type {Ability} from "../core/communities/management";
import {useState} from "react";
import {ChevronDown,ChevronUp,ChartNoAxesColumn,ClipboardCheck,ListChecks,LockKeyhole,MessagesSquare,Pin,Plus,Settings2,Trash2,X} from "lucide-react";
import {icons,type Forum,type Move,type Survey,type Tasks} from "../core/communities/forum";
import type {Content} from "../core/communities/rooms";
export function IconChoice({value,onChange}:{value:number;onChange:(n:number)=>void}){
  return <div className="gc-symbols" role="group" aria-label="Значок">{icons.map((icon,n)=>
    <button type="button" key={icon} aria-pressed={n===value} onClick={()=>onChange(n)}>{icon}</button>)}</div>;
}


type Actions={disabled:boolean;moderator:boolean;send:(m:Move)=>Promise<boolean>};
type Props=Omit<Actions,"moderator">&{allow:(k:Ability)=>boolean;feed:Content;channel:number;topic:number;choose:(id:number)=>void;write:boolean};
type Mode="topic"|"rename"|"poll"|"tasks";
function Delete({remove,label,disabled}:{remove:()=>void;label:string;disabled:boolean}){
  const [yes,ask]=useState(false);
  return yes?<div className="gc-row"><button type="button" className="gc-danger" disabled={disabled}
    onClick={()=>{ask(false);remove();}}>Удалить {label}?</button>
    <button type="button" onClick={()=>ask(false)}>Отмена</button></div>:
    <button type="button" disabled={disabled} title={"Удалить "+label} aria-label={"Удалить "+label} onClick={()=>ask(true)}><Trash2 size={15}/></button>;
}
function Composer({mode,initial,topic,send,close,disabled}:Actions&{mode:Mode;initial?:Forum["topics"][number];topic:number;close:()=>void}){
  const thread=mode==="topic"||mode==="rename",poll=mode==="poll";
  const [title,type]=useState(initial?.name??""),[icon,pick]=useState(initial?.icon??0);
  const [lines,set]=useState(poll?["",""]:[""]),[multi,toggle]=useState(false);
  const filled=lines.map(x=>x.trim()).filter(Boolean);
  const valid=!!title.trim()&&(thread||filled.length>=(poll?2:1));
  async function submit(){
    if(!valid||disabled)return;
    const label=title.trim();
    const m:Move=thread?{kind:"topic",name:label,id:initial?.id??0,icon}:poll?
      {kind:"poll",topic,title:label,options:filled,multi}:{kind:"tasks",topic,title:label,items:filled};
    if(await send(m))close();
  }
  return <form className="gc-edit gc-compose" onSubmit={e=>{e.preventDefault();void submit();}}>
    <div className="gc-row"><b>{thread?initial?"Изменить тему":"Новая тема":poll?"Опрос":"Список задач"}</b>
      <button type="button" aria-label="Закрыть редактор" onClick={close}><X size={15}/></button></div>
    <label>{thread?"Название темы":poll?"Вопрос":"Название списка"}
      <input maxLength={thread?36:90} required value={title} onChange={e=>type(e.target.value)}/></label>
    {thread?<IconChoice value={icon} onChange={pick}/>:<>
      {lines.map((v,i)=><div className="gc-row" key={i}>
        <input aria-label={(poll?"Вариант ":"Задача ")+(i+1)} placeholder={(poll?"Вариант ":"Задача ")+(i+1)}
          value={v} maxLength={poll?58:96} onChange={e=>set(lines.map((t,j)=>i===j?e.target.value:t))}/>
        {lines.length>(poll?2:1)&&<button type="button" aria-label="Убрать строку" onClick={()=>set(lines.filter((_,j)=>i!==j))}><X size={14}/></button>}
      </div>)}
      <button type="button" disabled={lines.length>=(poll?8:16)} onClick={()=>set([...lines,""])}><Plus size={14}/>{poll?"Добавить вариант":"Добавить задачу"}</button>
      {poll&&<><label className="cr-toggle"><input type="checkbox" checked={multi} onChange={e=>toggle(e.target.checked)}/>Несколько вариантов</label>
        <small>Владелец получает голоса. Участники видят только итоги и свой выбор.</small></>}
    </>}
    <button className="cm-btn cm-primary" disabled={!valid||disabled}>{initial?"Сохранить тему":thread?"Создать тему":poll?"Создать опрос":"Создать список"}</button>
  </form>;
}
function Poll({p,send,moderator,disabled,readOnly,voting,author}:Actions&{voting:boolean;author:boolean;p:Survey;readOnly:boolean}){
  const [change,set]=useState<number[]>();
  const chosen=change??p.mine;
  function vote(choices:number[]){void send({kind:"vote",id:p.id,choices}).then(ok=>{if(ok)set(undefined);});}
  return <section className="gc-card" data-group-poll>
    <div className="gc-row"><ChartNoAxesColumn size={17}/> {p.closed?"Опрос завершён":p.multi?"Несколько ответов":"Один ответ"}
      {!readOnly&&(moderator||author&&p.own)&&<Delete remove={()=>void send({kind:"delete",id:p.id})} label="опрос" disabled={disabled}/>}</div>
    <h3 dir="auto">{p.title}</h3>
    {p.options.map((o,i)=>{
      const percent=p.total?Math.round(p.counts[i]*100/p.total):0;
      return <button type="button" key={i} className="gc-bar" aria-pressed={chosen.includes(i)} disabled={disabled||p.closed||readOnly||!voting}
        onClick={()=>set(p.multi?chosen.includes(i)?chosen.filter(x=>x!==i):[...chosen,i]:[i])}>
        <i style={{width:percent+"%"}}/><span>{chosen.includes(i)?"✓ ":""}<bdi>{o}</bdi></span><b>{p.counts[i]} · {percent}%</b></button>;
    })}
    <small>Проголосовали · {p.total} · Выбор видит владелец</small>
    {!p.closed&&!readOnly&&<div className="gc-row">
      {voting&&<button disabled={disabled||!change?.length} onClick={()=>vote(chosen)}>{p.mine.length?"Изменить голос":"Проголосовать"}</button>}
      {voting&&!!p.mine.length&&<button disabled={disabled} onClick={()=>vote([])}>Отозвать голос</button>}
      {(moderator||author&&p.own)&&<button disabled={disabled} onClick={()=>void send({kind:"close",id:p.id})}>Завершить</button>}
    </div>}
  </section>;
}
function Checklist({list,readOnly,moderator,disabled,send,ticking,author}:Actions&{ticking:boolean;author:boolean;list:Tasks;readOnly:boolean}){
  const [edit,pick]=useState<{index:number;rev:number;label:string}>();
  const done=list.items.filter(i=>i.done).length,id=list.id,manage=(moderator||author&&list.own)&&!readOnly;
  function submit(){
    if(!edit||disabled)return;
    void send({kind:"item",id,...edit,label:edit.label.trim()}).then(ok=>{if(ok)pick(undefined);});
  }
  return <section className="gc-card" data-group-list>
    <div className="gc-row"><ClipboardCheck size={17}/> Выполнено · {done} из {list.items.length}
      {manage&&<Delete remove={()=>void send({kind:"delete",id})} label="список" disabled={disabled}/>}</div>
    <h3 dir="auto">{list.title}</h3>
    <progress max={list.items.length} value={done} aria-label="Выполнено задач"/>
    {list.items.map((item,index)=><div className="gc-row" key={index}>
      <label className="cr-toggle"><input type="checkbox" disabled={disabled||readOnly||!ticking} checked={item.done}
        onChange={()=>void send({kind:"tick",id,index,rev:item.rev,done:!item.done})}/>
        <bdi>{item.label}</bdi></label>
      {manage&&<button aria-label={"Изменить задачу "+(index+1)} onClick={()=>pick({index,label:item.label,rev:list.rev})}><Settings2 size={14}/></button>}
    </div>)}
    {manage&&(edit?<form className="gc-row" onSubmit={e=>{e.preventDefault();if(edit.label.trim())submit();}}>
      <input aria-label="Текст задачи" maxLength={96} value={edit.label} onChange={e=>pick({...edit,label:e.target.value})}/>
      <button disabled={!edit.label.trim()||disabled}>Сохранить</button>
      {edit.index<list.items.length&&list.items.length>1&&<Delete label="задачу" disabled={disabled}
        remove={()=>{void send({kind:"item",...edit,id,label:""}).then(ok=>{if(ok)pick(undefined);});}}/>}
      <button type="button" onClick={()=>pick(undefined)}>Отмена</button></form>:
      <button disabled={disabled||list.items.length>=16} onClick={()=>pick({index:list.items.length,rev:list.rev,label:""})}><Plus size={14}/>Добавить задачу</button>)}
  </section>;
}
export function ForumBar({feed,channel,topic,choose,write,allow,disabled,send}:Props){
  const moderator=write&&allow("topics");
  const [mode,show]=useState<Mode>(),[folded,fold]=useState(false);
  const f=feed.forum,t=f?.topics.find(x=>x.channel===channel&&x.id===topic);
  const topics=f?.topics.filter(x=>x.channel===channel).sort((a,b)=>Number(b.pin)-Number(a.pin))??[];
  const items=[...f?.polls??[],...f?.lists??[]].filter(x=>x.channel===channel&&x.topic===topic).sort((a,b)=>b.id-a.id);
  const common={send,moderator:write&&allow("manage"),disabled};
  function button(id:number){choose(id);show(undefined);}
  return <div className="gc-board">
    <div className="gc-tabs" role="group" aria-label="Темы канала">
      <button aria-pressed={!topic} onClick={()=>button(0)}><MessagesSquare size={15}/>Основная</button>
      {topics.map(x=><button key={x.id} aria-pressed={topic===x.id} onClick={()=>button(x.id)}>
        {x.pin&&<Pin size={12}/>} {icons[x.icon]} <bdi>{x.name}</bdi>{x.closed&&<LockKeyhole size={12}/>}</button>)}
      {moderator&&<button onClick={()=>show("topic")}><Plus size={14}/>Тема</button>}
    </div>
    {t&&<div className="gc-row">
      {t.closed&&<small>Тема закрыта</small>}
      {moderator&&<>
        <button onClick={()=>show("rename")}>Изменить тему</button>
        <button disabled={disabled} onClick={()=>void send({kind:"pin",id:t.id,value:!t.pin})}>{t.pin?"Открепить":"Закрепить"}</button>
        <button disabled={disabled} onClick={()=>void send({kind:"lock",id:t.id,value:!t.closed})}>{t.closed?"Открыть тему":"Закрыть тему"}</button>
        <Delete label="тему со всеми сообщениями и списками" disabled={disabled} remove={()=>void send({kind:"delete",id:t.id})}/>
      </>}
    </div>}
    {!mode&&(write&&!t?.closed||!!items.length)&&<div className="gc-row">
      {write&&!t?.closed&&<>
        {allow("poll")&&<button onClick={()=>{fold(false);show("poll");}}><ChartNoAxesColumn size={15}/>Опрос</button>}
        {allow("tasks")&&<button onClick={()=>{fold(false);show("tasks");}}><ListChecks size={15}/>Список задач</button>}
      </>}
      {!!items.length&&<button aria-expanded={!folded} onClick={()=>fold(!folded)}>
        {folded?<ChevronDown size={15}/>:<ChevronUp size={15}/>}
        {folded?"Опросы и задачи · "+items.length:"Свернуть карточки"}</button>}
    </div>}
    {mode&&write&&(mode==="rename"?t&&moderator:mode==="topic"?moderator:!t?.closed&&allow(mode))&&<Composer {...common} key={mode+topic} mode={mode}
      initial={mode==="rename"?t:undefined} close={()=>show(undefined)} topic={topic}/>}
    {!!items.length&&!folded&&<div className="gc-items" data-columns={items.length>1}>
      {items.map(item=>"options" in item?<Poll author={allow("poll")} voting={allow("vote")} key={item.id} {...common} readOnly={!write||!!t?.closed} p={item}/>:
        <Checklist author={allow("tasks")} ticking={allow("tick")} key={item.id} {...common} readOnly={!write||!!t?.closed} list={item}/>)}
    </div>}
  </div>;
}
