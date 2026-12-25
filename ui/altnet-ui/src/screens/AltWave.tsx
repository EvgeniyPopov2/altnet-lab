import {useLayoutEffect,useMemo,useRef,useState} from "react";
import {ArrowLeft,ChevronDown,Clapperboard,ListMusic,Play,Radio} from "lucide-react";
import type {ProfileView} from "../core/identity/accountService";
import type {ReputationEntry} from "../core/identity/reputation";
import type {PublicSource} from "../core/communities/catalogue";
import {playable,type QueueClip} from "../core/communities/travel";
import {filterWave,genreOf,station,waveLibrary,type WaveRequest} from "../core/communities/subscriptions";
import {genres,videoGenres,waveTracks} from "../core/communities/waveList";
import type {Shelf,Change,MediaKind} from "../core/sites/movieShelf";
import {album,moods} from "../core/communities/album";
import AlbumArt from "./AlbumArt";
import "./altWave.css";

type Props={download?:(tracks:QueueClip[])=>React.ReactNode;owner:ProfileView;data:Shelf;marks:ReputationEntry[];sources:PublicSource[];kind:MediaKind;
  change:(action:Change)=>void;play:(items:QueueClip[],index:number)=>void};
const modes={
  mine:"Своя волна",following:"Из подписок",discover:"Открытия",saved:"Любимое",channel:"По каналам"
};
const notes={
  mine:"Новые и знакомые записи из каналов и вашей коллекции.",
  following:"Сначала новинки авторов, на которых вы подписаны.",
  discover:"Каналы вне подписок. Сохранённые записи сюда не попадают.",
  saved:"Только ваши сохранённые ссылки. Для воспроизведения нужен доступ к записи.",
  channel:"Слушайте или смотрите один канал. Метку сообщества указывает автор."
};

