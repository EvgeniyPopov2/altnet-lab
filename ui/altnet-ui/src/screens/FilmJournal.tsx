import {useState} from "react";
import {Bell,BellRing,Check,ChevronRight,FolderPlus,Layers,LockKeyhole,PenLine,Plus,Star,Trash2,X} from "lucide-react";
import {accountService} from "../core/identity/accountService";
import {audience,episodeAlerts,episodeOf,filmRef,receipt,releasedShows,reviewText,showKey,
  type Favourite,type FilmRef,type JournalChange,type Opinion} from "../core/sites/filmJournal";
import type {Shelf} from "../core/sites/movieShelf";
import {videoKey,type VideoRow} from "../core/communities/videoCatalogue";
import {useSocial} from "./socialContext";
import {Permissions} from "./Social";
import {HoverPoster} from "./FilmPage";
import "./filmJournal.css";

type Base={data:Shelf;videos:VideoRow[];now:number;change:(action:JournalChange)=>Promise<boolean>};
type Library=Base&{open:(row:VideoRow)=>void;query:string};
const folded=(s:string)=>s.normalize("NFC").toLocaleLowerCase("ru");
const empty:Opinion={stars:0,text:"",spoiler:false};
function validName(data:Shelf,name:string,old?:string){
  return !!name.trim()&&!data.collections?.some(c=>c.name!==old&&folded(c.name)===folded(name.trim()));
}
function CollectionForm({data,change,film,old,done}:{data:Shelf;change:Base["change"];film?:FilmRef;old?:string;done?:(name:string)=>void}){
  const [name,set]=useState(old??""),[busy,wait]=useState(false);
  const duplicate=!!name.trim()&&!validName(data,name,old);
  return <form className="fj-form" onSubmit={async e=>{
    e.preventDefault();
    if(busy||!name.trim()||duplicate)return;
    wait(true);
    const value=name.trim();
    const ok=await change(old?{op:"collection",name:old,rename:value}:{op:"collection",name:value,first:film});
    wait(false);
    if(ok){set("");done?.(value);}
  }}>
    <input required data-collection-title aria-label="Название коллекции" autoComplete="off" maxLength={48}
      placeholder="Например, на выходные" value={name} onChange={e=>set(e.target.value)}/>
    <button className="vh-action" data-create-collection disabled={busy||!name.trim()||duplicate}>{old?<Check size={16}/>:<Plus size={16}/>}{old?"Сохранить":film?"Создать и добавить":"Создать"}</button>
    {duplicate&&<small role="status">Такая коллекция уже есть</small>}
  </form>;
}

export function PersonalActions({data,change,row,videos}:Base&{row:VideoRow}){
  const [shown,toggle]=useState(false);
  const film=filmRef(row),ep=episodeOf(row);
  const lists=data.collections??[],count=lists.filter(l=>l.items.some(f=>f.cid===film.cid)).length;
  const on=!!ep&&!!data.shows?.some(s=>showKey(s)===showKey(ep));
  return <div className="fj-actions">
    <div className="vh-row">
      <button className="vh-action" data-collect aria-expanded={shown} onClick={()=>toggle(!shown)}>
        <FolderPlus size={17}/>{count?"В коллекциях · "+count:"В коллекцию"}</button>
      {ep&&<button className="vh-action" data-favourite-show aria-pressed={on}
        onClick={()=>void change({op:"favourite",on:!on,show:{...ep,seen:[...(releasedShows(videos,Date.now()).get(showKey(ep))?.keys()??[])]}})}>
        {on?<BellRing size={16}/>:<Bell size={16}/>}{on?"Уведомления включены":"Сообщать о сериях"}</button>}
    </div>
    {shown&&<div className="fj-menu">
      {lists.map(l=>{
        const has=l.items.some(f=>f.cid===film.cid);
        return <button type="button" key={l.name} aria-pressed={has} data-in-collection onClick={()=>void change({op:"collect",name:l.name,film,add:!has})}>
          {has?<Check size={17}/>:<Plus size={17}/>}<bdi>{l.name}</bdi><small>{l.items.length}</small></button>;
      })}
      <CollectionForm data={data} change={change} film={film}/>
      <small>Видео не скачивается. Обмен коллекциями — в настройках устройств.</small>
    </div>}
    {ep&&on&&<small role="status">Новые выпуски появятся в разделе «Новые серии» после обновления каталога.</small>}
  </div>;
}

