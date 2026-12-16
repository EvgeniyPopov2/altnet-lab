import {useEffect,useRef,useState} from "react";
import {Clapperboard,Copy,FileVideo,Radio} from "lucide-react";
import {fetchMovie,makeMovie,storeMovie,type MoviePlan} from "../core/sites/movieLibrary";
import {encodeMovie,type Encoding} from "../core/sites/movieEncoder";
import {fmt} from "./storageFormat";
import type {PrivacyProfile} from "../core/policy/types";

export default function MovieLibrary({profile,available,refresh}:{profile:PrivacyProfile;available:number;refresh:()=>void}){
  const [encoding,setEncoding]=useState<Encoding>("auto");
  const [mode,setMode]=useState<"publish"|"mirror">("publish");
  const [title,setTitle]=useState(""),[address,setAddress]=useState("");
  const [files,setFiles]=useState<File[]>([]),[plan,setPlan]=useState<MoviePlan>();
  const [note,setNote]=useState(""),[error,setError]=useState(""),[done,setDone]=useState(false);
  const [busy,setBusy]=useState(false),[percent,setPercent]=useState(0);
  const pending=useRef<AbortController|null>(null);
  useEffect(()=>()=>pending.current?.abort(),[]);
  const publishing=mode==="publish";
  const automatic=publishing && files.length===1 && encoding!=="source";
  const reset=()=>{setNote("");setError("");setDone(false);setPlan(undefined);setPercent(0);};
  async function run(store:boolean){
    if(pending.current)return;
    const c=pending.current=new AbortController();
    setBusy(true);setError("");setPercent(0);
    setNote(store?"Закрепляем части…":publishing?"Проверяем дорожки и вычисляем CID…":profile==="anon"?"Ищем ролик через Tor. Ждём обновления списка копий…":"Запрашиваем описание ролика…");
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
        const versions=automatic?await encodeMovie(files[0],encoding,profile,available,
          (label,value)=>{setNote(label);setPercent(value);},c.signal):files;
        if(automatic)setNote("Вычисляем CID…");
        const prepared=publishing?await makeMovie(title,versions,automatic?
          (a,b)=>setPercent(90+Math.round(10*a/b)):progress,c.signal):await fetchMovie(address,profile,c.signal);
        c.signal.throwIfAborted();
        setPlan(prepared);setNote(automatic?"Версии готовы. Проверьте качество и размер перед раздачей.":"");
      }
    }catch(e){
      if(c.signal.aborted)setError(store?"Остановлено. Уже записанные части сохранены.":"Подготовка остановлена. Исходное видео сохранено.");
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
      {files.length===1 && <label>Подготовка видео
        <select data-film-encoding disabled={busy} value={encoding} onChange={e=>{reset();setEncoding(e.target.value as Encoding);}}>
          <option value="auto">Авто · до 1080p</option>
          <option value="720">До 720p</option>
          <option value="360">Экономно · до 360p</option>
          <option value="source">Исходник без обработки</option>
        </select>
      </label>}
      {!plan && <p>{automatic?"Создадим версии на этом устройстве с учётом разрешения, памяти, процессора и квоты. Исходный файл останется без изменений.":
        files.length===1?"Публикуется выбранный файл с его исходными дорожками и метаданными.":
        files.length?"Для ручного набора нужны одинаковые монтаж, кодеки и опорные кадры. До трёх версий, вместе до 1 ГиБ.":
        "Выберите один ролик для автоматической подготовки или до трёх готовых версий. Общий размер до 1 ГиБ."}</p>}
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
    {busy && <div className="tc-actions"><span>{percent}%</span><progress max={100} value={percent} aria-label="Обработка видео"/><button type="button" onClick={()=>pending.current?.abort()}>Остановить</button></div>}
    {note && <p role="status" data-film-result={done?"saved":"pending"}>{note}</p>}
    {error && <p role="alert">{error}</p>}
  </details>;
}
