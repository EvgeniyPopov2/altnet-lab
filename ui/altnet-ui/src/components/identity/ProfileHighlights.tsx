import {useEffect,useState} from "react";
import {LockKeyhole,Pin,X} from "lucide-react";
import {accountService as account,type Profile} from "../../core/identity/accountService";
import {momentKey,storyEnd,visibleStory} from "../../core/identity/dialog";
import {helperDevices} from "../../core/identity/fileTransfer";
import type {ArchiveView} from "../../core/identity/storyArchive";
import type {Cover,Draft} from "../../core/identity/storySeries";
import {StoryBody} from "./Story";
import {Badge,CoverPicker} from "./StoryCover";
import {Player} from "./StoryPlayer";
import Sheet from "./StorySheet";
import {useReplica} from "./useReplica";

type Personal=ArchiveView["items"][number]&{by:string};
function PrivateStory({row,profile}:{row:Personal;profile:Profile}){
  const [draft,set]=useState<Draft>(),[error,warn]=useState(""),[edit,design]=useState<Cover>(),[busy,wait]=useState(false);
  const {by,id}=row;
  useEffect(()=>{
    let live=true;
    const job=by?account.sharedStory(profile,by,id):account.storyArchive(profile,{op:"read",id}).then(v=>v.opened);
    void job.then(result=>{if(live)set(result);}).catch(()=>{if(live)warn("Не удалось открыть серию. Проверьте доступ к архиву.");});
    return ()=>{live=false;};
  },[by,id,profile]);
  return <>
    {draft?<Player series={draft}/>:!error&&<small>Открываем архив…</small>}
    {error&&<small role="alert">{error}</small>}
    {!by&&draft&&(edit?<><CoverPicker value={edit} change={design} label="Только для моих устройств"/>
      <div className="reel-controls"><button type="button" disabled={busy} onClick={async()=>{
        wait(true);warn("");
        try{await account.storyArchive(profile,{op:"pin",id,pinned:true,cover:edit});design(undefined);}
        catch{warn("Не удалось обновить обложку.");}finally{wait(false);}
      }}>Сохранить обложку</button>
      <button type="button" disabled={busy} onClick={()=>design(undefined)}>Отмена</button></div>
    </>:<button type="button" onClick={()=>design(row.cover??{title:"",theme:0,icon:0})}>Оформить закрепление</button>)}
  </>;
}

export default function ProfileHighlights({profile,id,self}:{profile:Profile;id:string;self:boolean}){
  const {data,error}=useReplica(profile);
  const [local,set]=useState<Personal[]>([]),[selected,show]=useState(""),[clock,tick]=useState(Date.now);
  useEffect(()=>{
    if(!self)return;
    let live=true;
    function reload(){
      void account.storyArchive(profile).then(({items})=>{
        if(live)set(items.filter(x=>x.pinned).map(x=>({...x,by:""})));
      }).catch(()=>{if(live)set([]);});
    }
    reload();window.addEventListener("altnet-archive",reload);
    return ()=>{live=false;window.removeEventListener("altnet-archive",reload);};
  },[self,profile]);
  const publicPins=!data||error||!self&&data.hiddenStories.includes(id)?[]:helperDevices(profile,[]).flatMap(peer=>{
    if(!self&&peer.id!==id)return [];
    const to={contact:peer.id,device:peer.device},key=momentKey(to,self),value=data.moments[key];
    if(!value?.pinned||!visibleStory(value,Math.max(Date.now(),clock)))return [];
    return [{to,value,key,code:key+":"+value.issued,title:value.cover?.title.trim()||value.status||"История",recipient:peer.label}];
  });
  const end=Math.min(...publicPins.map(x=>storyEnd(x.value)));
  useEffect(()=>{
    if(!Number.isFinite(end))return;
    const timer=setTimeout(()=>tick(Date.now()),Math.max(1,end-Date.now()));
    return ()=>clearTimeout(timer);
  },[end]);
  const privatePins:Personal[]=self&&data&&!error?[...local,...data.remoteStories.filter(x=>x.ready&&x.pinned)].sort((a,b)=>b.time-a.time):[];
  const own=privatePins.find(x=>x.by+x.id===selected),shared=publicPins.find(x=>x.code===selected);
  if(!publicPins.length&&!privatePins.length)return null;
  return <section className="profile-pins" data-pair={publicPins.length===1&&privatePins.length===1} aria-label="Закреплённые истории">
    {!!publicPins.length&&<><strong><Pin size={14}/>{self?"У получателей":"Закреплённые истории"}</strong>
      <div>{publicPins.map(({key,code,value,title,recipient})=>
        <button type="button" key={code} title={title} onClick={()=>{
          show(code);
          if(!self)void account.deviceSpace(profile,s=>{
            if(s.moments?.[key]?.issued===value.issued)(s.viewedStories??={})[key]=value.issued;
          }).catch(()=>{});
        }}><Badge cover={value.cover}/><b dir="auto">{title}</b>{self&&<small>{recipient}</small>}</button>)}</div></>}
    {!!privatePins.length&&<><strong><LockKeyhole size={14}/>Только мне</strong>
      <div>{privatePins.map(p=><button type="button" key={p.by+p.id} title={p.cover?.title.trim()||p.status}
        onClick={()=>show(p.by+p.id)}><Badge cover={p.cover}/><b dir="auto">{p.cover?.title.trim()||p.status||"Моя серия"}</b></button>)}</div></>}
    {(own||shared)&&<Sheet locked={false} close={()=>show("")}>
      <header>{own?(own.cover?.title.trim()||own.status||"Моя серия"):shared?.title}
        <button type="button" aria-label="Закрыть закрепление" onClick={()=>show("")}><X size={17}/></button></header>
      <div className="story-focus" key={selected}>
        {own?<PrivateStory profile={profile} row={own}/>:shared&&<StoryBody profile={profile} mine={self} to={shared.to} value={shared.value}/>}
      </div>
    </Sheet>}
  </section>;
}
