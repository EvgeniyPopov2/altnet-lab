import {useEffect,useState} from "react";
import {LockKeyhole,Pin,PinOff,Trash2} from "lucide-react";
import {accountService as account,type Profile} from "../../core/identity/accountService";
import type {ArchiveChange,ArchiveView} from "../../core/identity/storyArchive";
import {Badge,CoverPicker} from "./StoryCover";
import type {Cover} from "../../core/identity/storySeries";
import {Player} from "./StoryPlayer";
import {useReplica} from "./useReplica";

export default function History({profile}:{profile:Profile}){
  const [cover,design]=useState<Cover>();
  const {data:sync}=useReplica(profile);
  const [data,set]=useState<ArchiveView>(),[error,hint]=useState(""),[selected,show]=useState("");
  const [busy,wait]=useState(true),[confirm,ask]=useState(false),[pins,filter]=useState(false);
  useEffect(()=>{
    let live=true;
    void account.storyArchive(profile).then(result=>{if(live)set(result);})
      .catch(()=>{if(live)hint("Не удалось открыть личный архив.");}).finally(()=>{if(live)wait(false);});
    return ()=>{live=false;};
  },[profile]);
  async function change(action:ArchiveChange,by=""){
    hint("");wait(true);design(undefined);
    try{
      if(by&&action.op==="read"){
        const opened=await account.sharedStory(profile,by,action.id);
        set(state=>state&&{...state,opened});show(by+action.id);
      }else{
        const result=await account.storyArchive(profile,action);
        if(action.op==="pin")set(state=>({...result,opened:state?.opened}));
        else{set(result);show(action.op==="read"?action.id:"");}
      }
      ask(false);
    }catch{hint("Проверьте доступность и целостность архива.");}
    finally{wait(false);}
  }
  const devices=account.getSnapshot().profiles?.[profile].devices;
  const rows=[...(data?.items??[]).map(r=>({...r,by:"",ready:true,received:1,parts:1})),...(sync?.remoteStories??[])]
    .sort((a,b)=>Number(!!b.pinned)-Number(!!a.pinned)||b.time-a.time);
  const item=rows.find(i=>i.by+i.id===selected&&i.ready);
  const visible=rows.filter(r=>!pins||r.pinned);
  return <section className="reel-history">
    <strong><LockKeyhole size={15}/> Мой архив</strong>
    <p>{sync?.albumSync?"Копии доступны после обмена со своими устройствами. Закрепление и удаление меняются на исходном устройстве.":"Для обмена со своими устройствами включите архив в настройках синхронизации."}</p>
    {!!sync?.skippedStories&&<small>Лимит копий 64 МиБ. Серий вне лимита · {sync.skippedStories}</small>}
    {busy&&<small>Открываем…</small>}
    {error&&<small role="alert">{error}</small>}
    {data&&<small>Здесь · {data.items.length} из 40 · {(data.items.reduce((v,r)=>v+r.bytes,0)/1048576).toFixed(1)} из 32 МиБ</small>}
    {item&&data?.opened?<><h3>{item.status||"Моя серия"}</h3>
      <Player key={selected} series={data.opened}/>
      <div className="reel-controls">
        <button type="button" disabled={busy} onClick={()=>{show("");ask(false);set({items:data.items});}}>К списку</button>
        {!item.by&&<>
          <button type="button" disabled={busy} onClick={()=>void change({op:"pin",id:item.id,pinned:!item.pinned})}>
            {item.pinned?<><PinOff size={15}/>Открепить</>:<><Pin size={15}/>Закрепить в архиве</>}</button>
          <button type="button" disabled={busy} onClick={()=>confirm?void change({op:"remove",id:item.id}):ask(true)}><Trash2 size={15}/>{confirm?"Подтвердить удаление":"Удалить из архива"}</button>
        </>}
      </div>
      {item.pinned&&!item.by&&(cover?<><CoverPicker value={cover} change={design} label="Личная обложка · только мне"/>
        <div className="reel-controls">
          <button type="button" disabled={busy} onClick={()=>void change({op:"pin",id:item.id,pinned:true,cover})}>Сохранить обложку</button>
          <button type="button" onClick={()=>design(undefined)}>Отмена</button>
        </div></>:<button type="button" disabled={busy} onClick={()=>design(item.cover??{title:"",theme:0,icon:0})}>Оформить закрепление</button>)}
      {!item.by&&<small>Отметка в архиве не продлевает публикацию. Удаление убирает копии при следующем обмене, опубликованная история останется в ленте.</small>}
    </>:<>
      <div className="reel-controls"><button type="button" aria-pressed={!pins} onClick={()=>filter(false)}>Все серии</button>
        <button type="button" aria-pressed={pins} onClick={()=>filter(true)}><Pin size={15}/>Закреплённые</button></div>
      {!visible.length&&<p>{pins?"Откройте свою серию и нажмите «Закрепить в архиве».":"При публикации отметьте «Сохранить в моём архиве»."}</p>}
      {visible.map(r=><button type="button" className="story-row" disabled={busy||!r.ready} key={r.by+r.id} onClick={()=>void change({op:"read",id:r.id},r.by)}>
        {r.pinned&&<Badge cover={r.cover}/>}<span><strong>{r.cover?.title.trim()||r.status||"Моя серия"}</strong>
          <small>{r.by?(devices?.find(d=>d.id===r.by)?.label??"Моё устройство")+" · ":""}{new Date(r.time).toLocaleString("ru-RU")} · Кадров {r.count}</small>
          {!r.ready&&<small>Получено {r.received} из {r.parts}</small>}</span></button>)}
    </>}
  </section>;
}
