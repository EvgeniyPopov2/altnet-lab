import {useEffect,useRef,useState} from "react";
import {Clapperboard,Copy,FileVideo,Radio} from "lucide-react";
import {MovieWriteError,fetchMovie,makeMovie,storeMovie,pendingMovies,forgetMovie,type PendingMovie,type MoviePlan} from "../core/sites/movieLibrary";
import {encodeMovie,type Encoding} from "../core/sites/movieEncoder";
import {fmt} from "./storageFormat";
import {useDownloads} from "./downloadContext";
import {TransferList} from "./DownloadCenter";
import type {PrivacyProfile} from "../core/policy/types";

import type {FrameChoice} from "../core/communities/videoFrames";

export default function MovieLibrary({profile,available,refresh,onPublished,onFrames}:{onFrames?:(cid:string,frames:FrameChoice[])=>void;profile:PrivacyProfile;available:number;refresh:()=>void;onPublished?:(plan:MoviePlan)=>void}){
  const [encoding,setEncoding]=useState<Encoding>("auto");
  const [mode,setMode]=useState<"publish"|"mirror">("publish");
  const [title,setTitle]=useState(""),[address,setAddress]=useState("");
  const [files,setFiles]=useState<File[]>([]),[plan,setPlan]=useState<MoviePlan>();
  const [note,setNote]=useState(""),[error,setError]=useState(""),[done,setDone]=useState(false);
  const [busy,setBusy]=useState(false),[percent,setPercent]=useState(0);
  const pending=useRef<AbortController|null>(null);
  const [jobs,setJobs]=useState<PendingMovie[]>([]);
  const [skipped,setSkipped]=useState(0);
  const serial=useRef(0);
  const {queue,state}=useDownloads();
  const remote=plan?.remote&&queue;
  const queued=state?.items.some(row=>row.root===plan?.root);
  const receipt=remote?state?.finished.find(row=>row.root===plan.root):undefined;
  const manualJobs=jobs.filter(j=>!state?.items.some(row=>row.root===j.root)&&!state?.finished.some(row=>row.root===j.root));
  const recent=state?.finished[0]?.root;
  const seen=useRef(recent);
  useEffect(()=>{
    if(!recent||recent===seen.current)return;
    seen.current=recent;
    refresh();
  },[recent,refresh]);
  useEffect(()=>()=>{serial.current++;pending.current?.abort();},[]);
  const updateJobs=()=>{
    void queue?.reload();
    const seq=++serial.current;
    void pendingMovies().then(list=>{if(serial.current===seq)setJobs(list);})
      .catch(()=>{if(serial.current===seq)setJobs([]);});
  };
  async function forget(root:string){
    setError("");
    try{await forgetMovie(root);updateJobs();}
    catch{setError("Не удалось убрать запись. Проверьте профиль.");}
  }
  const publishing=mode==="publish";
  const automatic=publishing && files.length===1 && encoding!=="source";
  const reset=()=>{setNote("");setError("");setDone(false);setPlan(undefined);setPercent(0);setSkipped(0);};
  async function run(store:boolean,resume?:string){
    if(pending.current)return;
    const c=pending.current=new AbortController();
    setBusy(true);setError("");setPercent(0);setSkipped(0);
    if(resume){setMode("mirror");setAddress("ipfs://"+resume);setPlan(undefined);setDone(false);}
    setNote(store?"Проверяем сохранённые части…":publishing?"Удаляем метаданные и проверяем дорожки…":profile==="anon"?"Ищем ролик через Tor. Ждём обновления списка копий…":"Запрашиваем описание ролика…");
    const progress=(a:number,b:number)=>{
      setPercent(Math.round(a*100/b));
      if(store)setNote(a<b-1?"Сохранено томов · "+a+" из "+(b-1):"Проверяем ролик и закрепляем оглавление…");
    };
    try{
      const input=resume??plan;
      if(store && input){
        const result=await storeMovie(input,progress,c.signal,profile);
        c.signal.throwIfAborted();
        setPlan(result.plan);setSkipped(result.skipped);setDone(true);
        try {
          const {cacheVerifiedSite}=await import("../core/sites/ipfsSiteCache");
          await cacheVerifiedSite(result.plan.car,result.plan.root,profile,c.signal);
          setNote("Видео закреплено. Вставьте ссылку в блок «Видео» конструктора или передайте контактам.");
        } catch {
          setNote("Видео закреплено. Для вставки в конструктор откройте ссылку в этом профиле.");
        }
      }else{
        const versions=automatic?await encodeMovie(files[0],encoding,profile,available,
          (label,value)=>{setNote(label);setPercent(value);},c.signal):files;
        if(automatic)setNote("Очищаем все версии перед вычислением CID…");
        let footage:{file:File;duration:number}|undefined;
        const prepared=publishing?await makeMovie(title,versions,automatic?
          (a,b)=>setPercent(90+Math.round(10*a/b)):progress,c.signal,(file,duration)=>{footage={file,duration};}):await fetchMovie(address,profile,c.signal);
        c.signal.throwIfAborted();
        let caption=automatic?"Версии готовы. Проверьте качество и размер перед раздачей.":"";
        if(onFrames&&footage){
          setNote("Выбираем кадры для обложки на этом устройстве…");
          const {file,duration}=footage;
          const frames=await import("../core/communities/videoFrames")
            .then(({filmFrames})=>filmFrames(file,duration,c.signal)).catch(()=>[]);
          c.signal.throwIfAborted();
          onFrames(prepared.root,frames);
          caption=frames.length?"Обложка готова. После закрепления откройте видео и проверьте кадр перед публикацией в канале.":
            "Не удалось подобрать кадр. Обложку можно добавить вручную в видеоканале.";
        }
        setPlan(prepared);setNote(caption);
      }
    }catch(e){
      setNote("");
      if(c.signal.aborted)setError(store?"Остановлено. Уже записанные части сохранены.":publishing?"Подготовка остановлена. Исходный файл сохранён.":"Проверка ссылки остановлена.");
      else if(store)setError(e instanceof MovieWriteError?e.message:resume?
        "Не удалось проверить сохранённые части. Проверьте доступ к хранилищу и целостность копий.":
        "Не удалось начать запись. Проверьте место и список загрузок. Одновременно можно сохранять до восьми заданий.");
      else setError(publishing && e instanceof Error ? e.message : "Не удалось проверить описание видео в этом профиле.");
    }finally{
      pending.current=null;setBusy(false);
      if(store){updateJobs();refresh();}
    }
  }
  return <details className="tc-film" open={onPublished?true:undefined} data-film-library onToggle={e=>{if(e.currentTarget.open)updateJobs();}}>
    <summary><Clapperboard size={16}/> Медиатека <span>WebM · MP4</span></summary>
    <TransferList compact/>
    {manualJobs.length>0 && !busy && <section className="tc-pending" aria-label="Незавершённые загрузки">
      <strong>Незавершённые загрузки · {manualJobs.length}</strong>
      {manualJobs.map(job=><div key={job.root} data-film-pending={job.root}>
        <code title={job.root}>{job.root.slice(0,12)}…{job.root.slice(-8)}</code>
        {job.damaged?<p>Не удалось прочитать запись</p>:<>
          <progress value={job.present} max={job.total} aria-label="Тома на устройстве"/>
          <span>{job.present} из {job.total} · {job.remote?"По ссылке":"Мой ролик"}</span>
          {!job.remote&&<p>Выберите те же файлы и название. Совпадающие части запишутся только один раз.</p>}
        </>}
        <div className="tc-actions">
          {job.remote&&<button type="button" data-film-resume onClick={()=>void run(true,job.root)}>Продолжить</button>}
          <button type="button" data-film-forget title="Записанные части сохранятся" onClick={()=>void forget(job.root)}>Убрать из списка</button>
        </div>
      </div>)}
    </section>}
    <div className="tc-actions">
      <button type="button" disabled={busy} aria-pressed={publishing} onClick={()=>{reset();setMode("publish");}}>Мой ролик</button>
      <button type="button" disabled={busy} aria-pressed={!publishing} onClick={()=>{reset();setMode("mirror");}}>Хранить по ссылке</button>
    </div>
    {publishing ? <>
      <label>Название видео<input data-film-title disabled={busy} maxLength={120} value={title} onChange={e=>{reset();setTitle(e.target.value);}}/></label>
      <label>Музыка или видео<span className="tc-film-file"><FileVideo size={16}/>{files.length ? "Выбрано файлов · "+files.length : "Выбрать файлы"}<input data-film-files disabled={busy} type="file" multiple accept=".webm,.mp4,.mkv,.avi,.mp3,.ogg,.opus,.flac,.m4a,.wav,.aac" onChange={e=>{reset();setFiles(Array.from(e.target.files??[]));}}/></span></label>
      {files.length===1 && <label>Подготовка медиа
        <select data-film-encoding disabled={busy} value={encoding} onChange={e=>{reset();setEncoding(e.target.value as Encoding);}}>
          <option value="auto">Авто · до 1080p</option>
          <option value="2160">До 4K · по ресурсам устройства</option>
          <option value="720">До 720p</option>
          <option value="360">Экономно · до 360p</option>
          <option value="source">Исходное качество · удалить метаданные</option>
        </select>
      </label>}
      {!plan && <p>{automatic?"Видео подготовим в VP9, музыку — в Opus. Для публикации сохраняется основная звуковая дорожка без субтитров. Это может занять несколько минут. Исходный файл останется без изменений.":
        files.length===1?"Сохраним основное видео и звук без повторного сжатия. Удалим теги, главы и дополнительные дорожки.":
        files.length?"Очистим каждую версию. Нужны одинаковые монтаж, кодеки и опорные кадры. До трёх версий, вместе до 1 ГиБ.":
        "Выберите один ролик для автоматической подготовки или до трёх готовых версий. Общий размер до 1 ГиБ."}</p>}
    </> : <label>Ссылка на видео или CID<input data-film-address disabled={busy} value={address} placeholder="ipfs://…" onChange={e=>{reset();setAddress(e.target.value);}}/></label>}
    {!plan && <button type="button" data-film-prepare disabled={busy || (publishing ? !files.length || !title.trim() : !address.trim())}
      onClick={()=>void run(false)}><FileVideo size={15}/>{publishing?"Подготовить видео":"Проверить ссылку"}</button>}
    {plan && <>
      <strong>{plan.title}</strong>
      <p>{plan.tracks.map(t=>(t.height?t.height+"p":"Opus")+" · "+fmt(t.size)).join(" / ")} · {plan.parts.size} томов</p>
      <code data-film-root>ipfs://{plan.root}</code>
      {!done && !queued && !receipt && <><p>Доступно {fmt(available)}. Закреплённые части смогут получать участники через {profile==="anon"?"Tor":"Yggdrasil"}. {profile==="fast"?"Для обмена с контактами включите приём копий в быстром профиле.":""} Остановка сохранит уже записанные части.</p>
        {remote?<><p>Очередь автоматически продолжит загрузку при входе в этот профиль.</p>
          <button type="button" data-film-store disabled={busy||!state?.online||state.busy}
            onClick={()=>void remote.enqueue(plan)}><Radio size={15}/>В очередь и раздавать</button></>:
          <button type="button" data-film-store disabled={busy||!!state?.active} onClick={()=>void run(true)}><Radio size={15}/>Закрепить и раздавать</button>}</>}
      {receipt&&<p role="status" data-film-result="saved">Видео закреплено. Адрес можно передать контактам.</p>}
      {(done||receipt) && onPublished && <button type="button" onClick={()=>onPublished(plan)}>Открыть в «Видео»</button>}
      {(done||receipt) && <button type="button" onClick={()=>void navigator.clipboard.writeText("ipfs://"+plan.root).then(()=>setNote("Ссылка скопирована."),()=>setError("Скопируйте адрес из строки выше."))}><Copy size={15}/>Скопировать ссылку</button>}
    </>}
    {busy && <div className="tc-actions"><span>{percent}%</span><progress max={100} value={percent} aria-label="Обработка видео"/><button type="button" onClick={()=>pending.current?.abort()}>Остановить</button></div>}
    {done && skipped>0 && <p data-film-skipped={skipped}>Уже были на устройстве · {skipped} из {plan?.parts.size}</p>}
    {note && <p role="status" data-film-result={done?"saved":"pending"}>{note}</p>}
    {error && <p role="alert">{error}</p>}
  </details>;
}
