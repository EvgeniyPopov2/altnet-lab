import {useEffect,useRef,useState} from "react";
import {CircleDashed,ImagePlus,Play,X} from "lucide-react";
import {accountService,type Profile} from "../../core/identity/accountService";
import type {Pair,Moment,StoryAsset} from "../../core/identity/dialog";
import {publishStory,readStory} from "../../core/identity/dialogSync";
import {CdrError} from "../../core/security/cdr";
import MessageRecorder from "./MessageRecorder";

type Target={profile:Profile;to:Pair;name:string};
function Media({profile,to,asset,mine}:{profile:Profile;to:Pair;asset:StoryAsset;mine:boolean}){
  const [url,set]=useState(""),[note,hint]=useState(""),[busy,wait]=useState(false);
  const scope=useRef<AbortController|null>(null);
  useEffect(()=>{
    const job=new AbortController();scope.current=job;
    accountService.uploadSignal().addEventListener("abort",()=>{job.abort();set("");},{once:true,signal:job.signal});
    return ()=>job.abort();
  },[]);
  useEffect(()=>()=>{if(url)URL.revokeObjectURL(url);},[url]);
  const video=asset.kind==="circle";
  if(video&&profile!=="fast")return <small>Видеоистории доступны в быстром профиле.</small>;
  async function load(){
    const job=scope.current;
    if(!job||job.signal.aborted||busy)return;
    wait(true);hint("");
    try{
      const data=await readStory(profile,to,asset,mine,job.signal);
      job.signal.throwIfAborted();set(URL.createObjectURL(data));
    }catch{if(!job.signal.aborted)hint("Материал недоступен или не прошёл проверку. Попробуйте позже.");}
    finally{wait(false);}
  }
  return <div className="dm-story-media">
    {url?<>{video?<video src={url} controls playsInline disablePictureInPicture/>:<img src={url} alt="Фото истории"/>}
      <button type="button" onClick={()=>set("")}>Закрыть</button></>:
      <button type="button" disabled={busy} onClick={()=>void load()}><Play size={16}/>{busy?"Проверяем…":video?"Открыть видео":"Открыть фото"}</button>}
    {note&&<small role="alert">{note}</small>}
  </div>;
}
export function StoryCard({profile,to,name,value,mine=false}:Target&{value:Moment;mine?:boolean}){
  const [open,toggle]=useState(false);
  return <details className="dm-story dm-card" onToggle={e=>toggle(e.currentTarget.open)}>
    <summary><CircleDashed size={16}/> {mine?"Моя история":name} · {value.status||"История"}</summary>
    {open&&<>
      {value.asset&&<Media key={value.asset.id} asset={value.asset} profile={profile} to={to} mine={mine}/>}
      {value.story&&<p dir="auto">{value.story}</p>}
      <small>До {new Date(value.issued+86400000).toLocaleString("ru-RU")}</small>
    </>}
  </details>;
}
export function StoryEditor({profile,to,name,mine,done}:Target&{mine?:Moment;done:(text:string)=>void}){
  const [file,choose]=useState<File>(),[busy,wait]=useState(false),[error,hint]=useState("");
  const input=useRef<HTMLInputElement>(null),job=useRef<AbortController|null>(null);
  const existing=mine&&(mine.asset||mine.story||mine.status);
  useEffect(()=>()=>job.current?.abort(),[]);
  function attach(item?:File){
    if(item&&(!item.size||item.size>10485760||!["image/png","image/jpeg","image/webp",...(profile==="fast"?["video/webm"]:[])].includes(item.type))){
      hint("Проверьте формат и размер файла. Максимум 10 МиБ.");return;
    }
    choose(item);hint("");
  }
  async function submit(status:string,story:string,picture?:File){
    if(job.current)return;
    const ctl=new AbortController();
    job.current=ctl;wait(true);hint("");
    try{
      await publishStory(profile,to,status,story,picture,ctl.signal);
      if(!ctl.signal.aborted)done(status.trim()||story.trim()||picture?"Обновление в очереди · 24 часа":"Очистка в очереди");
    }catch(e){if(!ctl.signal.aborted)hint(e instanceof CdrError?e.message:"Не удалось обновить историю. Проверьте файл, соединение и профиль.");}
    finally{wait(false);job.current=null;}
  }
  return <>
    {existing&&<StoryCard profile={profile} to={to} name={name} value={mine} mine/>}
    <form className="dm-story dm-maker" onSubmit={e=>{
      e.preventDefault();const form=new FormData(e.currentTarget);
      const status=String(form.get("status")??""),story=String(form.get("story")??"");
      if(!status.trim()&&!story.trim()&&!file){hint("Добавьте статус, текст или файл.");return;}
      void submit(status,story,file);
    }}>
      <header><CircleDashed size={20}/><strong>Для {name}</strong><b>24 часа</b></header>
      <input placeholder="Статус" aria-label="Статус" name="status" defaultValue={mine?.status} maxLength={64} disabled={busy}/>
      <textarea placeholder="Что нового?" aria-label="Текст истории" name="story" rows={3} defaultValue={mine?.story} maxLength={500} disabled={busy}/>
      <input type="file" aria-label="Медиа истории" hidden ref={input} accept={"image/png,image/jpeg,image/webp"+(profile==="fast"?",video/webm":"")}
        onChange={e=>{attach(e.target.files?.[0]);e.target.value="";}}/>
      <div className="dm-options">
        {file?<button type="button" onClick={()=>attach()} disabled={busy}><X size={15}/>{file.type==="video/webm"?"Видео":"Фото"} · {Math.ceil(file.size/1024)} КиБ</button>:<>
          <button type="button" disabled={busy} onClick={()=>input.current?.click()}><ImagePlus size={16}/> {profile==="fast"?"Фото или видео":"Фото"}</button>
          {profile==="fast"&&<MessageRecorder profile={profile} busy={busy} pick={attach} videoOnly/>}
        </>}
      </div>
      <small>До 10 МиБ.{profile==="fast"?" Видео WebM с голосом до минуты, квадрат по центру.":""} Только выбранному устройству. Получатель может сохранить копию.</small>
      {mine?.asset&&<small>Новая история заменит прежнюю вместе с файлом.</small>}
      <div className="dm-options">
        <button type="submit" disabled={busy}>{busy?"Сохраняем…":"Поделиться"}</button>
        {existing&&<button type="button" disabled={busy} onClick={()=>void submit("","")}>Очистить</button>}
      </div>
      {error&&<small role="alert">{error}</small>}
    </form>
  </>;
}
