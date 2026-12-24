import {storyEnd} from "../../core/identity/dialog";
import {useEffect,useRef,useState} from "react";
import {CircleDashed,Play,Send,LockKeyhole} from "lucide-react";
import {accountService,type Profile} from "../../core/identity/accountService";
import {reactions,momentKey,type Pair,type Moment,type StoryAsset} from "../../core/identity/dialog";
import {readStory,respondToStory} from "../../core/identity/dialogSync";
import Composer from "./StoryComposer";
import {useReplica} from "./useReplica";
import {Player} from "./StoryPlayer";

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
    {value.series&&<Player key={"player:"+value.issued} series={value.series} load={(asset,signal)=>readStory(profile,to,asset,mine,signal)}/>}
    {!value.series&&value.story&&<p dir="auto">{value.story}</p>}
    <small>До {new Date(storyEnd(value)).toLocaleString("ru-RU")}</small>
    <StoryDiscussion key={"discussion:"+value.issued} profile={profile} to={to} value={value} mine={mine}/>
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
  return <>
    {mine&&(mine.asset||mine.story||mine.status||mine.series)&&<StoryCard profile={profile} to={to} name={name} value={mine} mine/>}
    <Composer {...{profile,to,name,mine,done,audience,onBusy}}/>
  </>;
}
