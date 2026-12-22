import {useEffect,useRef,useState} from "react";
import {Headphones,Heart,Music2,Plus,Trash2} from "lucide-react";
import {accountService as account,type Profile} from "../../core/identity/accountService";
import {prepareMessage} from "../../core/security/cdr";
import {blankSlide,melodies} from "../../core/identity/storySeries";
import type {ArchiveChange,ArchiveView} from "../../core/identity/storyArchive";
import {score} from "../../core/identity/storyMusic";
import {useUrl} from "./useStoryUrl";

type Pick=(melody:number,track?:File)=>void;
export default function Music({profile,choose}:{profile:Profile;choose?:Pick}){
  const [data,set]=useState<ArchiveView>(),[title,name]=useState(""),[query,search]=useState("");
  const [preview,play]=useState<{id:string;blob:Blob}>(),[selected,select]=useState(false);
  const [error,warn]=useState(""),[busy,wait]=useState(false),[remove,ask]=useState("");
  const audio=useUrl(preview?.blob),input=useRef<HTMLInputElement>(null);
  useEffect(()=>{
    let live=true;
    void account.storyArchive(profile,undefined,true).then(v=>{if(live)set(v);}).catch(()=>{if(live)warn("Не удалось открыть библиотеку.");});
    return ()=>{live=false;};
  },[profile]);
  async function change(action:ArchiveChange|File,pick=false){
    wait(true);warn("");ask("");
    try{
      const label=title.trim(),adding=action instanceof File;
      const request:ArchiveChange=adding?{op:"add",draft:{melody:0,volume:40,slides:[{...blankSlide(),text:label}],
        track:await prepareMessage(action,"voice")},status:label}:action;
      const {items,opened}=await account.storyArchive(profile,request,true);
      set({items});
      if(adding){name("");search("");select(false);}
      if(request.op==="read"&&opened?.track){
        if(pick)choose?.(0,opened.track);
        else play({id:request.id,blob:opened.track});
      }
      if(request.op==="remove"&&request.id===preview?.id)play(undefined);
    }catch{warn("Проверьте формат Opus, длительность до минуты и свободное место в библиотеке.");}
    finally{wait(false);}
  }
  const tracks=[...(data?.items??[]).map(r=>({...r,melody:0})),
    ...melodies.slice(1).map((status,i)=>({status,id:"builtin"+i,melody:i+1,pinned:false,bytes:0}))];
  const found=tracks.filter(t=>t.status.toLowerCase().includes(query.trim().toLowerCase())&&(!selected||t.pinned));
  return <section className="story-music">
    <strong><Headphones size={17}/> Музыка для историй</strong>
    <div className="music-head">
      <input type="search" aria-label="Найти трек" placeholder="Поиск по названию" value={query} onKeyDown={e=>{if(e.key==="Enter")e.preventDefault();}} onChange={e=>search(e.target.value)}/>
      <button type="button" aria-label="Только избранные" aria-pressed={!!selected} onClick={()=>select(!selected)}><Heart size={16}/></button>
    </div>
    {error&&<small role="alert">{error}</small>}
    {busy&&<small role="status">Проверяем…</small>}
    <div className="music-list">{found.map(({id,status,melody,bytes,pinned})=>
      <div key={id} className="music-item" data-playing={preview?.id===id}>
        <button type="button" disabled={busy} aria-label={"Послушать "+status} onClick={()=>{
          ask("");
          if(preview?.id===id)play(undefined);
          else if(melody)play({id,blob:score(melody)});
          else void change({op:"read",id});
        }}><Music2 size={18}/><span>{status}<small>{melody?"AltNet":"Мои · "+Math.ceil(bytes/1024)+" КиБ"}</small></span></button>
        {!melody&&<>
          <button type="button" aria-label="В избранное" disabled={busy} aria-pressed={!!pinned} onClick={()=>void change({op:"pin",id,pinned:!pinned})}><Heart size={15}/></button>
          <button type="button" disabled={busy} aria-label={remove===id?"Удалить окончательно":"Удалить трек"} onClick={()=>remove===id?void change({op:"remove",id}):ask(id)}>{remove===id?"Удалить?":<Trash2 size={15}/>}</button>
        </>}
        {choose&&<button type="button" aria-label={"Добавить в серию "+status} disabled={busy} onClick={()=>melody?choose(melody):void change({op:"read",id},true)}><Plus size={18}/></button>}
      </div>)}
      {!found.length&&<small>Треков нет. Измените поиск или добавьте свой.</small>}
    </div>
    {audio&&<div className="music-listen"><small>{tracks.find(t=>t.id===preview?.id)?.status}</small><audio controls autoPlay src={audio}/></div>}
    <small>Личная библиотека · только здесь · {data?.items.length??0}/40 · {((data?.items??[]).reduce((n,r)=>n+r.bytes,0)/1048576).toFixed(1)}/32 МиБ</small>
    <div className="music-head">
      <input type="text" maxLength={54} placeholder="Название трека" aria-label="Название трека" value={title} disabled={busy}
        onKeyDown={e=>{if(e.key==="Enter")e.preventDefault();}} onChange={e=>name(e.target.value)}/>
      <input hidden ref={input} type="file" aria-label="Импорт музыки" accept="audio/ogg,audio/webm,.opus" onChange={e=>{
        const file=e.target.files?.[0];e.target.value="";
        if(file&&title.trim())void change(file);
      }}/>
      <button type="button" disabled={busy||!title.trim()} onClick={()=>input.current?.click()}><Plus size={16}/>Импорт</button>
    </div>
    <small>Opus в Ogg или WebM · до 60 с. В историю попадёт только выбранная запись без имени файла.</small>
  </section>;
}
