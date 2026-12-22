import {storyEnd} from "../../core/identity/dialog";
import {useEffect,useRef,useState} from "react";
import {createPortal} from "react-dom";
import {ChevronLeft,ChevronRight,CircleDashed,EyeOff,Plus,Users,X} from "lucide-react";
import {accountService as account,type Profile} from "../../core/identity/accountService";
import {momentKey,visibleStory,type Pair,type Moment} from "../../core/identity/dialog";
import {assets} from "../../core/identity/storySeries";
import {useContext} from "react";
import {QueueContext} from "../downloadContext";
import Music from "./StoryMusicLibrary";
import {cacheStory,publishStory,wakeDialog} from "../../core/identity/dialogSync";
import {helperDevices} from "../../core/identity/fileTransfer";
import {useReplica} from "./useReplica";
import {StoryBody,StoryEditor} from "./Story";
import History from "./StoryHistory";
import "./storyFeed.css";

type Item={key:string;to:Pair;name:string;label:string;value:Moment;mine:boolean;seen:boolean;activity:string};
function ring(row:Item){
  return <span className="story-orbit" data-seen={row.seen}>{Array.from(row.name)[0]}{row.activity&&<b>{row.activity}</b>}</span>;
}
function Sheet({close,locked,children}:{close:()=>void;locked:boolean;children:React.ReactNode}){
  const ref=useRef<HTMLDialogElement>(null);
  useEffect(()=>{
    const d=ref.current!;
    d.showModal();
    return ()=>d.close();
  },[]);
  return createPortal(<dialog className="story-sheet dm-live" aria-label="Истории" ref={ref} onCancel={e=>{e.preventDefault();if(!locked)close();}}>
    {children}
  </dialog>,document.body);
}
type Tab="in"|"out"|"create"|"hidden"|"music"|"history";
export default function StoryFeed({profile}:{profile:Profile}){
  const {data}=useReplica(profile),queue=useContext(QueueContext);
  const [tab,go]=useState<Tab>("in"),[opened,open]=useState(false),[selected,select]=useState("");
  const [picks,pick]=useState<string[]>([]),[query,search]=useState(""),[notice,hint]=useState("");
  const [busy,wait]=useState(false),[confirm,ask]=useState(false),[clock,tick]=useState(Date.now);
  const peers=helperDevices(profile,[]),hidden=data?.hiddenStories??[];
  const stories=Object.values(data?.moments??{}).filter(m=>visibleStory(m,clock));
  const deadline=Math.min(...stories.map(storyEnd));
  useEffect(()=>{
    if(!Number.isFinite(deadline))return;
    const timer=setTimeout(()=>tick(Date.now()),Math.max(1,deadline-Date.now()));
    return ()=>clearTimeout(timer);
  },[deadline]);
  const list=(mine:boolean)=>peers.flatMap(p=>{
    const to={contact:p.id,device:p.device},key=momentKey(to,mine),value=data?.moments[key];
    if(!value||!visibleStory(value,clock)||!mine&&hidden.includes(p.id))return [];
    const f=data?.responses[key];
    const activity=mine&&f?(f.reaction||String(f.replies.length||"")):"";
    return [{to,key,name:p.label.split(" · ")[0],label:p.label,value,mine,activity,seen:mine||data?.viewedStories[key]===value.issued}];
  }).sort((a,b)=>Number(!!b.value.pinned)-Number(!!a.value.pinned)||b.value.issued-a.value.issued);
  const inbox=list(false),own=list(true),rows=tab==="out"?own:inbox;
  const item=rows.find(x=>x.key===selected);
  const devices=peers.filter(p=>picks.includes(p.id+p.device));
  function switchTo(t:Tab){
    if(busy)return;
    go(t);open(true);select("");hint("");ask(false);search("");pick([]);
  }
  function show(row:Item){
    if(busy)return;
    open(true);go(row.mine?"out":"in");select(row.key);hint("");ask(false);
    if(!row.mine&&!row.seen)void account.deviceSpace(profile,s=>{
      if(s.moments?.[row.key]?.issued===row.value.issued)(s.viewedStories??={})[row.key]=row.value.issued;
    }).catch(()=>hint("Не удалось сохранить отметку просмотра."));
  }
  async function mute(id:string,hide:boolean){
    wait(true);
    try{
      await account.deviceSpace(profile,s=>{
        const set=new Set(s.hiddenStories);
        if(hide)set.add(id);else set.delete(id);
        s.hiddenStories=[...set];
      });
      select("");hint(hide?"Истории контакта скрыты на этом устройстве.":"Истории снова видны.");
    }catch{hint("Не удалось обновить настройки.");}finally{wait(false);}
  }
  async function clear(row:Item){
    if(!confirm){ask(true);return;}
    wait(true);
    try{
      await publishStory(profile,row.to,"","",undefined,account.uploadSignal(),undefined,row.value.issued);
      select("");hint("Очистка в очереди. Сохранённые копии останутся у получателя.");
    }catch{hint("Проверьте доступность устройства и актуальность истории.");}finally{wait(false);ask(false);}
  }
  async function download(row:Item){
    hint("");wait(true);
    try{
      await cacheStory(profile,row.to,row.value.issued,account.uploadSignal(),()=>{
        const s=queue?.snapshot(),r=s?.resources;
        return s?.call||s?.budget?.blocked||r?.hold||r?.full?0:1;
      });
    }catch{hint("Не удалось сохранить. Проверьте связь с автором и ограничения сетевого центра.");}
    finally{wait(false);}
  }
  if(!data)return null;
  function offline(row:Item){
    const copy=data?.offlineStories[row.key];
    return !assets(row.value).length||copy?.issued===row.value.issued&&copy.ready&&copy.expires>Date.now();
  }
  const adjacent=(offset:number)=>rows[rows.findIndex(x=>x.key===selected)+offset];
  return <div className="story-entry">
    <div><button type="button" onClick={()=>switchTo("in")}><CircleDashed size={17}/>Истории <b>{inbox.length}</b></button>
      <button type="button" aria-label="Создать историю" onClick={()=>switchTo("create")}><Plus size={19}/></button></div>
    {!!(own.length||inbox.length)&&<div className="story-track">
      {!!own.length&&<button type="button" onClick={()=>switchTo("out")}>{ring(own.find(x=>x.activity)??own[0])}<small>Мои</small></button>}
      {inbox.map(row=><button type="button" key={row.key} title={row.label} onClick={()=>show(row)}>{ring(row)}<small>{row.name}</small></button>)}
    </div>}
    {opened&&<Sheet close={()=>open(false)} locked={busy}>
      <header><CircleDashed size={21}/><strong>Истории</strong><button type="button" disabled={busy} onClick={()=>open(false)} aria-label="Закрыть истории"><X size={19}/></button></header>
      <nav>{([["in","Лента"],["out","Мои"],["create","Создать"],["hidden","Скрытые"],["music","Музыка"],["history","Архив"]] as const).map(([v,label])=>
        <button type="button" disabled={busy} key={v} aria-pressed={tab===v} onClick={()=>switchTo(v)}>{label}</button>)}</nav>
      {notice&&<p role="status">{notice}</p>}
      {tab==="in"&&!item&&<label className="story-offline"><input type="checkbox" checked={data.cacheStories} onChange={async e=>{
        const enabled=e.target.checked;
        try{
          await account.deviceSpace(profile,s=>{s.cacheStories=enabled;});
          if(enabled)window.dispatchEvent(new CustomEvent(wakeDialog));
        }catch{hint("Не удалось изменить настройку.");}
      }}/><span>Готовить для просмотра офлайн<small>Только видимые истории · до 64 МиБ активных копий</small></span></label>}
      {tab==="music"?<Music profile={profile}/>:tab==="history"?<History key={profile} profile={profile}/>:tab==="create"&&!peers.length?<p>Для публикации нужен проверенный контакт.</p>:tab==="create"?<>
        <div className="story-scope"><strong><Users size={15}/> Кто увидит</strong>
          <div className="dm-options"><button type="button" disabled={busy} onClick={()=>pick(peers.map(p=>p.id+p.device))}>Все проверенные ({peers.length})</button>
            <button type="button" disabled={busy} onClick={()=>pick([])}>Снять выбор</button></div>
          <input type="search" placeholder="Поиск по позывному или устройству" value={query} onChange={e=>search(e.target.value)}/>
          <div className="story-members">{peers.filter(p=>p.label.toLowerCase().includes(query.trim().toLowerCase())).map(p=>{
            const id=p.id+p.device;
            return <label key={id}><input type="checkbox" checked={picks.includes(id)} disabled={busy} onChange={e=>pick(e.target.checked?[...picks,id]:picks.filter(k=>k!==id))}/>{p.label}</label>;
          })}</div>
          <small>У каждого устройства своя зашифрованная копия. Список получателей остаётся здесь. Предыдущая история заменится только у выбранных. Остальные можно убрать в «Мои».</small>
        </div>
        <StoryEditor profile={profile} name="" to={{contact:peers[0].id,device:peers[0].device}} audience={devices.map(p=>({contact:p.id,device:p.device}))}
          onBusy={wait} done={text=>{go("out");hint(text);pick([]);}}/>
      </>:tab==="hidden"?<>
        <p>Скрытие действует на ленту этого устройства. На выбор получателей оно не влияет.</p>
        {peers.filter((p,i)=>peers.findIndex(x=>x.id===p.id)===i).map(p=>
          <button type="button" disabled={busy} className="story-row" aria-pressed={hidden.includes(p.id)} key={p.id} onClick={()=>void mute(p.id,!hidden.includes(p.id))}>
            <EyeOff size={16}/>{p.label.split(" · ")[0]} · {hidden.includes(p.id)?"Показать":"Скрыть"}</button>)}
      </>:item?<div className="story-focus" key={item.key+item.value.issued}>
        <div className="story-by">{ring(item)}<div><strong>{item.mine?"Для ":""}{item.label}</strong><p>{item.value.status}</p></div></div>
        {item.value.pinned&&<small className="story-badge">Закреплено · 7 дней</small>}
        {!item.mine&&(offline(item)?<small className="story-badge">Доступно офлайн</small>:
          <button type="button" disabled={busy} onClick={()=>void download(item)}>{busy?"Сохраняем…":"Сохранить для просмотра офлайн"}</button>)}
        <StoryBody profile={profile} to={item.to} value={item.value} mine={item.mine}/>
        <div className="story-nav">
          <button type="button" disabled={busy||!adjacent(-1)} aria-label="Предыдущая история" onClick={()=>show(adjacent(-1))}><ChevronLeft/></button>
          {item.mine?<button type="button" disabled={busy} onClick={()=>void clear(item)}>{confirm?"Подтвердить очистку":"Убрать историю"}</button>:
            <button type="button" disabled={busy} onClick={()=>void mute(item.to.contact,true)}>Скрыть автора</button>}
          <button type="button" disabled={busy||!adjacent(1)} aria-label="Следующая история" onClick={()=>show(adjacent(1))}><ChevronRight/></button>
        </div>
      </div>:<>
        {!rows.length&&<p>{tab==="in"?"Здесь появятся истории проверенных контактов.":"Пока нет активных историй."}</p>}
        {rows.map(x=><button className="story-row" type="button" key={x.key} onClick={()=>show(x)}>{ring(x)}
          <span><strong>{x.value.pinned?"Закреплено · ":""}{x.label}</strong><small>{!x.mine&&offline(x)?"Офлайн · ":""}{x.value.series?"Серия · "+x.value.series.slides.length+" · ":""}{x.value.status||x.value.story.slice(0,50)||(x.value.series?"История":x.value.asset?.kind==="circle"?"Видео":"Фото")}</small></span>
          <ChevronRight size={16}/></button>)}
      </>}
    </Sheet>}
  </div>;
}
