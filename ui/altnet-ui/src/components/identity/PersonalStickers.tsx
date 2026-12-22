import {useState} from "react";
import {base64url} from "jose";
import {accountService,type Profile} from "../../core/identity/accountService";
import {cdrSanitizeUpload} from "../../core/security/cdr";
import {fileDigest} from "../../core/identity/attachmentCrypto";
import {requireValue} from "../../core/identity/accountCrypto";
import {useReplica} from "./useReplica";


// User artwork stays on this device. The recipient gets a regular checked image, never arbitrary markup.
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
  const {data}=useReplica(profile);
  const [name,rename]=useState("Мои стикеры"),[notice,hint]=useState(""),[loading,load]=useState(false);
  const list=data?.stamps??[],sets=Array.from(new Set(list.map(s=>s.name)));
  async function add(file:File){
    const title=name.trim();
    if(!title||/[\p{Cc}\p{Cf}]/u.test(title)){hint("Введите название набора.");return;}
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
  return <details className="dm-custom">
    <summary>Мои стикеры · {list.length}</summary>
    <p>Локальные наборы до 48 стикеров и 350 КиБ. Для движения используйте «GIF и анимации». Адресат получит проверяемое изображение.</p>
    <label>Набор <input maxLength={32} list="dm-packs" value={name} onChange={e=>rename(e.target.value)}/></label>
    <datalist id="dm-packs">{sets.map(x=><option key={x}>{x}</option>)}</datalist>
    <label>Добавить <input type="file" disabled={loading||busy} accept="image/png,image/webp,image/jpeg" onChange={e=>{
      const file=e.target.files?.[0];e.target.value="";if(file)void add(file);
    }}/></label>
    {notice&&<p role="status">{notice}</p>}
    {sets.map(x=><div key={x}><strong>{x}</strong><div className="dm-deck dm-stickers">
      {list.filter(a=>a.name===x).map(a=><div key={a.id}>
        <button type="button" disabled={busy} title="Прикрепить стикер" onClick={()=>pick(new File([new Uint8Array(base64url.decode(a.png))],"sticker.png",{type:"image/png",lastModified:0}))}>
          <img alt={x} className="dm-art" src={"data:image/png;base64,"+a.png.replace(/-/g,"+").replace(/_/g,"/")}/>
        </button>
        <button type="button" onClick={()=>void accountService.deviceSpace(profile,s=>{s.stamps=s.stamps?.filter(r=>r.id!==a.id);}).catch(()=>hint("Не удалось удалить стикер."))}>Убрать</button>
      </div>)}
    </div></div>)}
  </details>;
}
