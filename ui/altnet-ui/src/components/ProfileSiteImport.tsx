import {useEffect,useRef,useState} from "react";
import type {PrivacyProfile} from "../core/policy/types";
import type {VerifiedSite} from "../core/sites/ipfsSitePackage";
import {importSiteCar} from "../core/sites/importSiteCar";
import {workspaceRecords} from "../core/nativeWorkspaceRecords";

type Props={profile:PrivacyProfile;root:string;mesh:boolean;onReady:(site:VerifiedSite)=>void};
export default function ProfileSiteImport({profile,root,mesh,onReady}:Props){
  const [file,setFile]=useState<File|null>(null);
  const [onion,setOnion]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const pending=useRef<AbortController|null>(null);
  const contacts=profile==="anon" && (!!workspaceRecords() || (window.location.protocol==="resource:" && !!window.altNetSecurity?.contactCar));
  useEffect(()=>{
    // Отложенный старт исключает повторный запрос при повторном монтировании React.
    const start=contacts?window.setTimeout(()=>void load("contacts"),0):undefined;
    return ()=>{window.clearTimeout(start);pending.current?.abort();pending.current=null;};
  },[contacts,profile,root]);
  async function load(source:"file"|"onion"|"mesh"|"contacts"){
    if(pending.current || (source==="mesh" && !mesh))return;
    const request=new AbortController();
    pending.current=request;
    setBusy(true);setError("");
    try {
      const site=await importSiteCar(source==="file"?{source,file}:source==="onion"?{source,onion}:{source},root,profile,request.signal);
      if(!request.signal.aborted)onReady(site);
    }catch(e){
      if(!request.signal.aborted)setError(source==="contacts"?"Через Tor не удалось получить проверенную копию. Проверьте обмен карточками и повторите поиск, когда автор или контакт с закреплённой копией будет в сети.":e instanceof Error?e.message:"Не удалось проверить сайт.");
    }finally{
      if(pending.current===request)pending.current=null;
      if(!request.signal.aborted)setBusy(false);
    }
  }
  return <section className="browser-profile-import" aria-label="Получить сайт по CID">
    <h2>Локальная копия IPFS не найдена</h2>
    <code dir="ltr">{root}</code>
    <p>AltNet сверит содержимое с этим CID и сохранит копию только в {profile==="anon"?"анонимном":"быстром"} профиле. Сайт не попадёт в ваши публикации.</p>
    <fieldset disabled={busy}>
      {contacts && <button type="button" onClick={()=>void load("contacts")}>Повторить поиск у контактов через Tor</button>}
      <label>Файл CAR<input type="file" accept=".car,application/vnd.ipld.car" onChange={e=>{setFile(e.target.files?.[0]??null);setError("");}}/></label>
      <button type="button" disabled={!file} onClick={()=>void load("file")}>Проверить и открыть</button>
      {profile==="anon"?<details>
        <summary>Получить через Tor</summary>
        <label>Адрес onion-шлюза<input type="text" autoComplete="off" spellCheck={false} value={onion} onChange={e=>setOnion(e.target.value)}/></label>
        <p>Указанный шлюз получит запрос с этим CID.</p>
        <button type="button" disabled={!onion.trim()} onClick={()=>void load("onion")}>Получить через Tor и открыть</button>
      </details>:mesh && <button type="button" onClick={()=>void load("mesh")}>Получить через Yggdrasil и открыть</button>}
    </fieldset>
    {busy && <div role="status">Получаем и проверяем сайт… <button type="button" onClick={()=>{pending.current?.abort();pending.current=null;setBusy(false);}}>Отмена</button></div>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
