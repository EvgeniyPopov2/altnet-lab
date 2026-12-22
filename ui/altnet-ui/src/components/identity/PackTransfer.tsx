import {useEffect,useRef,useState} from "react";
import {base64url} from "jose";
import {accountService as account,type Profile} from "../../core/identity/accountService";
import {fileTransfer,type Offer} from "../../core/identity/fileTransfer";
import {encodePack,inspectPack,unpack} from "../../core/identity/artPack";
import {requireValue} from "../../core/identity/accountCrypto";
import type {MotionItem} from "../../core/identity/motionShelf";
import {useReplica} from "./useReplica";

type Props={profile:Profile;issuer:string;device:string;busy:boolean};
export default function PackTransfer({profile,issuer,device,busy}:Props){
  const {data}=useReplica(profile);
  const [motion,load]=useState<MotionItem[]>([]),[rows,show]=useState<Offer[]>([]);
  const [selected,select]=useState(""),[note,hint]=useState(""),[phase,wait]=useState("");
  const task=useRef<AbortController|null>(null);
  const stamps=data?.stamps??[],disabled=busy||!!phase;
  function reset(){
    task.current?.abort();task.current=null;load([]);show([]);wait("");select("");hint("");
  }
  useEffect(()=>{
    const ctl=new AbortController();
    account.uploadSignal().addEventListener("abort",reset,{once:true,signal:ctl.signal});
    return ()=>{ctl.abort();task.current?.abort();};
  },[]);
  const names=[...new Set(stamps.map(a=>"p"+a.name).concat(motion.map(a=>"a"+a.pack)))];
  async function act(op:"open"|"send"|"find"|"get",row?:Offer){
    if(task.current||busy)return;
    const job=new AbortController();task.current=job;
    const guard=()=>job.signal.throwIfAborted();
    wait("Подготовка…");hint("");
    let added=0;
    try{
      if(op==="open"){
        const all=await account.motionShelf(profile);
        guard();load(all.filter(x=>x.kind==="animated"));return;
      }
      const link=fileTransfer(profile,issuer,device,job.signal,"dm-pack");
      if(op==="find"){
        const offers=await link.list("list",true);guard();
        show(offers);hint(offers.length?"Выберите набор для проверки и добавления.":"Доступных наборов нет.");return;
      }
      if(op==="send"){
        const png=selected.startsWith("p"),title=selected.slice(1);
        const items=png?stamps.filter(a=>a.name===title).map(a=>({name:title,
          file:new File([Uint8Array.from(base64url.decode(a.png))],"stamp.png",{type:"image/png"})})):
          motion.filter(a=>a.pack===title);
        wait("Проверка стикеров…");
        const raw=await encodePack(title,png?"png":"animated",items,guard);
        try{guard();await link.postPack(raw);}finally{raw.fill(0);}
        guard();hint("Набор доступен 7 дней. Чтобы получить его, собеседнику нужно нажать «Найти наборы».");return;
      }
      if(!row)return;
      const raw=await link.routeBytes(row,guard);
      const pack=(()=>{try{return unpack(raw);}finally{raw.fill(0);}})();
      const {stamps:next,animations}=await inspectPack(pack,guard,i=>wait("Проверка · "+i+" / "+pack.items.length));
      if(next.length)await account.deviceSpace(profile,s=>{
        guard();
        const prior=s.stamps??[];
        const all=[...prior,...next.filter(a=>!prior.some(p=>p.id===a.id))];
        requireValue(all.length<=48&&JSON.stringify(all).length<=360000);
        s.stamps=all;added=all.length-prior.length;
      });
      if(animations.length){
        const prior=await account.motionShelf(profile),newItems=animations.filter(a=>!prior.some(p=>p.id===a.id));
        requireValue(prior.length+newItems.length<=24&&[...prior,...newItems].reduce((n,x)=>n+x.file.size,0)<=12*1048576);
        for(const a of newItems){
          guard();const all=await account.motionShelf(profile,{op:"add",kind:"animated",pack:pack.title,name:a.name,file:a.file});
          added++;guard();load(all.filter(x=>x.kind==="animated"));
        }
      }
      guard();hint(added?"Добавлено в «"+pack.title+"» · "+added:"Эти стикеры уже сохранены.");
    }catch{
      if(!job.signal.aborted)hint((added?"Уже сохранено · "+added+". ":"")+"Проверьте доступность устройства, размер набора и локальную проверку файлов.");
    }finally{if(task.current===job){task.current=null;wait("");}}
  }
  return <details className="dm-custom" onToggle={e=>{if(e.currentTarget.open)void act("open");else reset();}}>
    <summary>Обмен стикерпаками</summary>
    <p>Передаются название и все стикеры выбранного набора. Избранное остаётся личным. Для получения нужна связь с отправителем.</p>
    <div className="dm-options">
      <select aria-label="Набор для отправки" value={selected} disabled={disabled} onChange={e=>select(e.target.value)}>
        <option value="">Выберите набор</option>
        {names.map(n=><option key={n} value={n}>{n.slice(1)} · {n.startsWith("a")?"анимация":"стикеры"}</option>)}
      </select>
      <button type="button" disabled={disabled||!names.includes(selected)} onClick={()=>void act("send")}>Отправить набор</button>
      <button type="button" disabled={disabled} onClick={()=>void act("find")}>Найти наборы</button>
    </div>
    {(note||phase)&&<p role="status">{phase||note}</p>}
    {rows.map(r=><div className="dm-pack" key={r.id}>
      <small>Набор · {Math.ceil(r.size/1024)} КиБ · до {new Date(r.expires).toLocaleDateString("ru-RU")}</small>
      <button type="button" disabled={disabled} onClick={()=>void act("get",r)}>Проверить и добавить</button>
    </div>)}
  </details>;
}
