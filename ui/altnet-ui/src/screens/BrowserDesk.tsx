import {useEffect,useRef,useState} from "react";
import {ArrowRight,ArrowUpRight,BookMarked,ChevronRight,Clapperboard,Compass,Download,Folder,Globe2,Headphones,House,Layers3,Mail,MessageCircle,Music2,Pencil,Play,Search,ShieldCheck,Star,UserRound,X} from "lucide-react";
import type {PrivacyProfile} from "../core/policy/types";
import {type BrowserBookmark} from "../core/sites/browserBookmarks";
import {savedRoots} from "../core/sites/ipfsSiteCache";
import {useDownloads} from "../components/downloadContext";
import {TransferList,AddTransfer} from "../components/DownloadCenter";
import {MotifArtwork} from "../design/MotifArt";
import {internetDestination} from "../core/sites/torWeb";
import "./browserDesk.css";

const destinations=[
  ["explore","Путешествия",Compass],["messages","Сообщения",MessageCircle],["servers","Серверы",Layers3],
  ["mail","Почта",Mail],["music","Музыка",Music2],["video","Видео",Clapperboard],
  ["clips","Клипы",Play],["feed","Лента",House],["reputation","Репутация",Star],
  ["builder","Конструктор",Pencil],["profile","Профиль",UserRound],["security","Безопасность",ShieldCheck],
  ["playlists","Плейлисты",Headphones],
] as const;
export type Destinations=Record<typeof destinations[number][0],()=>void>;