function PublicReviews({row,saved}:{row:VideoRow;saved?:Opinion}){
  const s=useSocial();
  const [alias,name]=useState(""),[sharing,set]=useState(false),[busy,wait]=useState(false),[notice,say]=useState("");
  if(!s||!row.network)return null;
  const {mode,owner,view}=s,cid=row.clip.cid;
  const {entries,average}=audience(view.comments??[],cid);
  const mine=entries.find(c=>c.mine);
  const label=alias.trim()||mine?.alias;
  async function send(remove:boolean){
    if(busy||!remove&&(!saved||!label))return;
    wait(true);say("");
    try{
      await accountService.discovery(mode,owner.id,{op:"comment",cid,edit:mine?.key,alias:remove?"":label!,text:remove?"":reviewText(saved!)});
      set(false);
      say(remove?"Публикация отозвана. Полученные ранее копии могут остаться.":"Рецензия подписана. Передадим участникам с включённым обменом.");
    }catch{say("Проверьте доступность выпуска, подпись и лимит обсуждений. Личная запись сохранена отдельно.");}
    finally{wait(false);}
  }
  return <div className="fj-public">
    <div className="vh-row"><h3>Зрители AltNet</h3>{entries.length>0&&<strong className="fj-avg" data-audience>{average.toLocaleString("ru-RU",{maximumFractionDigits:1})} / 5 · {entries.length}</strong>}</div>
    {!view.talk?<details><summary>Как читать и публиковать рецензии</summary><Permissions/></details>:<>
      <small>{entries.length?"Одна оценка от каждого ключа за 72 часа.":"Здесь появятся оценки из вашего круга обмена."}</small>
      {(saved||mine)&&<div className="vh-row">
        {saved&&<button className="vc-name" data-share-review onClick={()=>set(!sharing)}>{sharing?"Отмена":mine?"Обновить публикацию":"Поделиться со зрителями"}</button>}
        {mine&&<button className="vc-name" data-withdraw-review disabled={busy} onClick={()=>void send(true)}>Отозвать публикацию</button>}
      </div>}
      {sharing&&saved&&<form className="fj-menu" onSubmit={e=>{e.preventDefault();void send(false);}}>
        <small>Публикуется сохранённая версия на 72 часа. Псевдоним связан с ключом ваших публикаций. Получатели могут сохранить копию.</small>
        <p dir="auto">{reviewText(saved)}</p>
        <input aria-label="Подпись рецензии" autoComplete="off" maxLength={32} placeholder={mine?.alias??"Псевдоним"} value={alias} onChange={e=>name(e.target.value)}/>
        <button className="vh-action" data-publish-review disabled={busy||!label}>Опубликовать для зрителей</button>
      </form>}
      {entries.map(c=><article key={c.key} data-film-review={c.mine?"mine":"peer"}>
        <strong><bdi>{c.alias}</bdi> · {c.stars}/5</strong> · <small>{c.mine?"Вы":c.author.slice(0,10)}</small>
        {c.spoiler?<details><summary>Показать спойлер</summary><p dir="auto">{c.text}</p></details>:c.text&&<p dir="auto">{c.text}</p>}
      </article>)}
    </>}
    {notice&&<p role="status">{notice}</p>}
  </div>;
}

