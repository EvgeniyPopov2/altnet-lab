import {useEffect,useRef,useState} from "react";
import {ChevronsUp,Clapperboard,Search,Star,Trash2} from "lucide-react";
import {accountService,type Profile} from "../../core/identity/accountService";
import {CdrError,prepareMessage} from "../../core/security/cdr";
import type {MotionItem,MotionChange} from "../../core/identity/motionShelf";
import type {MotionKind} from "../../core/identity/messageMedia";
import {MotionImage} from "./MessagePlayer";
import dawn from "./motion/dawn.gif?inline";
import orbit from "./motion/orbit.gif?inline";
import pulse from "./motion/pulse.gif?inline";
import spark from "./motion/spark.gif?inline";
import heart from "./motion/heart.gif?inline";
import moon from "./motion/moon.gif?inline";

const packs={
  animated:[["Пульс сердца",heart],["Ночной кот",moon],["Заряд",spark]],
  gif:[["Рассвет",dawn],["К звёздам",orbit],["В эфире",pulse]]
};
function Picture({file,name,play}:{file:File;name:string;play:boolean}){
  const [url,set]=useState("");
  useEffect(()=>{
    const next=URL.createObjectURL(file);set(next);return ()=>URL.revokeObjectURL(next);
  },[file]);
  return url?<MotionImage url={url} alt={name} play={play}/>:null;
}
type Props={profile:Profile;busy:boolean;pick:(file:File,title:string,kind:MotionKind)=>void};
function Library({profile,busy,pick}:Props){
  const [kind,show]=useState<MotionKind>("gif"),[name,rename]=useState(""),[query,search]=useState("");
  const [pack,choosePack]=useState("Мои анимации"),[collection,choose]=useState("");
  const [items,set]=useState<MotionItem[]>([]),[loading,load]=useState(true),[error,hint]=useState("");
  const [play,animate]=useState(()=>!matchMedia("(prefers-reduced-motion: reduce)").matches);
  const [remove,ask]=useState(""),input=useRef<HTMLInputElement>(null);
  const [group,filter]=useState<"all"|"mine"|"star">("all");
  const alive=useRef<AbortController|null>(null);
  useEffect(()=>{
    const session=accountService.uploadSignal(),local=new AbortController();
    alive.current=local;
    session.addEventListener("abort",()=>{local.abort();set([]);rename("");search("");},{once:true,signal:local.signal});
    void accountService.motionShelf(profile).then(data=>{if(!local.signal.aborted)set(data);})
      .catch(()=>hint("Не удалось открыть библиотеку профиля.")).finally(()=>load(false));
    return ()=>local.abort();
  },[profile]);
  const locked=busy||loading;
  async function change(action:MotionChange|File){
    const job=alive.current;
    if(locked||!job||job.signal.aborted)return;
    load(true);hint("");
    try{
      const addition=action instanceof File;
      if(addition&&(!name.trim()||action.size>4*1024*1024))throw Error();
      const update:MotionChange=addition?
        {op:"add",name:name.trim(),kind,pack:pack.trim(),file:await prepareMessage(action,kind)}:action;
      job.signal.throwIfAborted();
      const next=await accountService.motionShelf(profile,update);
      job.signal.throwIfAborted();
      set(next);ask("");
      if(addition){rename("");filter("mine");search("");choose("");}
    }catch(e){
      if(!job.signal.aborted)hint(e instanceof CdrError?e.message:e instanceof Error&&/^(Эта анимация|Недостаточно места)/.test(e.message)?
        e.message:"Не удалось сохранить. Проверьте название, размер и длительность GIF.");
    }finally{load(false);}
  }
  function attach(file:File){pick(file,kind==="gif"?"GIF":"Анимированный стикер",kind);}
  function builtin(url:string){
    if(!url.startsWith("data:image/gif;base64,")){hint("Набор недоступен.");return;}
    const bytes=Uint8Array.from(atob(url.split(",")[1]),x=>x.charCodeAt(0));
    attach(new File([bytes],"motion.gif",{type:"image/gif",lastModified:0}));
  }
  const matches=(text:string)=>text.toLowerCase().includes(query.trim().toLowerCase());
  const mine=items.filter(x=>x.kind===kind&&(!collection||x.pack===collection)&&matches(x.name+" "+x.pack)&&(group!=="star"||x.favorite));
  const sets=Array.from(new Set(items.map(item=>item.pack)));
  const stock=group==="all"&&!collection?packs[kind].filter(([s])=>matches(s)):[];
  return <section className="dm-library" aria-label="Библиотека анимаций">
    <div className="dm-options">
      <button type="button" aria-pressed={kind==="gif"} onClick={()=>show("gif")}>GIF</button>
      <button type="button" aria-pressed={kind==="animated"} onClick={()=>show("animated")}>Стикеры</button>
      <select aria-label="Коллекция" value={group} onChange={e=>filter(e.target.value as typeof group)}>
        <option value="all">Все</option><option value="mine">Мои</option><option value="star">Избранное</option>
      </select>
    </div>
    <div className="dm-options"><Search size={16}/>
      <input type="search" aria-label="Поиск анимаций" placeholder="Найти в библиотеке" value={query} onChange={e=>search(e.target.value)}/>
      <label><input type="checkbox" checked={play} onChange={e=>animate(e.target.checked)}/> Движение</label>
    </div>
    {!!sets.length&&<div className="dm-options"><select aria-label="Набор анимаций" value={collection} onChange={e=>choose(e.target.value)}>
      <option value="">Все наборы</option>{sets.map(n=><option key={n}>{n}</option>)}</select></div>}
    <div className="dm-shelf">
      {stock.map(([s,url])=><button type="button" key={s} disabled={locked} onClick={()=>builtin(url)} title={"Прикрепить · "+s}>
        <MotionImage url={url} alt={s} play={play}/><span>{s}</span></button>)}
      {mine.map(item=><div key={item.id}>
        <button type="button" disabled={locked} onClick={()=>attach(item.file)} title={"Прикрепить · "+item.name}>
          <Picture file={item.file} name={item.name} play={play}/><span>{item.name}</span></button>
        <div className="dm-options">
          <button type="button" disabled={locked} aria-label="В избранное" aria-pressed={item.favorite} onClick={()=>void change({op:"favorite",id:item.id})}><Star size={15}/></button>
          <button type="button" disabled={locked} aria-label="Удалить из библиотеки" onClick={()=>remove===item.id?void change({op:"remove",id:item.id}):ask(item.id)}>
            {remove===item.id?"Удалить?":<Trash2 size={15}/>}</button>
        </div>
        <small>{item.pack}</small>
        {!!pack.trim()&&item.pack!==pack.trim()&&<button type="button" disabled={locked}
          title={"Перенести в «"+pack.trim()+"»"} onClick={()=>void change({op:"move",id:item.id,pack:pack.trim()})}>В «{pack.trim()}»</button>}
      </div>)}
    </div>
    {!loading&&!mine.length&&!stock.length&&<small>Нет совпадений</small>}
    <div className="dm-options">
      <input list="dm-motion-packs" placeholder="Набор" aria-label="Название набора анимаций" maxLength={32} value={pack} onChange={e=>choosePack(e.target.value)}/>
      <datalist id="dm-motion-packs">{sets.map(x=><option key={x}>{x}</option>)}</datalist>
    </div>
    <div className="dm-options">
      <input placeholder="Название" maxLength={42} aria-label="Название новой анимации" value={name} onChange={e=>rename(e.target.value)}/>
      <input hidden ref={input} type="file" accept="image/gif" onChange={e=>{
        const file=e.target.files?.[0];e.target.value="";if(file)void change(file);
      }}/>
      <button type="button" disabled={locked||!name.trim()||!pack.trim()} onClick={()=>input.current?.click()}><ChevronsUp size={16}/>Из GIF</button>
    </div>
    <small>В этом профиле · {items.length}/24 · 12 МиБ. Импорт GIF до 4 МиБ, 120 кадров и 12 с. После обработки до {kind==="gif"?2:1} МиБ.</small>
    {(loading||error)&&<p role="status">{loading?"Проверяем на устройстве…":error}</p>}
  </section>;
}
export default function MotionLibrary(props:Props){
  const [open,toggle]=useState(false);
  return <div className="dm-collection">
    <button type="button" aria-expanded={open} onClick={()=>toggle(x=>!x)}><Clapperboard size={16}/> GIF и анимации</button>
    {open&&<Library {...props}/>}
  </div>;
}