export default function AltWave({download,owner,data,marks,sources,kind,play,change}:Props){
  const [mode,choose]=useState<WaveRequest["mode"]>("mine"),[genre,select]=useState("");
  const [channel,pick]=useState(""),[warm,prepare]=useState(false);
  const [mood,feel]=useState(""),[artist,visit]=useState("");
  const music=kind==="music";
  const media=useMemo(()=>waveLibrary(owner,sources,marks,data,kind),[owner,sources,marks,data,kind]);
  const channels=Array.from(new Map(media.filter(m=>m.source).map(m=>[m.source+":"+(m.tag??""),m])));
  const selected=channels.find(([key])=>key===channel)??(!channel?channels[0]:undefined);
  const request:WaveRequest={kind,mode,warm,...(mode==="channel"?{source:selected?.[1].source,tag:selected?.[1].tag}:{})};
  const options=filterWave(media,data,{...request,mood});
  const labels=music?genres:videoGenres;
  const available=new Set(options.map(m=>genreOf(m.clip.title,m.tag)));
  const count=new Set(options.filter(m=>!genre||genreOf(m.clip.title,m.tag)===genre).map(m=>m.clip.cid)).size;
  const authors=sources.filter(s=>s.wave&&s.issued>Date.now()-259200000&&
    !marks.some(m=>m.id===s.id&&m.mark!=="trusted")).sort((a,b)=>Number(data.following.includes(b.id))-Number(data.following.includes(a.id))||b.issued-a.issued);
  const [showMore,expand]=useState(false);
  const [issue,warn]=useState("");
  const start=()=>{
    const items=station(owner,sources,marks,data,[],{...request,genre,mood});
    if(items.length)play(items,0);
    else warn("Состав изменился. Выберите другой жанр или канал.");
  };
  const focus=music&&artist;
  const page=useRef<HTMLElement>(null);
  useLayoutEffect(()=>{
    if(focus)page.current?.scrollIntoView({block:"start"});
  },[focus]);
  return <section ref={page} className="aw-wrap" aria-label="AltWave">
    {focus?<div className="aw-row">
      <button className="vh-action" onClick={()=>visit("")}><ArrowLeft size={16}/>К моей волне</button>
      {!authors.some(a=>a.id===artist)&&<p role="status">Объявление автора больше недоступно.</p>}
    </div>:<div className="so-radio aw-panel">
      <div className="aw-lead">
        <small>{music?<Radio size={17}/>:<Clapperboard size={17}/>} ALT / WAVE · {music?"МУЗЫКА":kind==="short"?"КЛИПЫ":"КИНО"}</small>
        <h2>{mood?moods[mood as keyof typeof moods]:genre?Object.entries(labels).find(([key])=>key===genre)?.[1]:modes[mode]}</h2>
        <p>{notes[mode]} {count?"В эфире · "+count:""}</p>
      </div>
      <button className="tr-play aw-play" onClick={start} disabled={!count} aria-label={music?"Включить радио":"Включить видеопоток"}>
        <Play size={17} fill="currentColor"/>{music?"Включить радио":"Смотреть подряд"}</button>
      <div className="aw-dial">
        <div className="aw-modes">{(Object.keys(modes) as WaveRequest["mode"][]).map(k=>
          <button key={k} aria-pressed={mode===k} onClick={()=>{choose(k);select("");feel("");warn("");}}>{modes[k]}</button>)}</div>
        {music&&<div className="aw-moods" role="group" aria-label="По настроению">
          {Object.entries(moods).map(([m,title])=>{
            const hits=new Set(filterWave(media,data,{...request,mood:m}).map(v=>v.clip.cid)).size;
            return <button key={m} aria-pressed={mood===m} disabled={!hits&&m!==mood} onClick={()=>{feel(mood===m?"":m);select("");warn("");}}>
              <span aria-hidden="true"/>{title}<small>{hits}</small></button>;
          })}
        </div>}
        <div className="aw-pick">
          {mode==="channel"&&<label>Канал<select value={selected?.[0]??""} onChange={e=>{pick(e.target.value);select("");feel("");}}>
            {!selected&&<option value="">Выберите канал</option>}
            {channels.map(([key,m])=><option key={key} value={key}>{m.author} {m.tag?"#"+m.tag:""} · {m.source.slice(0,8)}</option>)}
          </select></label>}
          <label>Жанр<select value={genre} onChange={e=>{select(e.target.value);warn("");}} data-wave-genre>
            <option value="">Все жанры</option>
            {Object.entries(labels).map(([k,label])=><option key={k} value={k} disabled={!available.has(k)}>{label}{available.has(k)?"":" · пока нет"}</option>)}
          </select></label>
          <label className="aw-prep"><input type="checkbox" checked={warm} onChange={e=>prepare(e.target.checked)}/>Готовить следующую запись</label>
        </div>
        {warm&&<p>При хорошем соединении заранее запросим одно оглавление. Расходуется трафик выбранного профиля.</p>}
        {!count?<p role="status">{!media.length?"Добавьте записи из каналов или откройте ссылку на публикацию AltNet.":mode==="following"?"Подпишитесь на автора в «Путешествиях» или смените жанр.":mode==="saved"?"Сохраните ссылку в плеере или смените жанр.":"Здесь пока нет записей. Смените канал или жанр."}</p>:
          <p>{count===1?"Пока одна запись. После окончания она повторится.":"Очередь пополняется сама. Остановить её можно в плеере."} {data.interests?.personal===false?"Персонализация выключена.":"Рекомендации рассчитываются на устройстве."}</p>}
        {issue&&<p role="status">{issue}</p>}
      </div>
    </div>}
    {music&&!!authors.length&&<div className="aw-authors"><h3><ListMusic size={19}/>{focus?"Страница исполнителя":"Авторские плейлисты"}</h3>
      {(focus?authors.filter(a=>a.id===artist):authors.slice(0,showMore?128:4)).map(s=>{
        const mix=s.wave!,following=data.following.includes(s.id);
        const tracks=waveTracks(mix).map(c=>({...c,sourceId:s.id,network:true})).filter(c=>playable(c,owner,marks,data,sources));
        if(!tracks.length)return focus?<p key={s.id}>У автора сейчас нет доступных треков.</p>:null;
        const copy=data.playlists?.find(l=>l.name.toLowerCase()===mix.name.toLowerCase());
        const unchanged=!!copy&&data.playlists?.some(l=>l.mood===mix.mood&&l.cover===mix.cover&&l.items.length===tracks.length&&
          l.items.every((c,i)=>c.cid===tracks[i].cid&&c.title===tracks[i].title));
        let name=mix.name;
        for(let i=2;data.playlists?.some(l=>l.name.toLowerCase()===name.toLowerCase());i++)
          name=mix.name.slice(0,42).replace(/[\uD800-\uDBFF]$/,"")+" · "+i;
        return <article key={s.id} data-wave-author={s.id}>
          <div className={"aw-info"+(focus?" aw-hero":"")}><AlbumArt cid={tracks[0].cid} cover={mix.cover}/><div>
            {focus?<h2 dir="auto">{s.alias}</h2>:<button className="aw-artist" onClick={()=>visit(s.id)} aria-label={"Исполнитель "+s.alias}><bdi>{s.alias}</bdi> ↗</button>}
            <strong dir="auto">{mix.name}</strong>
            <small>{mix.mood&&moods[mix.mood as keyof typeof moods]+" · "}{s.id.slice(0,10)} · {tracks.length} тр. {mix.genre&&" · "+genres[mix.genre as keyof typeof genres]}</small></div></div>
          {focus&&<details className="aw-key"><summary>Подпись канала <ChevronDown size={14}/></summary><p>Псевдоним выбирает автор подборки. Подпись подтверждает канал, личность исполнителя не проверена.<br/><small dir="ltr">{s.id}</small></p></details>}
          <div className="aw-row">
            <button className={focus?"vh-action vh-primary":"vh-action"} onClick={()=>play(tracks,0)}><Play size={15}/>Слушать подборку</button>
            <button className="vh-action" aria-pressed={following} onClick={()=>change({op:"follow",id:s.id,value:!following})}>{following?"Отписаться от автора":"Следить за автором"}</button>
            <button className="vh-action" disabled={unchanged}
              onClick={()=>change({op:"mix",name,items:tracks,...album(mix)})}>{unchanged?"Копия сохранена":copy?"Сохранить новую версию":"Сохранить копию"}</button>
            {focus&&download?.(tracks)}
          </div>
          {focus?<div className="aw-tracks">{tracks.map((t,i)=><button key={t.cid} className="vh-action" onClick={()=>play(tracks,i)}>
            <Play size={14}/><small>{String(i+1).padStart(2,"0")}</small><bdi>{t.title}</bdi></button>)}</div>:
          <details><summary>Состав <ChevronDown size={14}/></summary><ol>{tracks.map(c=><li key={c.cid}>{c.title}</li>)}</ol>
            <p>Подписка покажет следующие публикации автора. Копия сохранит текущие ссылки, без файлов и обновлений.</p></details>}
        </article>;
      })}
      {!focus&&authors.length>4&&<button className="vh-action" onClick={()=>expand(!showMore)}>{showMore?"Скрыть подборки":"Все подборки"}</button>}
    </div>}
  </section>;
}
