import {Star,ArrowLeft,ArrowRight,Plus,Layers} from "lucide-react";
import type {Stamp} from "../../core/identity/deviceSpace";
import {useRef,useState} from "react";
import {base64url} from "jose";
import {accountService,type Profile} from "../../core/identity/accountService";
import {cdrSanitizeUpload} from "../../core/security/cdr";
import {fileDigest} from "../../core/identity/attachmentCrypto";
import {requireValue} from "../../core/identity/accountCrypto";
import {useReplica} from "./useReplica";


// Выбор стикера прикрепляет только проверенное изображение.
async function stamp(file:File,name:string){
  const clean=await cdrSanitizeUpload(file);
  const source=await createImageBitmap(clean.file);
  try{
    const canvas=document.createElement("canvas");
    const scale=Math.min(1,144/Math.max(source.width,source.height));
    canvas.width=Math.max(1,Math.round(source.width*scale));canvas.height=Math.max(1,Math.round(source.height*scale));
    const ctx=canvas.getContext("2d");if(!ctx)throw Error();
    ctx.imageSmoothingQuality="high";
    ctx.drawImage(source,0,0,canvas.width,canvas.height);
    const raw=await new Promise<Blob>((ok,no)=>canvas.toBlob(b=>b?ok(b):no(),"image/png"));
    const result=await cdrSanitizeUpload(raw);
    const data=new Uint8Array(await result.file.arrayBuffer());
    return {name,png:base64url.encode(data),id:await fileDigest(data)};
  }finally{source.close();}
}
export default function PersonalStickers({profile,pick,busy}:{profile:Profile;pick:(file:File)=>void;busy:boolean}){
  const {data}=useReplica(profile),input=useRef<HTMLInputElement>(null);
  const [name,rename]=useState("Мои стикеры"),[notice,hint]=useState(""),[loading,load]=useState(false);
  const list=data?.stamps??[],sets=Array.from(new Set(list.map(s=>s.name)));
  const [query,search]=useState(""),[stars,onlyStars]=useState(false),[pending,ask]=useState("");
  const [newTitle,edit]=useState("");
  async function change(update:(items:Stamp[])=>Stamp[]){
    const session=accountService.uploadSignal();
    try{
      await accountService.deviceSpace(profile,s=>{
        session.throwIfAborted();
        const next=update([...(s.stamps??[])]);
        requireValue(next.length<=48&&JSON.stringify(next).length<=360000);
        s.stamps=next;
      });
      hint("");ask("");edit("");
    }catch{hint("Не удалось обновить набор. Проверьте название и свободное место.");}
  }
  function move(id:string,delta:number){
    return change(items=>{
      const i=items.findIndex(x=>x.id===id),j=items.map((x,j)=>({x,j})).filter(({x})=>x.name===items[i]?.name);
      const b=j[j.findIndex(t=>t.j===i)+delta]?.j;
      if(i>=0&&b!==undefined)[items[i],items[b]]=[items[b],items[i]];
      return items;
    });
  }
  async function add(file:File){
    const title=name.trim();
    if(!title||title.length>32||/[\p{Cc}\p{Cf}]/u.test(title)){hint("Введите название набора.");return;}
    load(true);hint("");
    try{
      const signal=accountService.uploadSignal();
      const art=await stamp(file,title);
      signal.throwIfAborted();
      await accountService.deviceSpace(profile,s=>{
        signal.throwIfAborted();
        const next=[...(s.stamps??[]).filter(a=>a.id!==art.id),art];
        requireValue(next.length<=48&&JSON.stringify(next).length<=360000);
        s.stamps=next;
      });
    }catch{hint("Проверьте изображение и свободное место в наборе.");}
    finally{load(false);}
  }
  return <details className="dm-custom dm-studio">
    <summary><Layers size={17}/> Мои стикеры <b>{list.length} / 48</b></summary>
    <div className="dm-options">
      <input maxLength={32} aria-label="Название набора" placeholder="Название набора" list="dm-packs" value={name} onChange={e=>rename(e.target.value)}/>
      <datalist id="dm-packs">{sets.map(x=><option key={x}>{x}</option>)}</datalist>
      <input type="file" hidden ref={input} disabled={loading||busy} accept="image/png,image/webp,image/jpeg" onChange={e=>{
        const file=e.target.files?.[0];e.target.value="";if(file)void add(file);
      }}/>
      <button type="button" disabled={!name.trim()||loading||busy} onClick={()=>input.current?.click()}><Plus size={16}/>Добавить</button>
    </div>
    <small>PNG, WebP или JPEG · до 350 КиБ на коллекцию</small>
    {notice&&<p role="status">{notice}</p>}
    {!!sets.length&&<div className="dm-options"><input type="search" aria-label="Поиск наборов" placeholder="Поиск наборов" value={query} onChange={e=>search(e.target.value)}/>
      <button type="button" aria-label="Избранные стикеры" aria-pressed={stars} onClick={()=>onlyStars(!stars)}><Star size={15}/></button></div>}
    {sets.filter(x=>x.toLowerCase().includes(query.trim().toLowerCase())&&(!stars||list.some(a=>a.name===x&&a.favorite))).map(x=><section className="dm-pack" key={x}>
      <strong>{x}</strong>
      <div className="dm-deck dm-stickers">
      {list.filter(a=>a.name===x&&(!stars||a.favorite)).map((a,index,group)=><div key={a.id}>
        <button type="button" disabled={busy} title="Прикрепить стикер" onClick={()=>pick(new File([new Uint8Array(base64url.decode(a.png))],"sticker.png",{type:"image/png",lastModified:0}))}>
          <img alt={x} className="dm-art" src={"data:image/png;base64,"+a.png.replace(/-/g,"+").replace(/_/g,"/")}/>
        </button>
        <div className="dm-mini">
          <button type="button" aria-label="Любимый стикер" aria-pressed={!!a.favorite} onClick={()=>void change(items=>items.map(t=>t.id===a.id?{...t,favorite:!t.favorite}:t))}><Star size={13}/></button>
          {!stars&&<>
            <button type="button" disabled={!index} aria-label="Сдвинуть влево" onClick={()=>void move(a.id,-1)}><ArrowLeft size={13}/></button>
            <button type="button" disabled={index===group.length-1} aria-label="Сдвинуть вправо" onClick={()=>void move(a.id,1)}><ArrowRight size={13}/></button>
          </>}
        </div>
        <button type="button" onClick={()=>pending===a.id?void change(items=>items.filter(t=>t.id!==a.id)):ask(a.id)}>{pending===a.id?"Удалить?":"Убрать"}</button>
      </div>)}
      </div>
      <div className="dm-options">
        {pending==="edit:"+x?<><input aria-label="Новое название набора" maxLength={32} value={newTitle} onChange={e=>edit(e.target.value)}/>
          <button type="button" disabled={!newTitle.trim()||sets.includes(newTitle.trim())||/[\p{Cf}\p{Cc}]/u.test(newTitle)}
            onClick={()=>void change(items=>items.map(t=>t.name===x?{...t,name:newTitle.trim()}:t))}>Сохранить</button>
          <button type="button" onClick={()=>ask("")}>Отмена</button></>:<>
          <button type="button" onClick={()=>{ask("edit:"+x);edit(x);}}>Переименовать</button>
          <button type="button" onClick={()=>pending==="del:"+x?void change(items=>items.filter(t=>t.name!==x)):ask("del:"+x)}>
            {pending==="del:"+x?"Да, удалить весь набор":"Удалить набор"}</button></>}
      </div>
    </section>)}
  </details>;
}
