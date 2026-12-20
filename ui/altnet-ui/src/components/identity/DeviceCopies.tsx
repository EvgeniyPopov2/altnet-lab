import {lazy,Suspense,useEffect,useRef,useState} from "react";
import {Download,Paperclip} from "lucide-react";
import {accountService as account,type Profile,type ProfileView} from "../../core/identity/accountService";
import {chunk,type FileView} from "../../core/identity/deviceContent";
import {useReplica} from "./useReplica";
import "./replica.css";

const LinkedDownload=lazy(()=>import("./LinkedDownload"));
export function CopyDownload({profile,file,index}:{profile:Profile;file:FileView;index?:number}){
  const [busy,wait]=useState(false),[error,set]=useState("");
  const current=useRef(false);
  useEffect(()=>{current.current=true;return ()=>{current.current=false;};},[]);
  const ready=file.parts*chunk>=file.size;
  async function save(){
    wait(true);set("");
    try{
      const data=await account.deviceAttachment(profile,file.by,file.id,index);
      if(!current.current||file.expires<=Date.now())return;
      const a=document.createElement("a");
      const url=URL.createObjectURL(data);
      try{a.href=url;a.download=data.name;a.click();}
      finally{setTimeout(()=>URL.revokeObjectURL(url),1000);}
    }catch{set("Не удалось проверить файл. Проверьте подключение устройства, срок хранения и доступность антивируса.");}
    finally{wait(false);}
  }
  if(file.linked)return <Suspense fallback={<small>Открываем вложение…</small>}>
    <LinkedDownload key={profile+file.id+file.by} profile={profile} file={file}/>
  </Suspense>;
  return <div className="id-copy-download">
    {index===undefined&&<span><Paperclip size={14}/> {file.kind.toUpperCase()} · {Math.ceil(file.size/1024)} КиБ</span>}
    {ready?<button disabled={busy} type="button" onClick={()=>void save()}><Download size={15}/>{busy?"Проверяем…":"Проверить и сохранить"}</button>:
      <small>Загрузка · {Math.floor(file.parts*chunk*100/file.size)} %</small>}
    {error&&<small role="alert">{error}</small>}
  </div>;
}
export function MailCopy({profile,id,index}:{profile:Profile;id:string;index:number}){
  const {data}=useReplica(profile);
  const file=data?.files.find(f=>f.id===id&&f.scope==="mail");
  return file?<CopyDownload key={file.by+file.id+index} file={file} profile={profile} index={index}/>:
    <small>Копия ещё не получена или срок хранения истёк</small>;
}

export function DeviceChannels({profile,owner,root,tag}:{profile:Profile;owner:ProfileView;root?:string;tag?:string}){
  const {data}=useReplica(profile);
  const [search,find]=useState("");
  const rows=data?.channels.filter(c=>!root||root===c.root&&tag===c.tag)??[];
  if(!rows.length)return null;
  const terms=search.toLocaleLowerCase().trim();
  const groups=new Map<string,typeof rows>();
  for(const r of rows){
    const key=[r.by,r.tag,r.root,r.host,r.channel].join(":");
    if(!groups.has(key))groups.set(key,[]);
    groups.get(key)!.push(r);
  }
  return <details className="id-copy-rooms" data-copied-channels="">
    <summary>Каналы с других устройств · {groups.size}</summary>
    <p>История только для чтения. Права на сервере остаются у исходного устройства.</p>
    <input type="search" aria-label="Поиск в истории каналов" placeholder="Канал, позывной или сообщение" value={search} onChange={e=>find(e.target.value)}/>
    {[...groups].map(([key,list])=>{
      const c=list[0],source=owner.devices.find(d=>d.id===c.by&&!d.revoked);
      if(!source)return null;
      const all=(c.title+" "+c.name).toLocaleLowerCase().includes(terms);
      const posts=list.flatMap(r=>r.posts).filter(p=>all||(p.author+" "+p.text).toLocaleLowerCase().includes(terms)).sort((a,b)=>a.id-b.id);
      const files=data?.files.filter(f=>f.by===c.by&&f.scope.startsWith([c.tag,c.root,c.host,c.channel,""].join(":"))&&
        (all||f.caption.toLocaleLowerCase().includes(terms)))??[];
      if(!all&&!posts.length&&!files.length)return null;
      return <details key={key} open={terms?true:undefined}>
        <summary>{c.title} · #{c.name} <small>{source.label} · {posts.length}</small></summary>
        {posts.map(p=><p key={p.id} dir="auto"><b>{p.author}</b> {p.text}</p>)}
        {files.map(f=><div key={f.id}>{f.caption}<CopyDownload profile={profile} file={f}/></div>)}
      </details>;
    })}
  </details>;
}
