import {useEffect,useRef,useState} from "react";
import {Paperclip} from "lucide-react";
import {TransferList} from "../components/identity/ContactFiles";
import {HelperPicker} from "../components/identity/FileCustody";
import {accountService,type Profile,type ProfileView} from "../core/identity/accountService";
import {fileTransfer,helperDevices} from "../core/identity/fileTransfer";
import {workspaceRecords} from "../core/nativeWorkspaceRecords";
import {attachmentAccept,prepareAttachment,CdrError} from "../core/security/cdr";
import {channelTargets} from "../core/communities/channelFiles";
import {largeFile,streamAccept,playable} from "../core/identity/largeTransfer";
import {trusted} from "../core/identity/custodians";
import {samePeer,type Peer,type Store} from "../core/communities/rooms";

type Props={profile:Profile;owner:ProfileView;root:Peer;tag:string;channel:number;state:Store};

export default function RoomFiles(props:Props){
  const [open,expand]=useState(false);
  if(!workspaceRecords()?.linuxSites)return null;
  const {profile,owner,root,tag,channel,state}=props;
  const marks=accountService.getSnapshot().reputation?.[profile]??[];
  const targets=channelTargets(state,owner,root,tag,channel).filter(p=>
    !marks.some(m=>m.kind==="person"&&m.mark==="blocked"&&m.id===p.id));
  const key=targets.map(t=>t.device+t.scope+t.canSend+t.canReceive).join("|");
  return <details className="cf" data-channel-files="" onToggle={e=>expand(e.currentTarget.open)}>
    <summary><Paperclip size={16}/> Вложения канала <span>{profile==="anon"?"Tor":"Yggdrasil"}</span></summary>
    {open&&(targets.length?<Panel key={key} {...props} targets={targets}/>:<p>Нет доступных устройств с правом чтения этого канала.</p>)}
  </details>;
}

function Panel({profile,owner,root,tag,channel,targets}:Props&{targets:ReturnType<typeof channelTargets>}){
  const [selected,select]=useState(""),[via,route]=useState(()=>helperDevices(profile,[]).some(p=>trusted(profile,p))?"auto":""),[all,broadcast]=useState(true);
  const [busy,wait]=useState(false),[version,reload]=useState(0);
  const [caption,write]=useState(""),[file,pick]=useState<File>(),[notice,tell]=useState("");
  const input=useRef<HTMLInputElement>(null);
  const work=useRef<AbortController|null>(null);
  // Only retry missing offers for this draft. A new file or caption starts a new batch.
  const [delivered,remember]=useState<Map<string,string>>(()=>new Map());
  useEffect(()=>()=>{work.current?.abort();},[]);
  const peer=targets.find(t=>t.device===selected)??targets[0];
  const recipients=(all?targets:[peer]).filter(p=>p.canSend);
  const deliveryKey=(p:typeof peer)=>[p.id,p.device,p.scope].join(":");
  const sendTo=recipients.filter(p=>!delivered.has(deliveryKey(p)));
  const helpers=helperDevices(profile,[peer.id]);
  const helper=helpers.find(c=>c.device===via);
  const automatic=via==="auto";
  async function send(){
    if(!file||busy||work.current||!sendTo.length||(via&&!automatic&&!helper))return;
    const c=new AbortController();
    work.current=c;
    wait(true);tell("Проверка и очистка на устройстве…");
    const done=new Map(delivered);
    try{
      const prepared=largeFile(file)?undefined:(await prepareAttachment(file,true)).file;
      for(const to of sendTo){
        c.signal.throwIfAborted();
        const {state}=await accountService.rooms(profile,owner.id);
        c.signal.throwIfAborted();
        const marks=accountService.getSnapshot().reputation?.[profile]??[];
        if(marks.some(m=>m.kind==="person"&&m.mark==="blocked"&&m.id===to.id))throw Error();
        const live=channelTargets(state,owner,root,tag,channel);
        if(!live.some(t=>samePeer(t,to)&&t.scope===to.scope&&t.canSend))throw Error();
        tell("Шифрование · "+(done.size+1)+" / "+(delivered.size+sendTo.length));
        const keeper=helper?.id===to.id?undefined:helper;
        const id=await fileTransfer(profile,to.id,to.device,c.signal,to.scope,keeper,automatic)
          .send(file,()=>{},caption.trim(),prepared,playable(file));
        done.set(deliveryKey(to),to.label+" · "+id.slice(-8));
      }
      tell("Подготовлено для "+[...done.values()].join(", ")+(helper||automatic?". Перед отключением проверьте копии.":"."));
      remember(new Map());pick(undefined);write("");
    }catch(error){
      remember(done);
      tell((error instanceof CdrError?error.message:"Проверьте доступ участников, размер файла и свободное место.")+
        (done.size?" Уже подготовлено для "+[...done.values()].join(", "):""));
    }finally{work.current=null;wait(false);reload(n=>n+1);}
  }
  return <div className="cf-panel">
    <label>Переписка с участником <select data-channel-peer="" disabled={busy} value={peer.device} onChange={e=>{select(e.target.value);route("");}}>
      {targets.map(t=><option key={t.device} value={t.device}>{t.label}</option>)}
    </select></label>
    <p>Получатели — владелец и подключённые участники с доступом к каналу. Каждый получает свою зашифрованную копию.</p>
    <fieldset disabled={busy}>
      <HelperPicker options={helpers} value={via} change={route}/>
      {helper&&sendTo.some(t=>t.id===helper.id)&&<p>Для самого хранителя доставка прямая. Его файл нужно получить до отключения отправителя.</p>}
      {peer.canSend&&<>
        {targets.length>1&&<label><input type="checkbox" checked={all} onChange={e=>broadcast(e.target.checked)}/> Всем доступным участникам</label>}
        {file&&playable(file)&&<small>Потоковое воспроизведение · версии по исходнику до 4K · вместе до 3 ГиБ</small>}
        <div className="cf-compose">
          <input type="file" ref={input} hidden accept={attachmentAccept()+streamAccept} onChange={e=>{if(e.target.files?.length){remember(new Map());pick(e.target.files[0]);}e.target.value="";}}/>
          <button type="button" onClick={()=>input.current?.click()}><Paperclip size={15}/> {file?Math.ceil(file.size/1024)+" КиБ":"Выбрать файл"}</button>
          <input data-channel-caption="" placeholder="Подпись к файлу" maxLength={240} value={caption} onChange={e=>{remember(new Map());write(e.target.value);}}/>
          <button type="button" data-channel-send="" disabled={!file||!sendTo.length||!!via&&!automatic&&!helper} onClick={()=>void send()}>{delivered.size?"Дослать":"Отправить"} · {sendTo.length}</button>
        </div>
      </>}
    </fieldset>
    {notice&&<p role="status">{notice}</p>}
    {via&&!automatic&&!helper?<p>Хранитель недоступен.</p>:<TransferList key={peer.device+via+version} profile={profile}
      issuer={peer.id} device={peer.device} helper={helper} automatic={automatic} scope={peer.scope} incomingEnabled={peer.canReceive}/>}
  </div>;
}
