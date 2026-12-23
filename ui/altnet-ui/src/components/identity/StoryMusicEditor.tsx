import {useEffect,useMemo,useRef,useState} from "react";
import {Scissors,X} from "lucide-react";
import {CdrError,storyCut,storySource} from "../../core/security/cdr";
import {score,wave} from "../../core/identity/storyMusic";
import {cut,peaks,stamp,tick,windowAt} from "../../core/identity/storyClip";
import {useUrl} from "./useStoryUrl";
import "./storyStudio.css";

type Props={source:number|File;title:string;fit?:number;close:()=>void;apply:(track:File,name:string)=>Promise<void>};
async function decode(source:Props["source"]){
  if(typeof source==="number")return new Int16Array(await score(source).arrayBuffer(),44);
  const bytes=await storySource(source);
  const audio=await new OfflineAudioContext(1,1,24000).decodeAudioData(bytes);
  if(audio.numberOfChannels!==1||audio.sampleRate!==24000||audio.duration<.5||audio.duration>600.1)throw Error();
  return Int16Array.from(audio.getChannelData(0),v=>Math.round(Math.max(-1,Math.min(1,v))*32767));
}
export default function MusicEditor(props:Props){
  const [pcm,load]=useState<Int16Array>(),[error,warn]=useState("");
  useEffect(()=>{
    let live=true;
    void decode(props.source).then(data=>{if(live)load(data);}).catch(e=>{
      if(live)warn(e instanceof CdrError?e.message:"Не удалось прочитать дорожку. Проверьте длительность и формат.");
    });
    return ()=>{live=false;};
  },[props.source]);
  return <section className="story-cut">
    <strong><Scissors size={16}/> Фрагмент <button type="button" aria-label="Закрыть редактор" onClick={props.close}><X size={15}/></button></strong>
    {error?<small role="alert">{error}</small>:pcm?<Trim {...props} pcm={pcm}/>:<small role="status">Проверяем и строим волну…</small>}
  </section>;
}
function Trim({pcm,title,fit,apply}:Props&{pcm:Int16Array}){
  const total=Math.floor(pcm.length/tick);
  const [range,set]=useState(()=>windowAt(0,(fit||15)*10,total));
  const {from,to}=range,len=to-from;
  const [fade,ramp]=useState(3),[busy,wait]=useState(false),[error,warn]=useState("");
  const [name,rename]=useState(title),[head,seek]=useState(0);
  const bars=useMemo(()=>peaks(pcm),[pcm]);
  const [preview,render]=useState<{from:number;to:number;fade:number;blob:Blob}>();
  useEffect(()=>{
    const timer=setTimeout(()=>render({from,to,fade,blob:wave(cut(pcm,{from,to,fade}))}),100);
    return ()=>clearTimeout(timer);
  },[pcm,from,to,fade]);
  const url=useUrl(preview?.from===from&&preview.to===to&&preview.fade===fade?preview.blob:undefined);
  const live=useRef(true);
  useEffect(()=>{live.current=true;return ()=>{live.current=false;};},[]);
  const move=(start:number,duration=len)=>{seek(0);set(windowAt(start,duration,total));};
  function point(e:React.PointerEvent<HTMLDivElement>){
    const box=e.currentTarget.getBoundingClientRect();
    move(Math.round(total*(e.clientX-box.left)/box.width-len/2));
  }
  async function commit(){
    wait(true);warn("");
    try{
      const file=await storyCut(new Blob([cut(pcm,{from,to,fade}).buffer]));
      if(live.current)await apply(file,name.trim());
    }catch(e){if(live.current)warn(e instanceof CdrError?e.message:"Не удалось сохранить. Проверьте свободное место и доступ к профилю.");}
    finally{if(live.current)wait(false);}
  }
  return <fieldset disabled={busy}>
    {fit?<b>{title}</b>:<input aria-label="Название фрагмента" maxLength={54} value={name} onChange={e=>rename(e.target.value)}/>}
    <div className="cut-scope" aria-hidden="true" onPointerDown={e=>{if(!busy){e.currentTarget.setPointerCapture(e.pointerId);point(e);}}}
      onPointerMove={e=>{if(!busy&&e.currentTarget.hasPointerCapture(e.pointerId))point(e);}}>
      {bars.map((v,i)=><i key={i} style={{height:v+"%"}} data-on={i*total>=from*bars.length&&i*total<to*bars.length}/>)}
      <span style={{left:from/total*100+"%",width:len/total*100+"%"}}/>
      <em style={{left:Math.min(to,from+head)/total*100+"%"}}/>
    </div>
    <div className="cut-times"><span>0:00</span><b>{(len/10).toFixed(1)} с</b><span>{stamp(total)}</span></div>
    <small>Перетащите выделение по волне. Границы можно уточнить с шагом 0,1 с.</small>
    <div className="cut-presets">{[5,15,30,60].filter(n=>n*10<=total).map(n=>
      <button key={n} type="button" aria-pressed={len===n*10} onClick={()=>move(from,n*10)}>{n} с</button>)}
      {fit&&fit<=60&&fit*10<=total&&<button type="button" onClick={()=>move(from,fit*10)}>По серии</button>}
      {total<=600&&<button type="button" onClick={()=>move(0,total)}>Целиком</button>}
    </div>
    <label>Начало<input type="range" min={0} max={total-5} value={from} aria-valuetext={stamp(from)}
      onChange={e=>{const n=+e.target.value;move(n,Math.max(5,to-n));}}/>{stamp(from)}</label>
    <label>Конец<input type="range" min={from+5} max={Math.min(total,from+600)} value={to} aria-valuetext={stamp(to)}
      onChange={e=>move(from,+e.target.value-from)}/>{stamp(to)}</label>
    <label>Плавно<input type="range" min={0} max={30} value={fade} onChange={e=>ramp(+e.target.value)}/>{Math.min(len/20,fade/10).toFixed(1)} с</label>
    <audio aria-label="Прослушать фрагмент" controls loop src={url} onTimeUpdate={e=>seek(e.currentTarget.currentTime*10)}/>
    {error&&<small role="alert">{error}</small>}
    <button className="cut-use" disabled={!fit&&!name.trim()} type="button" onClick={()=>void commit()}>
      {busy?"Проверяем…":fit?"Применить фрагмент":"Сохранить фрагмент"}</button>
    <small>Сохранится только выделенная часть. Плавность регулирует начало и затухание звука.</small>
  </fieldset>;
}
