import {useEffect,useRef,useState} from "react";
import {CircleDashed,ImagePlus,Play,X,Send,LockKeyhole} from "lucide-react";
import {accountService,type Profile} from "../../core/identity/accountService";
import {reactions,momentKey,type Pair,type Moment,type StoryAsset} from "../../core/identity/dialog";
import {publishStory,readStory,respondToStory} from "../../core/identity/dialogSync";
import {CdrError} from "../../core/security/cdr";
import {useReplica} from "./useReplica";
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
export function StoryDiscussion({profile,to,value,mine}:Omit<Target,"name">&{value:Moment;mine:boolean}){
  const {data}=useReplica(profile);
  const [text,write]=useState(""),[busy,wait]=useState(false),[note,hint]=useState("");
  const rights=value.access,f=data?.responses[momentKey(to,mine)];
  const current=f?.token===rights?.token?f:undefined;
  const replies=current?.replies??[];
  async function send(change:{reply:string}|{reaction:string}){
    if(!rights||busy)return;
    wait(true);
    try{
      await respondToStory(profile,to,rights.token,change);
      if("reply" in change)write("");
      hint("В очереди · только автору");
    }catch{hint("Не удалось ответить. Обновите историю.");}finally{wait(false);}
  }
  if(!rights)return null;
  return <div className="story-notes">
    <small><LockKeyhole size={13}/> {mine?"Видно вам и получателю":"Ответы видны только вам и автору"}</small>
    {mine&&current?.reaction&&<strong>Реакция {current.reaction}</strong>}
    {!mine&&rights.react&&<div className="story-react">{reactions.map(x=>
      <button key={x} type="button" aria-label={"Реакция "+x} aria-pressed={x===current?.reaction} disabled={busy}
        onClick={()=>void send({reaction:current?.reaction===x?"":x})}>{x}</button>)}</div>}
    {replies.map((msg,n)=><p key={n} dir="auto">{msg}</p>)}
    {!mine&&rights.reply&&(replies.length<8?<form onSubmit={e=>{e.preventDefault();if(text.trim())void send({reply:text});}}>
      <input disabled={busy} maxLength={500} value={text} onChange={e=>write(e.target.value)} placeholder="Ответить на историю" aria-label="Ответить на историю"/>
      <button type="submit" disabled={!text.trim()||busy} title="Отправить ответ"><Send size={16}/></button>
    </form>:<small>Отправлено 8 ответов. Продолжите в чате.</small>)}
    {!rights.reply&&!rights.react&&<small>Реакции и ответы отключены</small>}
    {note&&<small role="status">{note}</small>}
  </div>;
}
export function StoryBody({profile,to,value,mine=false}:Omit<Target,"name">&{value:Moment;mine?:boolean}){
  return <>
    {value.asset&&<Media key={value.asset.id} asset={value.asset} profile={profile} to={to} mine={mine}/>}
    {value.story&&<p dir="auto">{value.story}</p>}
    <small>До {new Date(value.issued+86400000).toLocaleString("ru-RU")}</small>
    <StoryDiscussion key={value.issued} profile={profile} to={to} value={value} mine={mine}/>
  </>;
}
export function StoryCard({profile,to,name,value,mine=false}:Target&{value:Moment;mine?:boolean}){
  const [open,toggle]=useState(false);
  return <details className="dm-story dm-card" onToggle={e=>toggle(e.currentTarget.open)}>
    <summary><CircleDashed size={16}/> {mine?"Моя история":name} · {value.status||"История"}</summary>
    {open&&<StoryBody profile={profile} to={to} value={value} mine={mine}/>}
  </details>;
}
export function StoryEditor({profile,to,name,mine,done,audience,onBusy}:Target&{mine?:Moment;audience?:Pair[];onBusy?:(busy:boolean)=>void;done:(text:string)=>void}){
  const [react,allowReact]=useState(mine?.access?.react??true),[reply,allowReply]=useState(mine?.access?.reply??true);
  const [progress,step]=useState("");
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
    const lock=accountService.uploadSignal();
    lock.throwIfAborted();
    lock.addEventListener("abort",()=>ctl.abort(),{once:true,signal:ctl.signal});
    job.current=ctl;wait(true);hint("");onBusy?.(true);
    try{
      const peers=audience??[to];
      const failed:string[]=[];
      for(const [index,peer] of peers.entries()){
        ctl.signal.throwIfAborted();
        if(audience)step((index+1)+" / "+peers.length);
        try{await publishStory(profile,peer,status,story,picture,ctl.signal,{react,reply});}
        catch(e){if(!audience)throw e;failed.push(peer.device.slice(0,6));}
      }
      if(ctl.signal.aborted)return;
      if(failed.length){hint("В очереди "+(peers.length-failed.length)+" из "+peers.length+". Не удалось добавить устройства "+failed.join(", ")+".");return;}
      done(audience?"В очереди · устройств "+peers.length:status.trim()||story.trim()||picture?"Обновление в очереди · 24 часа":"Очистка в очереди");
    }catch(e){if(!ctl.signal.aborted)hint(e instanceof CdrError?e.message:"Не удалось обновить историю. Проверьте файл, соединение и профиль.");}
    finally{ctl.abort();wait(false);job.current=null;onBusy?.(false);step("");}
  }
  return <>
    {existing&&<StoryCard profile={profile} to={to} name={name} value={mine} mine/>}
    <form className="dm-story dm-maker" onSubmit={e=>{
      e.preventDefault();const form=new FormData(e.currentTarget);
      const status=String(form.get("status")??""),story=String(form.get("story")??"");
      if(!status.trim()&&!story.trim()&&!file){hint("Добавьте статус, текст или файл.");return;}
      void submit(status,story,file);
    }}>
      <header><CircleDashed size={20}/><strong>{audience?"Выбрано устройств · "+audience.length:"Для "+name}</strong><b>24 часа</b></header>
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
      <small>До 10 МиБ.{profile==="fast"?" Видео WebM с голосом до минуты, квадрат по центру.":""} Только выбранным устройствам. Получатель может сохранить копию.</small>
      <div className="story-rights">
        <label><input type="checkbox" checked={react} disabled={busy} onChange={e=>allowReact(e.target.checked)}/>Реакции</label>
        <label><input type="checkbox" checked={reply} disabled={busy} onChange={e=>allowReply(e.target.checked)}/>Ответы</label>
      </div>
      {mine?.asset&&<small>Новая история заменит прежнюю вместе с файлом.</small>}
      <div className="dm-options">
        <button type="submit" disabled={busy||audience?.length===0}>{busy?progress||"Сохраняем…":"Поделиться"}</button>
        {existing&&<button type="button" disabled={busy} onClick={()=>void submit("","")}>Очистить</button>}
      </div>
      {error&&<small role="alert">{error}</small>}
    </form>
  </>;
}
