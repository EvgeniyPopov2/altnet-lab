import {useEffect,useRef,useState} from "react";
import {ArrowLeft,ArrowRight,ImagePlus,Plus,Trash2,X} from "lucide-react";
import {accountService,type Profile} from "../../core/identity/accountService";
import {CoverPicker} from "./StoryCover";
import MusicEditor from "./StoryMusicEditor";
import Music from "./StoryMusicLibrary";
import {blankSlide,melodies,themes,type Draft} from "../../core/identity/storySeries";
import {catalog} from "../../core/identity/stickerCatalog";
import {CdrError,prepareMessage,storyPicture} from "../../core/security/cdr";
import {prepareSeries,publishStory} from "../../core/identity/dialogSync";
import {selectSubject} from "../../core/identity/selectSubject";
import {sourceImage} from "./stickerSource";
import {stickerUrl} from "./stickerImages";
import {Frame,Player} from "./StoryPlayer";
import type {Pair,Moment} from "../../core/identity/dialog";
import MessageRecorder from "./MessageRecorder";

type Props={profile:Profile;to:Pair;name:string;mine?:Moment;audience?:Pair[];onBusy?:(busy:boolean)=>void;done:(text:string)=>void};
export default function Composer({profile,to,name,mine,done,audience,onBusy}:Props){
  const [react,allowReact]=useState(mine?.access?.react??true),[reply,allowReply]=useState(mine?.access?.reply??true);
  const [progress,step]=useState(""),[archive,keep]=useState(false),[busy,wait]=useState(false),[error,hint]=useState("");
  const input=useRef<HTMLInputElement>(null),song=useRef<HTMLInputElement>(null),job=useRef<AbortController|null>(null);
  const [cover,design]=useState(mine?.cover??{title:"",theme:0,icon:0});
  const [pinned,pin]=useState(false),[music,library]=useState(false);
  const [status,title]=useState(mine?.status??""),[advanced,expand]=useState(false),[preview,watch]=useState(false);
  const [draft,set]=useState<Draft>({slides:[{...blankSlide(),text:mine?.series?"":mine?.story??""}],volume:40,melody:0});
  const [index,show]=useState(0),[before,remember]=useState<File>();
  const [source,trim]=useState<File>();
  const duration=draft.slides.reduce((n,s)=>n+s.seconds,0);
  const {slides}=draft,row=slides[index],file=row.asset;
  const existing=mine&&(mine.asset||mine.story||mine.status||mine.series);
  const patch=(change:Partial<Draft>)=>set(old=>({...old,...change}));
  const edit=(change:Partial<typeof row>)=>set(d=>({...d,slides:d.slides.map((s,i)=>i===index?{...s,...change}:s)}));
  const select=(n:number)=>{show(n);remember(undefined);watch(false);hint("");};
  function move(n:number){
    const copy=[...slides];
    copy.splice(n,0,...copy.splice(index,1));patch({slides:copy});select(n);
  }
  useEffect(()=>()=>job.current?.abort(),[]);
  async function task(label:string,fn:(signal:AbortSignal)=>Promise<void>){
    if(job.current)return;
    const ctl=new AbortController(),lock=accountService.uploadSignal();
    if(lock.aborted)return;
    lock.addEventListener("abort",()=>ctl.abort(),{once:true,signal:ctl.signal});
    job.current=ctl;wait(true);hint("");step(label);onBusy?.(true);
    try{await fn(ctl.signal);}
    catch(e){if(!ctl.signal.aborted)hint(e instanceof CdrError?e.message:"Не удалось завершить действие. Проверьте формат, место и доступность профиля.");}
    finally{ctl.abort();wait(false);job.current=null;onBusy?.(false);step("");}
  }
  function attach(item?:File){
    if(item&&(!item.size||item.size>10485760||!["image/png","image/jpeg","image/webp",...(profile==="fast"?["video/webm"]:[])].includes(item.type))){
      hint("Проверьте формат и размер файла. Максимум 10 МиБ.");return;
    }
    remember(undefined);hint("");
    if(!item||!advanced){edit({asset:item});return;}
    void task("Проверяем файл…",async signal=>{
      const asset=item.type==="video/webm"?await prepareMessage(item,"circle"):await storyPicture(item);
      signal.throwIfAborted();edit({asset});
    });
  }
  function enter(){
    if(!file){expand(true);return;}
    void task("Проверяем файл…",async signal=>{
      const asset=file.type==="video/webm"?await prepareMessage(file,"circle"):await storyPicture(file);
      signal.throwIfAborted();edit({asset});expand(true);
    });
  }
  function extract(){
    if(!file)return;
    void task("Выделяем объект…",async signal=>{
      const pixels=await sourceImage(file),canvas=document.createElement("canvas");
      let mask;
      try{mask=(await selectSubject(pixels,signal)).mask;}catch{hint("Не удалось отделить объект. Попробуйте фото с более чётким контуром.");return;}
      canvas.width=pixels.width;canvas.height=pixels.height;
      mask.forEach((v,i)=>{pixels.data[i*4+3]=v;if(!v)pixels.data.fill(0,i*4,i*4+3);});
      canvas.getContext("2d")!.putImageData(pixels,0,0);
      const data=await new Promise<Blob>((ok,no)=>canvas.toBlob(b=>b?ok(b):no(),"image/png"));
      signal.throwIfAborted();
      const cut=await storyPicture(new File([data],"subject.png",{type:"image/png"}));
      signal.throwIfAborted();remember(file);edit({asset:cut});
    });
  }
  function submit(clear=false){
    if(!clear&&advanced&&(music||source)){hint("Сначала примените фрагмент или закройте редактор музыки.");return;}
    if(!clear&&!advanced&&!status.trim()&&!row.text.trim()&&!file){hint("Добавьте статус, текст или файл.");return;}
    if(!clear&&advanced){
      const empty=slides.findIndex(s=>!s.text.trim()&&!s.asset&&!s.sticker);
      if(empty>=0){select(empty);hint("Заполните или удалите кадр "+(empty+1)+".");return;}
    }
    void task("Сохраняем…",async signal=>{
      const peers=audience??[to];
      if(!peers.length)return;
      const title=clear?"":status.trim();
      let saved=false;
      const prepared=!clear&&(advanced||archive)?await prepareSeries(profile,!advanced&&!file&&!row.text.trim()?{...draft,slides:[{...row,text:title}]}:draft,signal):undefined;
      if(archive&&prepared){
        try{await accountService.storyArchive(profile,{op:"add",draft:prepared,status:title,...(pinned?{cover}:{})});saved=true;keep(false);}
        catch{hint("Не удалось сохранить в архив. Освободите место или снимите отметку. Серия не отправлена.");return;}
      }
      const failed:string[]=[];
      for(const [i,peer] of peers.entries()){
        signal.throwIfAborted();if(audience)step((i+1)+" / "+peers.length);
        try{
          await publishStory(profile,peer,title,clear?"":row.text,clear||advanced?undefined:file,signal,
            {react,reply},mine?.issued,advanced?prepared:undefined,!clear&&pinned,!clear&&pinned?cover:undefined);
        }catch(e){if(!audience&&!saved)throw e;failed.push(peer.device.slice(0,6));}
      }
      if(signal.aborted)return;
      const receipt=saved?"Архив сохранён. ":"";
      if(failed.length){hint(receipt+"В очереди "+(peers.length-failed.length)+" из "+peers.length+". Не удалось добавить устройства "+failed.join(", ")+".");return;}
      done(receipt+(audience?"В очереди · устройств "+peers.length:clear?"Очистка в очереди":pinned?"Закреплено · 7 дней":"Обновление в очереди · 24 часа"));
    });
  }
  return <form className="dm-story dm-maker" onSubmit={e=>{e.preventDefault();submit();}}>
    <header><strong>{audience?"Выбрано устройств · "+audience.length:"Для "+name}</strong><b>{pinned?"7 дней":"24 часа"}</b></header>
    <input placeholder="Статус" aria-label="Статус" value={status} onChange={e=>title(e.target.value)} maxLength={64} disabled={busy}/>
    {!advanced?<button className="reel-add" type="button" disabled={busy} onClick={enter}><Plus size={16}/>Серия · текст, музыка и стикеры</button>:<>
      <fieldset disabled={busy} className="reel-tools">
        <div className="reel-controls">{slides.map((_,n)=><button type="button" key={n} aria-label={"Редактировать кадр "+(n+1)} aria-pressed={n===index} onClick={()=>select(n)}>{n+1}</button>)}
          <button type="button" aria-label="Добавить кадр" disabled={slides.length>=8} onClick={()=>{patch({slides:[...slides,{...blankSlide(),theme:slides.length%themes.length}]});select(slides.length);}}><Plus size={16}/></button>
          <button type="button" disabled={!index} aria-label="Кадр левее" onClick={()=>move(index-1)}><ArrowLeft size={16}/></button>
          <button type="button" disabled={index===slides.length-1} aria-label="Кадр правее" onClick={()=>move(index+1)}><ArrowRight size={16}/></button>
          <button type="button" aria-label="Удалить кадр" disabled={slides.length<2} onClick={()=>{patch({slides:slides.filter((_,i)=>i!==index)});select(Math.max(0,index-1));}}><Trash2 size={15}/></button>
        </div>
        {preview?<Player series={draft}/>:<Frame slide={row} file={file} move={edit}/>}
        <button type="button" disabled={!!source||music} onClick={()=>watch(!preview)}>{preview?"Вернуться к монтажу":"Предпросмотр серии"}</button>
      </fieldset>
    </>}
    {!preview&&<>
      <textarea placeholder="Что нового?" aria-label="Текст истории" value={row.text} onChange={e=>edit({text:e.target.value})} rows={2} maxLength={500} disabled={busy}/>
      <input type="file" aria-label="Медиа истории" hidden ref={input} accept={"image/png,image/jpeg,image/webp"+(profile==="fast"?",video/webm":"")}
        onChange={e=>{attach(e.target.files?.[0]);e.target.value="";}}/>
      <div className="dm-options">
        {file?<><button type="button" onClick={()=>attach()} disabled={busy}><X size={15}/>{file.type==="video/webm"?"Видео":"Фото"} · {Math.ceil(file.size/1024)} КиБ</button>
          {advanced&&file.type==="image/png"&&<button type="button" disabled={busy} onClick={()=>{if(before){edit({asset:before});remember(undefined);}else extract();}}>{before?"Вернуть фон":"Выделить объект"}</button>}</>:<>
          <button type="button" disabled={busy} onClick={()=>input.current?.click()}><ImagePlus size={16}/> {profile==="fast"?"Фото или видео":"Фото"}</button>
          {profile==="fast"&&<MessageRecorder profile={profile} busy={busy} pick={attach} videoOnly/>}
        </>}
      </div>
      {advanced&&<fieldset className="reel-tools" disabled={busy}>
        <small>Перетащите текст и стикер на кадре.</small>
        <div className="reel-controls">{themes.map((name,i)=><button key={i} data-theme={i} className="reel-swatch" type="button" aria-label={name} onClick={()=>edit({theme:i})} aria-pressed={row.theme===i}/>)}</div>
        <label>Длительность · {row.seconds} с<input type="range" min="2" max="60" value={row.seconds} onChange={e=>edit({seconds:+e.target.value})}/></label>
        <label>Текст<input type="range" min="5" max="14" value={row.size} onChange={e=>edit({size:+e.target.value})}/></label>
        <details><summary>Стикеры AltNet</summary><div className="reel-picker">
          <button type="button" aria-label="Убрать стикер" onClick={()=>edit({sticker:""})}><X size={18}/></button>
          {Object.entries(catalog).map(([k,label])=><button type="button" key={k} aria-pressed={row.sticker===k} onClick={()=>edit({sticker:k})}><img loading="lazy" src={stickerUrl(k)} alt={label}/></button>)}
        </div></details>
        {row.sticker&&<label>Стикер<input type="range" min="12" max="65" value={row.scale} onChange={e=>edit({scale:+e.target.value})}/></label>}
        <label>Музыка серии<select aria-label="Музыка серии" value={draft.track?-1:draft.melody} onChange={e=>patch({melody:+e.target.value,track:undefined})}>
          {draft.track&&<option value={-1}>Свой трек</option>}{melodies.map((x,i)=><option key={i} value={i}>{x}</option>)}</select></label>
        <input hidden ref={song} type="file" aria-label="Файл музыки" accept=".ogg,.webm,.opus,.mp3,.flac,.wav" onChange={e=>{
          const f=e.target.files?.[0];e.target.value="";
          if(f){library(false);trim(f);}
        }}/>
        <button type="button" onClick={()=>song.current?.click()}>Вырезать из файла · до 10 МиБ</button>
        <small>MP3, FLAC, WAV, Ogg или WebM · до 10 минут без обложки. Отрывок до минуты повторяется по кругу.</small>
        {source&&<MusicEditor source={source} title="Свой трек" fit={duration} close={()=>trim(undefined)}
          apply={async track=>{patch({track,melody:0});trim(undefined);}}/>}
        <button type="button" aria-expanded={music} onClick={()=>{trim(undefined);library(!music);}}>{music?"Свернуть библиотеку":"Музыкальная библиотека"}</button>
        {music&&<Music profile={profile} fit={duration} choose={(melody,track)=>{patch({track,melody});library(false);}}/>}
        {!!(draft.track||draft.melody)&&<label>Громкость · {draft.volume}%<input type="range" value={draft.volume} onChange={e=>patch({volume:+e.target.value})}/></label>}
      </fieldset>}
    </>}
    <small>До 10 МиБ на файл.{advanced?" До 8 кадров и 32 МиБ на серию.":""}{profile==="fast"?" Видео WebM до минуты.":""} Получатель может сохранить копию.</small>
    <div className="story-rights">
      <label><input type="checkbox" checked={react} disabled={busy} onChange={e=>allowReact(e.target.checked)}/>Реакции</label>
      <label><input type="checkbox" checked={reply} disabled={busy} onChange={e=>allowReply(e.target.checked)}/>Ответы</label>
    </div>
    <label className="reel-pin"><input type="checkbox" checked={pinned} disabled={busy} onChange={e=>pin(e.target.checked)}/>Закрепить у получателей на 7 дней</label>
    {pinned&&<CoverPicker value={cover} change={design} label="Обложка в профиле · видна получателям"/>}
    <label className="reel-archive"><input type="checkbox" checked={archive} disabled={busy} onChange={e=>keep(e.target.checked)}/>Сохранить в моём архиве</label>
    {existing&&<small>Публикация заменит прежнюю историю целиком.</small>}
    <div className="dm-options">
      <button type="submit" disabled={busy||audience?.length===0}>{busy?progress||"Сохраняем…":"Поделиться"}</button>
      {existing&&<button type="button" disabled={busy} onClick={()=>submit(true)}>Очистить</button>}
    </div>
    {error&&<small role="alert">{error}</small>}
  </form>;
}
