import AlbumArt from "./AlbumArt";
import {useId,useState} from "react";
import {ArrowDown,ArrowUp,AudioLines,Check,Clapperboard,Disc3,ExternalLink,Headphones,Link2,ListMusic,Music2,Pencil,Play,Plus,Shuffle,Trash2,X} from "lucide-react";
import {mediaLink,openMediaTab,destinations} from "../core/sites/mediaLinks";
import {movieTitle,type Change,type Clip,type Listing,type Shelf} from "../core/sites/movieShelf";
import type {Profile} from "../core/identity/accountService";
import "./mediaShelf.css";

type Edit={data:Shelf;change:(action:Change)=>Promise<boolean>};
function usePlaylistForm({data,change}:Edit){
  const [name,update]=useState(""),[error,fail]=useState(""),[busy,wait]=useState(false);
  const id=useId();
  function set(value:string){update(value);fail("");}
  async function save(previous?:string,first?:Clip){
    const lists=data.playlists??[],label=name.trim();
    if(busy||!label)return;
    if(movieTitle(label)!==label){fail("Уберите скрытые символы из названия.");return;}
    if(lists.some(l=>l.name!==previous&&l.name.toLowerCase()===label.toLowerCase())){
      fail("Такой плейлист уже есть. Выберите его выше или измените название.");
      return;
    }
    if(!previous&&lists.length>=32){fail("Уже создано 32 плейлиста. Выберите один из них.");return;}
    if(first&&lists.reduce((n,l)=>n+l.items.length,0)>=400){fail("В плейлистах уже 400 записей. Сначала уберите ненужные.");return;}
    wait(true);
    try{
      const saved=await change(previous?{op:"playlist",name:previous,rename:label}:{op:"playlist",name:label,first});
      if(!saved){fail("Сохранить не удалось. Название осталось в поле, попробуйте ещё раз.");return;}
      set("");
      return label;
    }finally{wait(false);}
  }
  return {name,set,busy,save,field:{value:name,readOnly:busy,"aria-invalid":!!error,"aria-describedby":error?id:undefined},
    notice:error&&<span className="ms-issue" role="alert" id={id}>{error}</span>};
}
export type MediaTab="Музыка"|"Клипы"|"Плейлисты";
export function AddTrack({clip,data,change}:Edit&{clip:Clip}){
  const form=usePlaylistForm({data,change});
  return <details className="ms-add"><summary><ListMusic size={17}/>В плейлист</summary>
    <div className="ms-form">{data.playlists?.map(p=>{
      const on=p.items.some(c=>c.cid===clip.cid);
      return <button className="vh-action" key={p.name} aria-pressed={on}
        onClick={()=>change({op:"track",name:p.name,clip,remove:on})}>{on?<Check size={16}/>:<Plus size={16}/>}{p.name}</button>;
    })}</div>
    <form className="ms-form" onSubmit={e=>{e.preventDefault();void form.save(undefined,clip);}}>
      <input aria-label="Название нового плейлиста" autoComplete="off" maxLength={48} {...form.field} onChange={e=>form.set(e.target.value)} placeholder="Новый плейлист"/>
      <button className="vh-action" disabled={form.busy||!form.name.trim()}>Создать и добавить</button>
      {form.notice}
    </form>
  </details>;
}