export function FilmJournal({data,change,row}:Pick<Base,"data"|"change">&{row:VideoRow}){
  const saved=data.reviews?.find(f=>f.cid===row.clip.cid);
  const [draft,set]=useState<Opinion>(saved??empty),[busy,wait]=useState(false),[remove,ask]=useState(false);
  const dirty=draft.stars!==saved?.stars||draft.text.trim()!==saved?.text||draft.spoiler!==saved?.spoiler;
  async function save(clear=false){
    wait(true);
    const value=clear?null:{...draft,text:draft.text.trim(),spoiler:!!draft.text.trim()&&draft.spoiler};
    if(await change({op:"opinion",film:filmRef(row),value})){
      set(value??empty);ask(false);
    }
    wait(false);
  }
  return <section className="fj-desk">
    <div className="fj-edit">
      <div className="vh-row"><h3>Моё впечатление</h3><LockKeyhole size={15}/><small>Личная запись</small></div>
      <div className="fj-stars" role="group" aria-label="Моя оценка">
        {[1,2,3,4,5].map(n=><button type="button" key={n} aria-label={n+" из 5"} data-rate={n} aria-pressed={draft.stars===n}
          disabled={busy} onClick={()=>set({...draft,stars:n})}><Star size={26} fill={draft.stars>=n?"currentColor":"none"}/></button>)}
        <small>{["Оцените выпуск","Не понравилось","Слабо","Неплохо","Понравилось","В восторге"][draft.stars]}</small>
      </div>
      <textarea aria-label="Моя рецензия" placeholder="Чем запомнился фильм?" rows={3} maxLength={440} autoComplete="off" spellCheck={false}
        disabled={busy} value={draft.text} onChange={e=>set({...draft,text:e.target.value.replace(/[\r\n\t]/g," ")})}/>
      <div className="vh-row"><label><input type="checkbox" checked={draft.spoiler} disabled={busy||!draft.text.trim()} onChange={e=>set({...draft,spoiler:e.target.checked})}/> Есть спойлеры</label>
        <small>{draft.text.length} / 440</small></div>
      <div className="vh-row">
        <button className="vh-action vh-primary" data-save-opinion disabled={busy||!draft.stars||!dirty} onClick={()=>void save()}>
          {saved&&!dirty?<><Check size={15}/>Сохранено</>:"Сохранить для себя"}</button>
        {saved&&<button className="vc-name" disabled={busy} onClick={()=>remove?void save(true):ask(true)}>{remove?"Удалить личную запись?":"Удалить"}</button>}
        {remove&&<button className="vc-name" onClick={()=>ask(false)}>Отмена</button>}
      </div>
    </div>
    <PublicReviews row={row} saved={saved}/>
  </section>;
}

