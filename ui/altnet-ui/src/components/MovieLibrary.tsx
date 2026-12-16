import {useEffect,useRef,useState} from "react";
import {Clapperboard,Copy,FileVideo,Radio} from "lucide-react";
import {fetchMovie,makeMovie,storeMovie,type MoviePlan} from "../core/sites/movieLibrary";
import {fmt} from "./storageFormat";
import type {PrivacyProfile} from "../core/policy/types";

export default function MovieLibrary({profile,available,refresh}:{profile:PrivacyProfile;available:number;refresh:()=>void}){
  const [mode,setMode]=useState<"publish"|"mirror">("publish");
  const [title,setTitle]=useState(""),[address,setAddress]=useState("");
  const [files,setFiles]=useState<File[]>([]),[plan,setPlan]=useState<MoviePlan>();
  const [note,setNote]=useState(""),[error,setError]=useState(""),[done,setDone]=useState(false);
  const [busy,setBusy]=useState(false),[percent,setPercent]=useState(0);
  const pending=useRef<AbortController|null>(null);
  useEffect(()=>()=>pending.current?.abort(),[]);
  const publishing=mode==="publish";
  const reset=()=>{setNote("");setError("");setDone(false);setPlan(undefined);setPercent(0);};
  async function run(store:boolean){
    if(pending.current)return;
    const c=pending.current=new AbortController();
    setBusy(true);setError("");setPercent(0);
    setNote(store?"Закрепляем части…":publishing?"Проверяем дорожки и вычисляем CID…":"Запрашиваем описание ролика…");
    const progress=(a:number,b:number)=>setPercent(Math.round(a*100/b));
    try{
      if(store && plan){
        await storeMovie(plan,progress,c.signal);
        c.signal.throwIfAborted();
        setDone(true);
        try {
          const {cacheVerifiedSite}=await import("../core/sites/ipfsSiteCache");
          await cacheVerifiedSite(plan.car,plan.root,profile,c.signal);
          setNote("Видео закреплено. Вставьте ссылку в блок «Видео» конструктора или передайте контактам.");
        } catch {
          setNote("Видео закреплено. Для вставки в конструктор откройте ссылку в этом профиле.");
        }
      }else{
        const prepared=publishing?await makeMovie(title,files,progress,c.signal):await fetchMovie(address,profile);
        c.signal.throwIfAborted();
        setPlan(prepared);setNote("");
      }
    }catch(e){
      if(c.signal.aborted)setError("Остановлено. Уже записанные части сохранены.");
      else if(store)setError("Не все части записаны. Проверьте квоту, активный профиль и доступ к файлам. Повтор безопасен.");
      else setError(publishing && e instanceof Error ? e.message : "Не удалось проверить описание видео в этом профиле.");
    }finally{
      pending.current=null;setBusy(false);
      if(store)refresh();
    }
  }
  return <details className="tc-film" data-film-library>
    <summary><Clapperboard size={16}/> Медиатека <span>WebM · MP4</span></summary>
    <div className="tc-actions">
      <button type="button" disabled={busy} aria-pressed={publishing} onClick={()=>{reset();setMode("publish");}}>Мой ролик</button>
      <button type="button" disabled={busy} aria-pressed={!publishing} onClick={()=>{reset();setMode("mirror");}}>Хранить по ссылке</button>
    </div>
    {publishing ? <>
      <label>Название видео<input data-film-title disabled={busy} maxLength={120} value={title} onChange={e=>{reset();setTitle(e.target.value);}}/></label>
      <label>Видео и варианты качества<span className="tc-film-file"><FileVideo size={16}/>{files.length ? "Выбрано файлов · "+files.length : "Выбрать файлы"}<input data-film-files disabled={busy} type="file" multiple accept=".webm,.mp4" onChange={e=>{reset();setFiles(Array.from(e.target.files??[]));}}/></span></label>
      <p>До трёх версий одного ролика, вместе до 1 ГиБ. Для автоматической смены качества добавьте тот же монтаж в разных разрешениях с одинаковыми кодеками и опорными кадрами.</p>
    </> : <label>Ссылка на видео или CID<input data-film-address disabled={busy} value={address} placeholder="ipfs://…" onChange={e=>{reset();setAddress(e.target.value);}}/></label>}
    {!plan && <button type="button" data-film-prepare disabled={busy || (publishing ? !files.length || !title.trim() : !address.trim())}
      onClick={()=>void run(false)}><FileVideo size={15}/>{publishing?"Подготовить видео":"Проверить ссылку"}</button>}
    {plan && <>
      <strong>{plan.title}</strong>
      <p>{plan.tracks.map(t=>t.height+"p · "+fmt(t.size)).join(" / ")} · {plan.parts.size} томов</p>
      <code data-film-root>ipfs://{plan.root}</code>
      {!done && <><p>Доступно {fmt(available)}. Закреплённые части смогут получать участники через {profile==="anon"?"Tor":"Yggdrasil"}. {profile==="fast"?"Для обмена с контактами включите приём копий в быстром профиле.":""} Остановка сохранит уже записанные части.</p>
        <button type="button" data-film-store disabled={busy} onClick={()=>void run(true)}><Radio size={15}/>Закрепить и раздавать</button></>}
      {done && <button type="button" onClick={()=>void navigator.clipboard.writeText("ipfs://"+plan.root).then(()=>setNote("Ссылка скопирована."),()=>setError("Скопируйте адрес из строки выше."))}><Copy size={15}/>Скопировать ссылку</button>}
    </>}
    {busy && <div className="tc-actions"><progress max={100} value={percent} aria-label="Обработка видео"/><button type="button" onClick={()=>pending.current?.abort()}>Остановить</button></div>}
    {note && <p role="status" data-film-result={done?"saved":"pending"}>{note}</p>}
    {error && <p role="alert">{error}</p>}
  </details>;
}
