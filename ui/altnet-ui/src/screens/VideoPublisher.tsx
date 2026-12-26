import {useEffect,useRef,useState,type ReactNode} from "react";
import {Clapperboard,ImagePlus,Play,Radio,Trash2} from "lucide-react";
import {buildPoster,pinPoster,type PosterFile} from "../core/communities/filmStudio";
import {accountService,type Profile,type ProfileView} from "../core/identity/accountService";
import {dimensions,libraryCapacity,makePoster,posterPixels,readVideo,type VideoDetails} from "../core/communities/videoEditions";
import type {NetworkView} from "../core/communities/catalogue";
import type {Clip,Shelf} from "../core/sites/movieShelf";
import {parseSiteRoot} from "../core/sites/siteCid";
import {videoGenres} from "../core/communities/waveList";
import type {FrameChoice} from "../core/communities/videoFrames";
import {frameSize,readCinema} from "../core/communities/cinemaArt";
import {drawArt} from "../core/communities/videoArtwork";
import MovieCover from "./MovieCover";

type Props={profile:Profile;owner:ProfileView;view:NetworkView;data:Shelf};
export function VideoPoster({cover,cid,wide=false}:{cover?:string;cid:string;wide?:boolean}){
  const [posterWidth,posterHeight]=cover?.startsWith("p3.")?frameSize(true):dimensions(wide,cover);
  const ref=useRef<HTMLCanvasElement>(null);
  useEffect(()=>{
    if(!cover||!ref.current)return;
    const ctx=ref.current.getContext("2d")!;
    const img=ctx.createImageData(posterWidth,posterHeight);
    if(cover.startsWith("b3.")||cover.startsWith("p3.")){
      readCinema(cover,cover.startsWith("p3."),img.data);
      ctx.putImageData(img,0,0);
      return;
    }
    const raw=posterPixels(cover,wide);
    if(cover.startsWith("b2."))drawArt(img.data,raw,wide);
    else for(let i=0;i<posterWidth*posterHeight;i++){
      const colour=(raw[48+(i>>1)]>>((i&1)*4))&15;
      img.data.set(raw.subarray(colour*3,colour*3+3),4*i);
      img.data[4*i+3]=255;
    }
    ctx.putImageData(img,0,0);
  },[cover,wide,posterWidth,posterHeight]);
  return cover?<canvas aria-hidden="true" ref={ref} className="vc-poster" width={posterWidth} height={posterHeight}/>:<MovieCover cid={cid}/>;
}
function address(input:string){
  try{return parseSiteRoot(input.trim().replace(/^ipfs:\/\//,"").replace(/\/$/,"")).toString();}
  catch{return "";}
}
export function PublishVideo({profile,owner,view,data,clip,frames}:{clip:Clip;frames?:FrameChoice[]}&Props){
  const form=useRef<HTMLDetailsElement>(null);
  const old=view.library?.find(v=>v.cid===clip.cid);
  const [stamp,version]=useState(old?.issued??view.withdrawn?.[clip.cid]??0);
  const [alias,name]=useState(old?.alias??view.channel?.alias??view.own?.alias??"");
  const [title,rename]=useState(old?.video.title??clip.title.slice(0,80));
  const [description,describe]=useState(old?.video.description??"");
  const [date,setDate]=useState(()=>{
    const ms=old?.video.premiere;
    return ms?new Date(ms-new Date(ms).getTimezoneOffset()*60000).toISOString().slice(0,16):"";
  });
  const [genre,choose]=useState(old?.video.genre??"");
  const [credits,setCredits]=useState(old?.video.cast?.join(", ")??"");
  const cast=credits.split(",").map(s=>s.trim()).filter(Boolean);
  const badCast=cast.length>12||cast.join(", ").length>200||cast.some(s=>s.length>48)||
    new Set(cast.map(s=>s.normalize("NFC").toLocaleLowerCase("ru"))).size!==cast.length;
  const [custom,setCustom]=useState<Blob>();
  const [full,prepare]=useState<PosterFile>();
  const [keepPoster,keep]=useState(!!old?.video.poster);
  const [excerpt,cut]=useState(String(old?.video.excerpt??""));
  const request=useRef<AbortController|null>(null);
  useEffect(()=>()=>request.current?.abort(),[]);
  const [sendFrames,allow]=useState(!!old?.video.stills?.length);
  const [cover,paint]=useState(old?old.video.cover:frames?.[0]?.cover);
  const stills=old?.video.stills??[...new Set((frames??[]).filter(f=>f.cover!==cover)
    .sort((a,b)=>a.at-b.at).flatMap(f=>f.still?[f.still]:[]))].slice(0,2);
  const original=custom??frames?.find(f=>f.cover===cover)?.poster;
  const [trailer,pick]=useState(old?.video.trailer??"");
  const ep=old?.video.episode;
  const [episodic,toggle]=useState(!!ep),[series,setSeries]=useState(ep?.name??"");
  const [season,setSeason]=useState(String(ep?.season??1)),[number,setNumber]=useState(String(ep?.number??1));
  const [renew,extend]=useState(!!old?.renewUntil&&old.renewUntil>Date.now());
  const [busy,wait]=useState(false),[note,tell]=useState(""),[remove,confirm]=useState(false);
  const sample=address(trailer);
  const badTrailer=!!trailer.trim()&&(!sample||sample===clip.cid);
  const scheduled=date?new Date(date).getTime():0;
  const badDate=!!date&&(!Number.isFinite(scheduled)||scheduled<=0||scheduled>Date.now()+(renew?30:3)*86400000);
  const valid=(!excerpt||/^\d{1,5}$/.test(excerpt)&&Number(excerpt)<86400)&&!badCast&&!badDate&&!!alias.trim()&&!!title.trim()&&!badTrailer&&(!episodic||!!series.trim()&&
    Number.isInteger(+season)&&+season>0&&+season<=99&&Number.isInteger(+number)&&+number>0&&+number<=999);
  const choices=[...new Map([...data.history,...data.saved].filter(i=>i.kind!=="music"&&i.cid!==clip.cid).map(c=>[c.cid,c])).values()];
  function chooseCover(value?:string,input?:Blob){
    prepare(undefined);keep(false);paint(value);setCustom(input);
  }
  async function prepareFull(){
    if(!original||busy)return;
    const controller=request.current=new AbortController();
    wait(true);tell("");
    try{
      const pack=await buildPoster(original,profile,controller.signal);
      controller.signal.throwIfAborted();
      prepare(pack);
    }catch{if(!controller.signal.aborted)tell("Не удалось подготовить постер. Выберите другое изображение или оставьте миниатюру.");}
    finally{wait(false);}
  }
  async function poster(file:File){
    wait(true);tell("");
    try{chooseCover(await makePoster(file),file);}
    catch{tell("Обложка не прошла проверку. Выберите другое изображение PNG или JPEG.");}
    finally{wait(false);}
  }
  async function submit(withdraw:boolean){
    if(busy||(!withdraw&&!valid))return;
    if(withdraw&&!remove){confirm(true);return;}
    wait(true);tell("");
    const video:VideoDetails|null=withdraw?null:{
      title:title.trim(),description:description.trim(),genre,short:clip.kind==="short",
      ...(cast.length?{cast}:{}),
      ...(excerpt?{excerpt:Number(excerpt)}:{}),
      ...(full?{poster:full.root}:keepPoster&&old?.video.poster?{poster:old.video.poster}:{}),
      ...(cover&&sendFrames&&stills.length?{stills}:{}),
      ...(date?{premiere:scheduled}:{}),
      ...(sample?{trailer:sample}:{}),...(cover?{cover}:{}),
      ...(episodic?{episode:{name:series.trim(),season:+season,number:+number}}:{})
    };
    try{
      if(video&&full){
        readVideo(video,clip.cid);
        const snapshot=accountService.getSnapshot();
        if(snapshot.profiles?.[profile]?.id!==owner.id||
            snapshot.reputation?.[profile]?.some(m=>m.mark!=="trusted"&&[clip.cid,full.root,video.trailer].includes(m.id)))throw Error();
        try{await pinPoster(full,profile);}
        catch{tell("Не удалось закрепить постер. Проверьте квоту в сетевом центре или уберите большой постер.");return;}
      }
      const result=await accountService.discovery(profile,owner.id,{op:"video",cid:clip.cid,issued:stamp,video,alias:alias.trim(),renew});
      version(result.view.library?.find(f=>f.cid===clip.cid)?.issued??result.view.withdrawn?.[clip.cid]??0);
      confirm(false);
      tell(withdraw?"Выпуск снят. Отзыв уйдёт при следующем обмене.":result.view.links.length?
        "Выпуск подписан. Он появится у участников после обмена.":"Выпуск подписан. Для отправки настройте обмен каталогом в «Путешествиях».");
    }catch(error){
      const reason=error instanceof Error?error.message:"";
      tell(/^(Этот номер|Выпуск уже|Сократите|Нет свободных|Проверьте дату|Проверьте поле|Проверьте отметки)/.test(reason)?reason:
        "Не удалось изменить канал. Проверьте поля, доступность профиля и свободное место. Ссылки и управляющие символы в тексте запрещены.");
    }finally{wait(false);}
  }
  if(!owner.primary)return <p>Публиковать видео можно с основного устройства.</p>;
  return <details className="vc-form" ref={form} data-video-publish onToggle={()=>{if(!form.current?.open)confirm(false);}}>
    <summary><Clapperboard size={17}/>{old?"Изменить выпуск":"Добавить в видеоканал"}</summary>
    <div className="vc-editor">
      <fieldset disabled={busy}>
        <label>Псевдоним канала<input data-video-alias autoComplete="off" maxLength={32} value={alias} onChange={e=>name(e.target.value)}/></label>
        <label>Название выпуска<input maxLength={80} value={title} onChange={e=>rename(e.target.value)}/></label>
        <label>Описание<textarea data-video-description rows={3} maxLength={360} placeholder="О чём эта история?" value={description}
          onChange={e=>describe(e.target.value.replace(/[\r\n]+/g," "))}/></label>
        <label>В ролях<input data-film-cast maxLength={200} autoComplete="off" placeholder="Имена через запятую" value={credits} onChange={e=>setCredits(e.target.value)}/></label>
        {badCast&&<small role="alert">Укажите до 12 разных имён по 48 символов, всего до 200 символов.</small>}
        <label>Жанр<select value={genre} onChange={e=>choose(e.target.value)}><option value="">Не указан</option>
          {Object.entries(videoGenres).map(([id,t])=><option key={id} value={id}>{t}</option>)}</select></label>
        <label className="vc-check"><input type="checkbox" checked={episodic} onChange={e=>toggle(e.target.checked)}/>Эпизод сериала</label>
        {episodic&&<div className="vc-episode">
          <label>Сериал<input value={series} maxLength={32} onChange={e=>setSeries(e.target.value)}/></label>
          <label>Сезон<input type="number" min={1} max={99} value={season} onChange={e=>setSeason(e.target.value)}/></label>
          <label>Серия<input type="number" min={1} max={999} value={number} onChange={e=>setNumber(e.target.value)}/></label>
        </div>}
      </fieldset>
      <fieldset disabled={busy}>
        <div className="vc-preview"><VideoPoster cid={clip.cid} cover={cover}/><bdi>{title}</bdi></div>
        {!!frames?.length&&<div className="vh-frames" data-auto-frames>
          <strong>Кадры из видео</strong>
          <div>{frames.map(({cover:frame,at},i)=><button type="button" key={frame} data-frame-choice={i}
            aria-pressed={cover===frame} onClick={()=>chooseCover(frame)}>
            <VideoPoster cid={clip.cid} cover={frame}/>
            <span>{i===0?"Выбор AltNet · ":""}{Math.floor(at/60)}:{String(Math.floor(at)%60).padStart(2,"0")}</span>
          </button>)}</div>
          <small>Проверьте, что в кадре нет личных данных. Другие кадры можно отдельно разрешить для превью.</small>
        </div>}
        <label><span><ImagePlus size={16}/> Обложка · 16∶9</span>
          <input type="file" accept="image/png,image/jpeg" aria-label="Обложка выпуска" onChange={e=>{
            const file=e.target.files?.[0];e.target.value="";if(file)void poster(file);
          }}/></label>
        {cover&&<button className="vh-action" onClick={()=>chooseCover()}>Убрать обложку</button>}
        {cover&&(full||keepPoster||original)&&<div className="cf-quality">
          {full||keepPoster?<><strong data-poster-prepared>{full?"Постер · "+full.width+" × "+full.height+" · "+Math.ceil(full.car.length/1024)+" КиБ":"Постер опубликован"}</strong>
            <button type="button" className="vc-name" onClick={()=>{prepare(undefined);keep(false);}}>Оставить только обложку</button></>:
            <button type="button" data-prepare-poster className="vh-action" onClick={()=>void prepareFull()}>Подготовить большой постер</button>}
          <small>Публикуется весь кадр без обрезки, до 1920 пикселей. Постер закрепляется отдельно при отправке. Удалить его можно в сетевом центре, даже если выпуск снят или не подписан.</small>
          {full&&<img src={full.url} alt="Полный постер перед публикацией"/>}
        </div>}
        {!!cover&&!!stills.length&&<div className="vc-stills">
          <label className="vc-check"><input type="checkbox" data-allow-stills checked={sendFrames} onChange={()=>allow(!sendFrames)}/>Показывать превью при наведении</label>
          <div>{stills.map(still=><VideoPoster key={still} cid={clip.cid} cover={still}/>)}</div>
          <small>Эти кадры будут доступны вместе с обложкой, если вы включите превью.</small>
        </div>}
        <label>Начало видеопревью, сек.
          <input data-preview-at type="number" placeholder="Автоматически" min="0" max="86399" step="1" value={excerpt} onChange={e=>cut(e.target.value)}/>
          <small>До 10 секунд без звука из доступной записи. Зритель запускает фрагмент вручную.</small>
        </label>
        <label>Трейлер в AltNet<input placeholder="CID или ipfs://…" autoComplete="off" spellCheck={false} value={trailer} maxLength={160} onChange={e=>pick(e.target.value)}/></label>
        {!!choices.length&&<select aria-label="Трейлер из видеотеки" value={choices.some(v=>v.cid===sample)?sample:""} onChange={e=>pick(e.target.value)}>
          <option value="">Из истории и сохранённых</option>{choices.map(v=><option key={v.cid} value={v.cid}>{v.title}</option>)}</select>}
        {badTrailer&&<small role="alert">Укажите другую видеозапись AltNet. Внешние ссылки запрещены.</small>}
      </fieldset>
    </div>
    <label className="vc-date">Премьера по местному времени<input disabled={busy} type="datetime-local" value={date} onChange={e=>setDate(e.target.value)}/></label>
    {badDate&&<small role="alert">Выберите дату в пределах {renew?"30 дней":"трёх дней или разрешите продление до 30 дней"}.</small>}
    <p>Без даты выпуск доступен сразу. Выберите дату в пределах {renew?"30 дней":"3 дней"}. Афиша и CID появятся сразу. До премьеры плеер предложит только трейлер, но по CID запись можно открыть раньше.</p>
    <p>Выпуск и ссылка на трейлер открыты для сети на 3 дня. Псевдоним, обложка, превью, имена актёров и описание будут видны за пределами контактов. Подпись общая с каталогом и комментариями этого профиля. У участников могут остаться копии.</p>
    <label className="vc-check"><input type="checkbox" checked={renew} onChange={e=>extend(e.target.checked)}/>Разрешить продление до 30 дней при открытом профиле</label>
    <div className="vh-row">
      <button className="vh-action vh-primary" data-video-submit disabled={busy||!valid||remove} onClick={()=>void submit(false)}>{old?"Сохранить выпуск":"Опубликовать выпуск"}</button>
      {old&&<button className="vh-action" disabled={busy} onClick={()=>void submit(true)}><Trash2 size={15}/>{remove?"Подтвердить снятие":"Снять выпуск"}</button>}
      {remove&&<button className="vh-action" onClick={()=>confirm(false)}>Отмена</button>}
    </div>
    {note&&<p role="status">{note}</p>}
  </details>;
}
function ChannelEditor({profile,owner,view}:Props){
  const old=view.brand;
  const [name,rename]=useState(old?.alias||view.channel?.alias||"");
  const [bio,describe]=useState(old?.art?.bio??"");
  const [banner,paint]=useState(old?.art?.banner);
  const [featured,pin]=useState(old?.art?.featured??"");
  const [renew,extend]=useState(!!old?.renewUntil&&old.renewUntil>Date.now());
  const [busy,wait]=useState(false),[note,tell]=useState(""),[remove,confirm]=useState(false);
  const [stamp,version]=useState(old?.issued??0);
  if(!owner.primary)return null;
  const choices=view.channel?.films??[];
  async function picture(file:File){
    wait(true);tell("");
    try{paint(await makePoster(file,true));}
    catch{tell("Не удалось обработать баннер. Выберите изображение PNG или JPEG.");}
    finally{wait(false);}
  }
  async function submit(reset=false){
    if(busy)return;
    if(reset&&!remove){confirm(true);return;}
    wait(true);tell("");
    try{
      const result=await accountService.discovery(profile,owner.id,{op:"branding",issued:stamp,alias:name.trim(),renew,
        art:reset?null:{bio:bio.trim(),...(banner?{banner}:{}),...(featured?{featured}:{})}});
      version(result.view.brand!.issued);
      if(reset){describe("");paint(undefined);pin("");extend(false);}
      confirm(false);
      tell(reset?"Оформление снято. Выпуски сохранены.":"Оформление подписано. Обновится у зрителей при следующем обмене.");
    }catch{tell("Проверьте название, описание без ссылок и выбранный выпуск. Если канал изменился, откройте его заново.");}
    finally{wait(false);}
  }
  return <details className="vc-form" data-channel-art onToggle={e=>{if(!e.currentTarget.open)confirm(false);}}>
    <summary><ImagePlus size={18}/>Оформление канала</summary>
    <div className="vc-editor">
      <fieldset disabled={busy}>
        <label>Название канала<input maxLength={32} value={name} onChange={e=>rename(e.target.value)}/></label>
        <label>О канале<textarea rows={3} maxLength={220} value={bio} onChange={e=>describe(e.target.value.replace(/[\r\n]+/g," "))}/></label>
        <label>Закреплённое видео<select value={featured} onChange={e=>pin(e.target.value)}>
          <option value="">Не закреплять</option>
          {choices.map(r=><option key={r.cid} value={r.cid}>{r.video.title}</option>)}
          {featured&&!choices.some(v=>v.cid===featured)&&<option disabled value={featured}>Выпуск недоступен</option>}
        </select></label>
      </fieldset>
      <fieldset disabled={busy}>
        <div className="vc-banner">{banner&&<VideoPoster cid="" cover={banner} wide/>}</div>
        <label>Баннер · 5∶1<input type="file" aria-label="Баннер канала" accept="image/png,image/jpeg"
          onChange={e=>{const f=e.target.files?.[0];e.target.value="";if(f)void picture(f);}}/></label>
        {banner&&<button className="vh-action" onClick={()=>paint(undefined)}>Убрать баннер</button>}
      </fieldset>
    </div>
    <p>Видно другим участникам сети. В каталог передаются имя, описание, миниатюра баннера и ссылка на закреплённый выпуск. Изображение обрезается по центру.</p>
    <label className="vc-check"><input type="checkbox" checked={renew} onChange={e=>extend(e.target.checked)}/>Продлевать оформление до 30 дней при открытом профиле</label>
    {old?.art&&<small>Оформление {old.issued+259200000>Date.now()?"до "+new Date(old.issued+259200000).toLocaleString("ru-RU"):"истекло"}</small>}
    <div className="vh-row">
      <button className="vh-action vh-primary" disabled={busy||!name.trim()||remove||!choices.length} onClick={()=>void submit()}>Сохранить оформление</button>
      {old?.art&&<button className="vh-action" disabled={busy} onClick={()=>void submit(true)}>{remove?"Подтвердить сброс":"Сбросить оформление"}</button>}
      {remove&&<button className="vh-action" onClick={()=>confirm(false)}>Отмена</button>}
    </div>
    {note&&<p role="status">{note}</p>}
  </details>;
}
export function MyVideos({query,open,download,...props}:Props&{query:string;open:(cid:string)=>void;download:(items:Clip[])=>ReactNode}){
  const rows=props.view.library??[];
  const reserved=Object.keys(props.view.withdrawn??{}).length;
  const items=rows.filter(r=>[r.video.title,r.video.episode?.name,r.video.description,r.cid].join(" ").toLocaleLowerCase("ru").includes(query));
  return <section className="vc" aria-label="Мои выпуски">
    <div className="vc-head"><Radio size={26}/><div>
      <small>ВИДЕОКАНАЛ · {rows.length} из {libraryCapacity}</small><h2>{props.view.channel?.alias??"Мои выпуски"}</h2>
      {reserved>0&&<p>Зарезервировано под отзывы · {reserved}. Свободно мест · {libraryCapacity-rows.length-reserved}. Место освободится не позднее чем через три дня.</p>}
      <p>Откройте видео и выберите «Добавить в видеоканал». Выпуски хранятся отдельно от трёх избранных материалов визитки.</p>
      <p>{props.view.links.length?"Обмен включён · устройств "+props.view.links.length:"Для передачи выберите устройство в «Путешествиях» → «Публикации» → «Обмен каталогом»."}</p>
    </div></div>
    {!!(props.view.channel||props.view.brand)&&<ChannelEditor {...props}/>}
    {!items.length&&<p>{query?"Ничего не найдено.":"Начните с кнопки «Добавить медиа» или откройте запись по ссылке."}</p>}
    {items.map(row=>{
      const v=row.video,ep=v.episode,clip:Clip={cid:row.cid,title:v.title,kind:v.short?"short":"film"};
      const until=row.issued+259200000;
      return <article className="vc-owned" key={row.cid} data-owned-video={row.cid}>
        <div className="vc-preview"><VideoPoster cid={row.cid} cover={v.cover}/></div>
        <div><small>{until>Date.now()?"В каталоге до "+new Date(until).toLocaleString("ru-RU"):"Публикация истекла"}{row.renewUntil&&row.renewUntil>Date.now()?" · продление до "+new Date(row.renewUntil).toLocaleDateString("ru-RU"):""}</small>
          <h3 dir="auto">{ep&&ep.name+" · "+ep.season+"×"+ep.number+" · "}{v.title}</h3>
          <p dir="auto">{v.description}</p><div className="vh-row"><button className="vh-action" onClick={()=>open(row.cid)}><Play size={15}/>Смотреть</button>{download([clip])}</div>
        </div>
        <PublishVideo {...props} clip={clip}/>
      </article>;
    })}
  </section>;
}