export function MyCollections({data,change,videos,query,open}:Library){
  const [picked,pick]=useState(""),[edit,rename]=useState(false),[remove,ask]=useState(false);
  const lists=data.collections??[],list=lists.find(l=>l.name===picked);
  const rows=new Map(videos.map(r=>[videoKey(r),r]));
  const matches=(s:string)=>folded(s).includes(folded(query));
  const items=list?.items??data.reviews??[];
  const result=items.filter(f=>matches(f.title)||matches(data.reviews?.find(r=>r.cid===f.cid)?.text??""));
  function choose(name:string){pick(name);rename(false);ask(false);}
  return <section className="vc fj-library" data-premiere-catalogue tabIndex={-1}>
    <header className="vc-head"><Layers size={26}/><div><h2>Мои коллекции</h2><small>В этом профиле · {lists.length} из 48</small></div>
      <CollectionForm data={data} change={change} done={choose}/></header>
    <div className="fj-lists">
      <button aria-pressed={!list} onClick={()=>choose("")}><Star size={18}/>Мои оценки <small>{data.reviews?.length??0}</small></button>
      {lists.map(l=><button key={l.name} data-collection aria-pressed={l===list} onClick={()=>choose(l.name)}>
        <Layers size={18}/><bdi>{l.name}</bdi><small>{l.items.length}</small></button>)}
    </div>
    <div className="vh-row">
      <h2 dir="auto">{list?.name??"Мои оценки"}</h2>
      {list&&<>
        <button className="vc-name" onClick={()=>{rename(!edit);ask(false);}}><PenLine size={15}/>{edit?"Отмена":"Переименовать"}</button>
        <button className="vc-name" onClick={()=>{ask(!remove);rename(false);}}><Trash2 size={15}/>{remove?"Отмена":"Удалить коллекцию"}</button>
      </>}
    </div>
    {edit&&list&&<CollectionForm data={data} change={change} old={list.name} done={choose}/>}
    {remove&&list&&<div className="vh-row"><p>Видео и оценки останутся.</p>
      <button className="vh-action" onClick={async()=>{if(await change({op:"collection",name:list.name,remove:true}))choose("");}}>Подтвердить удаление</button></div>}
    {!result.length&&<p>{query?"По запросу ничего нет.":list?"Откройте страницу фильма и выберите «В коллекцию».":"Сохраните оценку на странице фильма. Здесь появятся ваши рецензии."}</p>}
    <div className="vh-grid">
      {result.map(f=>{
        const row=rows.get(f.source+":"+f.cid);
        const rating=data.reviews?.find(r=>r.cid===f.cid);
        return <article key={f.cid} data-personal-film={f.cid}>
          {row?<button className="vh-open" onClick={()=>open(row)}>
            <span className="vh-cover"><HoverPoster row={row}/>{rating&&<span>★ {rating.stars} / 5</span>}</span><b dir="auto">{f.title}</b>
          </button>:<><strong dir="auto">{f.title}</strong><small>Выпуск недоступен в текущем каталоге{rating?" · ★ "+rating.stars:""}</small></>}
          {rating?.text&&(rating.spoiler?<details><summary>Мой спойлер</summary><p dir="auto">{rating.text}</p></details>:<p dir="auto">{rating.text}</p>)}
          {list?<button className="vc-name" onClick={()=>void change({op:"collect",name:list.name,film:f,add:false})}><X size={15}/>Из коллекции</button>:
            !row&&<button className="vc-name" onClick={()=>void change({op:"opinion",film:f,value:null})}>Удалить оценку</button>}
        </article>;
      })}
    </div>
  </section>;
}
export function EpisodeInbox({data,change,videos,now,query,open}:Library){
  const shows=data.shows??[];
  const matches=(s:string)=>folded(s).includes(folded(query));
  const alerts=episodeAlerts(videos,shows,now).filter(r=>matches(r.label));
  function read(updates:Favourite[]){void change({op:"ackEpisodes",shows:updates});}
  return <section className="vc fj-library" data-premiere-catalogue tabIndex={-1}>
    <header className="vc-head"><BellRing size={26}/><div><h2>Новые серии · {alerts.length}</h2>
      <small>Здесь собраны доступные выпуски выбранных сериалов. Отметки сохраняются на этом устройстве.</small></div>
      {!!alerts.length&&<button className="vh-action" onClick={()=>read(receipt(alerts))}><Check size={17}/>{query?"Отметить найденные":"Прочитать все"}</button>}
    </header>
    {!alerts.length&&<p>{query?"По запросу ничего нет.":shows.length?"Вы в курсе всех новых выпусков.":"Нажмите «Сообщать о сериях» на странице любимого сериала."}</p>}
    <div className="vh-grid">{alerts.map(row=><article key={videoKey(row)} data-episode-alert={row.clip.cid}>
      <button className="vh-open" onClick={()=>{read(receipt([row]));open(row);}}>
        <span className="vh-cover"><HoverPoster row={row}/><span>Сезон {row.episode!.season} · Серия {row.episode!.number}</span></span>
        <b dir="auto">{row.episode!.name}</b><bdi>{row.episode!.title}</bdi>
      </button>
      <div className="vh-row"><small dir="auto">{row.author}</small>
        <button className="vc-name" onClick={()=>read(receipt([row]))}><Check size={15}/>Прочитано</button></div>
    </article>)}</div>
    {!!shows.length&&<h2>Любимые сериалы</h2>}
    {shows.filter(s=>matches(s.name)).map(s=>{
      const row=videos.find(r=>r.episode&&showKey(episodeOf(r)!)===showKey(s));
      return <div key={showKey(s)} className="fj-sub">
        <button className="vc-name" disabled={!row} onClick={()=>row&&open(row)}><bdi>{s.name}</bdi>{row&&<ChevronRight size={16}/>}</button>
        <small>{row?.author??"Нет выпусков"} · {s.source.slice(0,10)}</small>
        <button className="vh-action" onClick={()=>void change({op:"favourite",show:s,on:false})}><Bell size={15}/>Отключить</button>
      </div>;
    })}
  </section>;
}