export function MediaBookmarks({data,change,profile}:Edit&{profile:Profile}){
  const [url,set]=useState(""),[title,name]=useState(""),[note,say]=useState("");
  async function visit(url:string){
    try{await openMediaTab(url,profile);say("Открыто во вкладке браузера.");}
    catch{say("Вкладка недоступна. Требуется анонимный профиль клиента Ubuntu с системным Tor.");}
  }
  return <details className="ms-add"><summary><Link2 size={17}/>Ссылки из других сервисов · {data.links?.length??0}</summary>
    <p>Сохраняется только ссылка. Сервис узнает о посещении при открытии. Вход в его аккаунт может раскрыть вашу личность.</p>
    <form className="ms-form" onSubmit={e=>{e.preventDefault();try{
      const link=mediaLink(url.trim());
      change({op:"link",link:{url:link,title:title.trim()||new URL(link).hostname}});set("");name("");say("");
    }catch{say("Нужна полная ссылка HTTPS на видео, трек или плейлист из поддерживаемого сервиса.");}}}>
      <input type="url" aria-label="Ссылка на медиа" required autoComplete="off" spellCheck={false} value={url} maxLength={1024} onChange={e=>set(e.target.value)} placeholder="YouTube, TikTok, SoundCloud…"/>
      <input aria-label="Название ссылки" autoComplete="off" value={title} maxLength={120} onChange={e=>name(e.target.value)} placeholder="Название"/>
      <button className="vh-action"><Plus size={16}/>Сохранить</button>
    </form>
    {note&&<p role="status">{note}</p>}
    {data.links?.map(link=><div key={link.url} className="ms-item">
      <button onClick={()=>void visit(link.url)} title={link.url}><ExternalLink/><span>{link.title}<small>{new URL(link.url).hostname}</small></span></button>
      <button aria-label={"Удалить ссылку "+link.title} onClick={()=>change({op:"link",link,remove:true})}><Trash2/></button>
    </div>)}
  </details>;
}

export function Launchpad({open}:{open:(url:string)=>void}){
  return <div className="ms-launch" aria-label="Внешние сервисы">{destinations.map(([title,host,tag],i)=>
    <button key={host} onClick={()=>open("https://"+host+"/")}><span className={"ms-icon ms-tone"+i}>
      {i===1||i===5?<Music2/>:i===2?<AudioLines/>:i===3?<Headphones/>:i===4?<Clapperboard/>:<Play/>}</span><b>{title}</b><small>{tag}</small>
    </button>)}</div>;
}