export function StartPage({profile,links,submit,marks,open,downloads,discover,bookmarks,localSites}:{
  profile:PrivacyProfile;links:Destinations;localSites:readonly {slug:string}[];submit:(value:string)=>void;marks:BrowserBookmark[];
  open:(url:string)=>void;downloads:()=>void;bookmarks:()=>void;discover?:(q:string)=>void;
}){
  const [query,search]=useState("");
  const [web,setWeb]=useState(false),[invalid,error]=useState(false);
  function go(){
    const term=query.trim();
    if(!term)return;
    if(web){
      try{submit(internetDestination(term));}catch{error(true);}
      return;
    }
    if(/^(?:b[a-z2-7]{58}|Qm[1-9A-HJ-NP-Za-km-z]{44})$/.test(term)){submit("ipfs://"+term);return;}
    const plain=term.length<=96&&/^[\p{L}\p{N} -]+$/u.test(term);
    if(!plain){submit(term);return;}
    const key=term.toLowerCase();
    const local=localSites.find(item=>item.slug===key);
    if(local){open("alt://site/"+local.slug);return;}
    const mark=marks.find(m=>m.title.toLowerCase()===key);
    if(mark){open(mark.url);return;}
    if(discover)discover(term);
    else error(true);
  }
  const q=query.toLowerCase().trim();
  const results=marks.filter(m=>[m.title,m.folder??"",m.url].some(s=>s.toLowerCase().includes(q))).slice(0,4);
  return <>
    <header className="bd-start">
      <MotifArtwork motif="fold" roomId="air"/>
      <div className="bd-route"><Globe2 size={16}/> AltNet <span>·</span> {profile==="anon"?"Анонимный · Tor":"Быстрый · Yggdrasil"}</div>
      <h1>Новая вкладка</h1>
      <div role="group" aria-label="Где искать" className="bd-scope">
        {[false,true].map(mode=><button type="button" key={String(mode)} aria-pressed={web===mode}
          onClick={()=>{if(mode!==web){setWeb(mode);search("");error(false);}}}>{mode?"Интернет":"Внутри AltNet"}</button>)}
      </div>
      <form onSubmit={e=>{e.preventDefault();go();}}>
        <Search size={19}/><input aria-label="Поиск на стартовой странице" maxLength={2048} placeholder={web?"Запрос или адрес HTTPS":"Сообщество, alt:// или CID"} autoComplete="off" spellCheck={false}
          value={query} onChange={e=>{search(e.target.value);error(false);}}/>
        <button type="submit" disabled={!q} aria-label="Открыть со стартовой страницы"><ArrowRight size={19}/></button>
      </form>
      <p className="bd-hint">{web?profile==="anon"?"Поиск в DuckDuckGo или переход на сайт во внешнем браузере через Tor. Перед выходом вы увидите адрес.":"Для интернета откройте анонимный профиль. Быстрый профиль работает внутри AltNet.":discover?"Поиск в «Путешествиях» и по закладкам. Сайт Alt или IPFS можно открыть по адресу.":"Откройте сайт Alt или IPFS по адресу. Для поиска сообществ войдите в профиль."}</p>
      {web&&profile==="fast"&&<button type="button" className="bd-more" onClick={links.profile}>Выбрать профиль <ChevronRight size={15}/></button>}
      {invalid&&!web&&<button type="button" className="bd-more" onClick={links.profile}>Открыть профиль для поиска сообществ <ChevronRight size={15}/></button>}
      {invalid&&web&&<p role="alert" className="bd-hint">Проверьте адрес HTTPS. Ссылки AltNet и CID открывайте внутри AltNet.</p>}
      {!web&&q&&discover&&!/[:@/?#]/.test(q)&&q.length<=96&&<button type="button" className="bd-more" onClick={()=>discover(query.trim())}>Искать в «Путешествиях» <ChevronRight size={15}/></button>}
    </header>
    {!web&&results.length>0&&<div className="bd-quick">{results.map(m=><button type="button" key={m.url} onClick={()=>open(m.url)} title={m.url}><BookMarked size={16}/><span>{m.title}</span></button>)}</div>}
    <nav className="bd-grid" aria-label="Разделы AltNet">
      {destinations.map(([id,label,Icon])=><button type="button" key={id} onClick={links[id]} data-bd-route={id}><Icon size={20}/>{label}</button>)}
      <button type="button" className="bd-book" onClick={bookmarks}><BookMarked size={20}/>Закладки</button>
      <button type="button" onClick={downloads}><Download size={20}/>Загрузки</button>
    </nav>
  </>;
}

type BookProps={items:BrowserBookmark[];open:(url:string,tab?:boolean)=>void;remove:(m:BrowserBookmark)=>void;
  change:(item:BrowserBookmark,title:string,folder:string)=>boolean;close:()=>void};
export function BookmarkList({items,open,remove,change,close}:BookProps){
  const [query,search]=useState(""),[folder,filter]=useState(""),[editing,edit]=useState<BrowserBookmark>();
  const folders=[...new Set(items.map(i=>i.folder).filter((f):f is string=>!!f))].sort();
  const active=folders.includes(folder)?folder:"";
  const list=items.filter(m=>(!active||m.folder===active)&&[m.title,m.url,m.folder??""].some(s=>s.toLowerCase().includes(query.trim().toLowerCase())));
  return <div className="bd-saved">
    <div className="bd-tools"><input type="search" aria-label="Поиск закладок" value={query} onChange={e=>search(e.target.value)} placeholder="Поиск закладок"/>
      <select aria-label="Папки закладок" value={active} onChange={e=>filter(e.target.value)}><option value="">Все папки</option>
        {folders.map(f=><option key={f}>{f}</option>)}</select><button type="button" aria-label="Закрыть закладки" onClick={close}><X size={15}/></button></div>
    {!list.length&&<p>{items.length?"Нет совпадений":"Закладок пока нет."}</p>}
    {list.map(m=>editing?.url===m.url?<form key={m.url} onSubmit={e=>{
      e.preventDefault();const d=new FormData(e.currentTarget);
      if(change(editing,String(d.get("title")),String(d.get("group")))){edit(undefined);filter("");search("");}
    }}><input aria-label="Название закладки" name="title" defaultValue={editing.title} maxLength={200} required/>
      <input aria-label="Папка закладки" list="bd-folders" name="group" defaultValue={editing.folder} maxLength={48} placeholder="Папка"/>
      <datalist id="bd-folders">{folders.map(f=><option key={f}>{f}</option>)}</datalist>
      <button type="submit">Сохранить</button><button type="button" onClick={()=>edit(undefined)}>Отмена</button></form>
      :<div className="bd-item" key={m.url}>
        <button type="button" onClick={()=>open(m.url)}><strong>{m.title}</strong><small>{m.folder&&<><Folder size={12}/>{m.folder} · </>}{m.url}</small></button>
        <button type="button" title="Открыть в новой вкладке" aria-label={"В новой вкладке "+m.title} onClick={()=>open(m.url,true)}><ArrowUpRight size={17}/></button>
        <button type="button" title="Изменить" aria-label={"Изменить закладку "+m.title} onClick={()=>edit(m)}><Pencil size={15}/></button>
        <button type="button" aria-label={"Удалить закладку "+m.title} onClick={()=>remove(m)}>Удалить</button>
      </div>)}
  </div>;
}

export function OfflineSites({profile,open,close,marks,importFile}:{profile:PrivacyProfile;open:(url:string)=>void;close:()=>void;marks:BrowserBookmark[];importFile:()=>void}){
  const {queue,state}=useDownloads();
  const [roots,set]=useState<string[]|null>(),[query,filter]=useState("");
  const dialog=useRef<HTMLDialogElement>(null);
  useEffect(()=>{
    dialog.current?.showModal();
    void queue?.reload();
  },[queue]);
  useEffect(()=>{
    let live=true;
    savedRoots(profile).then(keys=>{if(live)set(keys);},()=>{if(live)set(null);});
    return ()=>{live=false;};
  },[profile,state?.finished.length]);
  return <dialog className="browser-menu bd-downloads" ref={dialog} onClose={close} aria-label="Загрузки браузера">
    <header><h2>Загрузки</h2><button className="browser-icon-button" type="button" onClick={close} aria-label="Закрыть список загрузок"><X size={18}/></button></header>
    <p>{profile==="anon"?"Анонимный":"Быстрый"} · При открытии сайт проверяется по CID.</p>
    {queue?<><AddTransfer/><TransferList onOpen={open}/></>:<p>Для сетевой очереди нужен открытый профиль в клиенте Ubuntu. Можно открыть сохранённую копию или получить сайт из файла.</p>}
    <button className="browser-menu-action" type="button" onClick={importFile}>Открыть файл CAR</button>
    <section className="bd-saved"><h3>На устройстве</h3>
      {roots===null?<p role="alert">Список недоступен. Проверьте версию клиента и выбранный профиль.</p>:!roots?<p>Читаем список…</p>:!roots.length?<p>Здесь появятся сохранённые пакеты сайтов.</p>:<>
        <input type="search" aria-label="Найти загрузку" placeholder="Название или CID" value={query} onChange={e=>filter(e.target.value)}/>
        {roots.map(id=>{
          const url="ipfs://"+id,title=marks.find(m=>m.url===url)?.title??state?.finished.find(m=>m.root===id)?.title;
          return (id+" "+(title??"")).toLowerCase().includes(query.trim().toLowerCase())&&<div className="bd-item" key={id}>
            <button type="button" onClick={()=>open(url)}><strong>{title||id.slice(0,12)+"…"+id.slice(-6)}</strong><small>{url}</small></button><ArrowRight size={15}/></div>;
        })}
        {roots.length===500&&<small>Показаны первые 500 адресов.</small>}
      </>}
    </section>
  </dialog>;
}
