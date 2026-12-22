import {useEffect,useState} from "react";
import {LockKeyhole,Trash2} from "lucide-react";
import {accountService as account,type Profile} from "../../core/identity/accountService";
import type {ArchiveChange,ArchiveView} from "../../core/identity/storyArchive";
import {Player} from "./StoryPlayer";

export default function History({profile}:{profile:Profile}){
  const [data,set]=useState<ArchiveView>(),[error,hint]=useState(""),[selected,show]=useState("");
  const [busy,wait]=useState(true),[confirm,ask]=useState(false);
  useEffect(()=>{
    let live=true;
    void account.storyArchive(profile).then(result=>{if(live)set(result);})
      .catch(()=>{if(live)hint("Не удалось открыть личный архив.");}).finally(()=>{if(live)wait(false);});
    return ()=>{live=false;};
  },[profile]);
  async function change(action:ArchiveChange){
    hint("");wait(true);
    try{
      const result=await account.storyArchive(profile,action);
      set(result);show(action.op==="read"?action.id:"");ask(false);
    }catch{hint("Проверьте доступность и целостность архива.");}
    finally{wait(false);}
  }
  const item=data?.items.find(i=>i.id===selected);
  return <section className="reel-history">
    <strong><LockKeyhole size={15}/> Мой архив</strong>
    <p>Только на этом устройстве. Удаление из архива не отзывает опубликованную историю.</p>
    {busy&&<small>Открываем…</small>}
    {error&&<small role="alert">{error}</small>}
    {data&&<small>{data.items.length} из 40 · {(data.items.reduce((v,r)=>v+r.bytes,0)/1048576).toFixed(1)} из 32 МиБ</small>}
    {data?.items.length===0&&<p>При публикации отметьте «Сохранить в моём архиве».</p>}
    {item&&data?.opened?<><h3>{item.status}</h3>
      <Player series={data.opened}/>
      <div className="reel-controls">
        <button type="button" disabled={busy} onClick={()=>{show("");ask(false);set({items:data.items});}}>К списку</button>
        <button type="button" disabled={busy} onClick={()=>confirm?void change({op:"remove",id:item.id}):ask(true)}><Trash2 size={15}/>{confirm?"Подтвердить удаление":"Удалить из архива"}</button>
      </div></>:data?.items.map(r=><button type="button" className="story-row" disabled={busy} key={r.id} onClick={()=>void change({op:"read",id:r.id})}>
        <span><strong>{r.status}</strong><small>{new Date(r.time).toLocaleString("ru-RU")} · Кадров {r.count}</small></span></button>)}
  </section>;
}