type ShelfProps=Edit&{share?:(list?:import("../core/sites/movieShelf").Playlist)=>React.ReactNode;profile:Profile;rows:Listing[];query:string;play:(rows:Clip[],index:number)=>void;tab:MediaTab};
export function Collection({data,change,rows,profile,play,query,tab,share}:ShelfProps){
  const form=usePlaylistForm({data,change});
  const {name,set:setName,busy}=form;
  const [selected,select]=useState(""),[edit,editing]=useState(false),[ask,confirm]=useState(false);
  const [only,filter]=useState(false);
  const lists=data.playlists??[],list=tab==="Плейлисты"?lists.find(p=>p.name===selected)??lists[0]:undefined;
  const items:Listing[]=list?list.items:rows.filter(c=>!only||data.following.includes(c.channel?.id??""));
  const shown=items.filter(c=>(c.title+" "+(c.channel?.callsign??"")).toLocaleLowerCase("ru").includes(query));
  const title=list?.name??(tab==="Музыка"?"Моя музыка":tab==="Клипы"?"Короткие видео":"Мои плейлисты");
  return <section className="ms-library">
    <div className="ms-feature">
      <div className="ms-sleeve" aria-hidden="true"><div className="ms-record"/><div className="ms-jacket">
        <div className="ms-art"/><b>ALT / {tab==="Клипы"?"SHORT":"SOUND"}</b></div></div>
      <div className="ms-info"><span><AudioLines size={17}/>{tab==="Плейлисты"?"Личная коллекция":"Из каналов AltNet"}</span>
        <h1>{title}</h1>
        <div>{shown.length?shown.length+" в подборке":list?"Пока нет записей":"Подборки из карточек контактов"}</div>
        {!!shown.length&&<div className="ms-form">
          <button className="vh-action vh-primary" onClick={()=>play(shown,0)}><Play size={16} fill="currentColor"/>{tab==="Музыка"?"Слушать":"Включить"}</button>
          {shown.length>1&&<button className="vh-action" aria-label="Перемешать и включить" onClick={()=>{
            const order=[...shown];for(let i=order.length-1;i>0;i--){const j=Math.floor(Math.random()*(i+1));[order[i],order[j]]=[order[j],order[i]];}
            play(order,0);
          }}><Shuffle size={17}/></button>}
        </div>}
      </div>
    </div>
    {tab==="Плейлисты"?<>
      <div className="ms-form">{lists.map(l=><button key={l.name} className="vh-action" disabled={busy} aria-pressed={l===list} onClick={()=>{select(l.name);confirm(false);editing(false);setName("");}}>
        {l.cover&&l.items[0]?<AlbumArt cid={l.items[0].cid} cover={l.cover}/>:<ListMusic size={16}/>}{l.name} · {l.items.length}</button>)}</div>
      <form className="ms-form" onSubmit={async e=>{
        e.preventDefault();
        confirm(false);
        const label=await form.save(edit?list?.name:undefined);
        if(label){select(label);editing(false);}
      }}>
        <input aria-label="Плейлист" maxLength={48} autoComplete="off" {...form.field} onChange={e=>{setName(e.target.value);confirm(false);}} placeholder="Название плейлиста"/>
        <button disabled={busy||!name.trim()} className="vh-action">{edit?"Сохранить":"Создать"}</button>
        {list&&<><button type="button" className="vh-action" disabled={busy} aria-label={edit?"Отменить":"Переименовать"} onClick={()=>{editing(!edit);setName(edit?"":list.name);confirm(false);}}>{edit?<X size={15}/>:<Pencil size={15}/>}</button>
        <button type="button" className="vh-action" disabled={busy} aria-label="Удалить плейлист" onClick={()=>{if(ask){change({op:"playlist",name:list.name,remove:true});confirm(false);editing(false);setName("");}else confirm(true);}}><Trash2 size={16}/>{ask?"Подтвердить удаление":""}</button>
        {ask&&<button type="button" className="vh-action" onClick={()=>confirm(false)}>Отмена</button>}</>}
        {form.notice}
      </form>
      {share?.(list)}
    </>:<div className="ms-form"><button className="vh-action" aria-pressed={!only} onClick={()=>filter(false)}>Все каналы</button>
      <button className="vh-action" aria-pressed={only} onClick={()=>filter(true)}>Мои подписки</button></div>}
    {!shown.length&&<p>{query?"Ничего не найдено.":tab==="Плейлисты"?"Откройте трек или видео и выберите «В плейлист». Список хранится зашифрованным на этом устройстве.":"Здесь появятся публикации из карточек. Добавьте свою запись или подпишитесь на автора в разделе «Каналы»."}</p>}
    <div className={tab==="Клипы"?"ms-reels":""}>{shown.map((clip,i)=>{
      const index=items.indexOf(clip);
      return <div className="ms-item" key={clip.cid}>
        <button onClick={()=>play(shown,i)}><span className={"ms-icon ms-tone"+(clip.cid.charCodeAt(19)%6)}>{clip.kind==="music"?<Disc3/>:<Play/>}</span>
          <span><b dir="auto">{clip.title}</b><small>{clip.channel?.displayName??(clip.kind==="music"?"Музыка":"Видео")}</small></span></button>
        {list?<>{([-1,1] as const).map(d=><button key={d} disabled={!items[index+d]} aria-label={d<0?"Выше":"Ниже"} onClick={()=>change({op:"track",clip,name:list.name,move:d})}>{d<0?<ArrowUp/>:<ArrowDown/>}</button>)}
          <button aria-label="Убрать из плейлиста" onClick={()=>change({op:"track",name:list.name,clip,remove:true})}><X/></button></>:<AddTrack data={data} change={change} clip={clip}/>}
      </div>;
    })}</div>
    {tab==="Плейлисты"&&<MediaBookmarks profile={profile} data={data} change={change}/>}
  </section>;
}
