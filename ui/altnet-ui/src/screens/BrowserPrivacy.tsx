import {useEffect,useRef,useState} from "react";
import {ArrowUpRight,History,Languages,LockKeyhole,ShieldCheck,Trash2,X} from "lucide-react";
import {publicWebsite,torWeb,type WebState} from "../core/sites/torWeb";
import type {PrivacyProfile} from "../core/policy/types";
import "./browserPrivacy.css";

export function WebVisit({address,profile,close,settings}:{address:string;profile:PrivacyProfile;close:()=>void;settings:()=>void}){
  const [failed,fail]=useState(false),[busy,wait]=useState(false);
  let page:URL|undefined;
  try{page=publicWebsite(address);}catch{ /* Адрес не пройдёт проверку и в Gecko. */ }
  const enabled=profile==="anon"&&!!page&&!!(window.altNetRecords?.linuxSites||window.altNetSecurity?.torWeb)&&location.protocol==="resource:";
  return <section className="tw-visit">
    <div><LockKeyhole size={17}/> Внешний браузер · HTTPS</div>
    <h2>{page?.hostname??"Адрес недоступен"}</h2>
    <p>Сетевой запрос не выполнялся. {profile!=="anon"?"Для выхода через Tor выберите анонимный профиль самостоятельно.":
      !page?"Введите общедоступный домен без логина и нестандартного порта.":
      !enabled?"Откройте сайт в приложении AltNet. Прямой выход отключён.":
      "Откроется приватная вкладка через Tor. Вернуться можно кнопкой «В AltNet» или Alt + Shift + A. Вход в аккаунт может раскрыть личность владельцу сайта."}</p>
    {page&&<details><summary>Проверить адрес</summary><bdi>{page.href}</bdi></details>}
    {failed&&<p role="alert">Открыть сайт не удалось. Подключите Tor, затем вернитесь к сайту кнопкой «В AltNet» и повторите открытие.</p>}
    <footer>{enabled&&<button type="button" disabled={busy} data-tor-open onClick={()=>{
      wait(true);fail(false);void torWeb("start",address).then(close,()=>{wait(false);fail(true);});
    }}>Открыть в интернете <ArrowUpRight size={17}/></button>}
      <button type="button" onClick={settings}>Приватность</button><button type="button" onClick={close}>Отмена</button></footer>
  </section>;
}

