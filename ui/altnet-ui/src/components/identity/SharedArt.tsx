import {useEffect,useRef,useState} from "react";
import {Star,ShieldCheck} from "lucide-react";
import {accountService as account,type Profile} from "../../core/identity/accountService";
import type {Artwork} from "../../core/identity/deviceLibrary";
import {useReplica} from "./useReplica";

type Item=Artwork&{by:string;ready:boolean};
type Props={profile:Profile;pick:(file:File,kind:Artwork["kind"])=>void;busy:boolean};
export default function SharedArt({profile,pick,busy}:Props){
  const {data}=useReplica(profile);
  const [filter,search]=useState(""),[favorites,stars]=useState(false),[busyId,wait]=useState(""),[error,hint]=useState("");
  const [preview,set]=useState<{key:string;file:File;url:string}>();
  const live=useRef(false);
  useEffect(()=>{
    live.current=true;
    const ctl=new AbortController();
    account.uploadSignal().addEventListener("abort",()=>{live.current=false;set(undefined);},{once:true,signal:ctl.signal});
    return ()=>{live.current=false;ctl.abort();};
  },[]);
  useEffect(()=>()=>{if(preview)URL.revokeObjectURL(preview.url);},[preview]);
  const list=data?.shared??[];
  const valid=!!preview&&list.some(x=>x.by+x.id===preview.key&&x.ready);
  useEffect(()=>{if(preview&&!valid)set(undefined);},[preview,valid]);
  if(!data?.enabled||!data.media||!data.library)return null;
  const devices=account.getSnapshot().profiles?.[profile].devices??[];
  async function check(item:Item){
    if(busyId||busy||!item.ready)return;
    const key=item.by+item.id;
    wait(key);hint("");set(undefined);
    try{
      const file=await account.sharedArtwork(profile,item.by,item.id);
      if(live.current)set({file,key,url:URL.createObjectURL(file)});
    }catch{hint("Не удалось проверить файл. Проверьте профиль и базу антивируса.");}
    finally{wait("");}
  }
  return <details className="dm-custom" onToggle={e=>{if(!e.currentTarget.open)set(undefined);}}>
    <summary>С моих устройств · {list.filter(x=>x.ready).length}/{list.length}</summary>
    <div className="dm-options"><input placeholder="Найти в наборах" aria-label="Поиск на моих устройствах" value={filter} onChange={e=>search(e.target.value)}/>
      <button type="button" aria-pressed={favorites} onClick={()=>stars(!favorites)}><Star size={15}/> Избранное</button></div>
    {!list.length&&<p>Включите обмен медиатекой на втором устройстве в настройках профиля.</p>}
    {list.filter(x=>(!favorites||x.favorite)&&(x.name+" "+x.pack).toLowerCase().includes(filter.trim().toLowerCase())).map(x=>{
      const key=x.by+x.id;
      return <div key={key} className="dm-pack">
        <small>{devices.find(d=>d.id===x.by)?.label} · {x.pack}</small>
        <div className="dm-options">{x.favorite&&<Star size={14}/>}<strong>{x.name}</strong>
          {preview?.key===key&&valid?<><img alt={x.name} src={preview.url}/>
            <button type="button" disabled={busy} onClick={()=>{pick(preview.file,x.kind);set(undefined);}}>Прикрепить</button>
            <button type="button" onClick={()=>set(undefined)}>Закрыть</button></>:
            <button type="button" disabled={!x.ready||!!busyId||busy} onClick={()=>void check(x)}>
              <ShieldCheck size={15}/>{!x.ready?"Загружается…":busyId===key?"Проверяем…":"Проверить и открыть"}</button>}
        </div>
      </div>;
    })}
    {error&&<p role="alert">{error}</p>}
  </details>;
}