export function BrowserPrivacy({profile,closed,clear,open,close}:{profile:PrivacyProfile;closed:string[];
  clear:()=>void;open:(url:string)=>void;close:()=>void}){
  const dialog=useRef<HTMLDialogElement>(null);
  const [state,set]=useState<WebState>(),[error,say]=useState(""),[query,search]=useState("");
  const [host,type]=useState(""),[action,choose]=useState("skip"),[clean,done]=useState(false);
  const native=profile==="anon"&&!!(window.altNetRecords?.linuxSites||window.altNetSecurity?.torWeb)&&location.protocol==="resource:";
  useEffect(()=>{
    dialog.current?.showModal();
    let live=true;
    if(native)void torWeb("read","state").then(s=>{if(live)set(s);},()=>{if(live)say("Проверьте доступ к профилю и приватный режим Tor.");});
    return ()=>{live=false;};
  },[native]);
  const [saving,setSaving]=useState(false);
  function change(op:"configure"|"delete"|"stop",key:string,value?:string|boolean|{host:string;action:string}){
    if(saving)return;
    setSaving(true);say("");
    void torWeb(op,key,value).then(s=>{
      if(key==="rule"&&op==="configure"&&typeof value==="object"&&value.action!=="default")type("");
      if(op==="stop"){clear();close();}else set(s);
    },()=>say("Не удалось применить изменение. Проверьте, открыт ли профиль.")).finally(()=>setSaving(false));
  }
  return <dialog className="browser-menu tw-settings" ref={dialog} onClose={close} aria-label="История и приватность">
    <header><h2>История и приватность</h2><button className="browser-icon-button" aria-label="Закрыть настройки" onClick={close}><X size={18}/></button></header>
    <p>{profile==="anon"?"Анонимный · Tor":"Быстрый · Yggdrasil"} · Только текущий сеанс</p>
    <h3><History size={17}/> Вкладки AltNet</h3>
    <p>Очистка удаляет переходы назад и вперёд и список закрытых вкладок этого профиля. Открытые страницы, закладки и загрузки сохранятся.</p>
    {!clean&&closed.map((title,i)=><div className="tw-row" key={i}>{title}</div>)}
    <button className="tw-control" onClick={()=>{clear();done(true);}} disabled={clean}><Trash2 size={15}/>{clean?"История вкладок очищена":"Очистить историю вкладок"}</button>
    {error&&<p role="alert">{error}</p>}
    {!native?<p>{profile==="anon"?"Управление интернет-сайтами доступно в приложении AltNet.":"Интернет-вкладки Tor недоступны в быстром профиле."}</p>:state&&<fieldset disabled={saving} style={{border:0,padding:0,minWidth:0,margin:0}} aria-busy={saving}>
      <h3><Languages size={17}/> Перевод сайтов Tor</h3>
      <select aria-label="Автоперевод сайтов Tor" value={state.language} onChange={e=>change("configure","language",e.target.value)}>
        <option value="off">Только по кнопке</option><option value="ru">Автоматически на русский</option><option value="en">Автоматически на английский</option>
      </select>
      <p>Перевод появится в панели чтения поверх страницы. Текст обрабатывается на устройстве. Язык можно поменять и в самой вкладке.</p>
      <h3><ShieldCheck size={17}/> Права сайтов</h3>
      <p>Кнопка «Права» во вкладке позволяет дополнительно запретить камеру, микрофон, уведомления и геопозицию. Здесь можно ограничить конкретный домен.</p>
      <form onSubmit={e=>{e.preventDefault();try{
        const site=publicWebsite("https://"+host.trim());
        if(site.pathname!=="/"||site.search||site.hash)throw Error();
        change("configure","rule",{host:site.hostname,action});
      }catch{say("Введите домен, например example.org");}}}>
        <input aria-label="Домен" required autoComplete="off" placeholder="example.org" value={host} onChange={e=>type(e.target.value)}/>
        <select aria-label="Правило сайта" value={action} onChange={e=>choose(e.target.value)}>
          <option value="skip">Без автоперевода</option><option value="block">Запретить запросы</option>
        </select><button className="tw-control">Добавить</button>
      </form>
      {state.rules.map(([domain,mode])=><div className="tw-row" key={domain}>
        <span>{domain}<small>{mode==="block"?"Запросы запрещены":"Без автоперевода"}</small></span>
        <button onClick={()=>change("configure","rule",{host:domain,action:"default"})}>Сбросить</button></div>)}
      <h3><History size={17}/> Посещения сайтов Tor</h3>
      <label><input type="checkbox" checked={state.remember} onChange={e=>change("configure","history",e.target.checked)}/> Запоминать домены до конца сеанса</label>
      <p>До 100 доменов во вкладках, открытых из AltNet. Записывается время последнего посещения. Выключение очищает журнал.</p>
      {state.remember&&<>
        <input type="search" aria-label="Поиск по истории Tor" value={query} onChange={e=>search(e.target.value)} placeholder="Найти домен"/>
        {state.log.filter(row=>row.host.includes(query.trim().toLowerCase())).map(row=><div className="tw-row" key={row.host}>
          <button onClick={()=>open("https://"+row.host+"/")}>{row.host}</button><small>{new Date(row.at).toLocaleTimeString("ru-RU")}</small>
          <button onClick={()=>change("delete","history",row.host)} aria-label={"Удалить "+row.host}><X size={17}/></button></div>)}
        <button className="tw-control" disabled={!state.log.length} onClick={()=>change("delete","history","")}>Очистить журнал Tor</button>
      </>}
      <h3><LockKeyhole size={17}/> Завершение сеанса</h3>
      <p>Открыто вкладок Tor из AltNet — {state.count}. Закройте их, чтобы сбросить правила, перевод и журнал. Для смены цепочек и очистки cookies используйте «Новую личность» Tor Browser.</p>
      <button className="tw-control" onClick={()=>{if(window.confirm("Закрыть вкладки Tor, открытые из AltNet, и очистить историю? Несохранённые формы будут потеряны."))change("stop","reset");}}>Закрыть вкладки Tor и сбросить сеанс</button>
    </fieldset>}
  </dialog>;
}
