import {useEffect,useRef,useState,useSyncExternalStore} from "react";
import {ArrowRight, BookOpen, CircleHelp, HardDrive, Headphones, Map, Radio, X} from "lucide-react";
import type {PrivacyProfile} from "../core/policy/types";
import {DownloadButton} from "./DownloadCenter";
import {useDownloads} from "./downloadContext";
import {PreviewUsage} from "./NetworkCenter";
import "./firstSteps.css";

const setting="altnet.guide.v1";
function subscribe(refresh:()=>void){
  window.addEventListener("storage",refresh);
  window.addEventListener(setting,refresh);
  return ()=>{window.removeEventListener("storage",refresh);window.removeEventListener(setting,refresh);};
}
function read(){try{return localStorage.getItem(setting)!=="hidden";}catch{return true;}}
export function useHints(){return useSyncExternalStore(subscribe,read,()=>true);}
function toggle(value:boolean){
  if(value)localStorage.removeItem(setting);
  else localStorage.setItem(setting,"hidden");
  window.dispatchEvent(new Event(setting));
}

type Routes={browser:()=>void;music:()=>void;explore:()=>void;builder:()=>void;profile:()=>void};
const articles=[
  {id:"start",name:"С чего начать",route:"profile",action:"Открыть профиль",steps:[
    "Создайте учётную запись и сохраните резервную копию отдельно от кода. Если у вас уже есть AltNet, выберите «Подключить это устройство».",
    "У вас две отдельные карточки. Для обычных сайтов выберите анонимную, для видеозвонков — быструю. Проверьте профиль перед обменом контактами.",
    "Откройте «Путешествия», найдите сообщество по интересам. Участники сами хранят материалы и помогают доставлять их друг другу."]},
  {id:"web",name:"Как открыть сайт",route:"browser",action:"К поиску",steps:[
    "Для поиска по сообществам выберите «Внутри AltNet». Ссылку alt:// или ipfs:// вставьте целиком.",
    "В анонимном профиле выберите «Интернет». Введите запрос или адрес HTTPS и проверьте сайт перед открытием. Запрос получит DuckDuckGo.",
    "При первом подключении следуйте подсказкам браузера. Вернуться можно кнопкой «В AltNet» или Alt + Shift + A."]},
  {id:"listen",name:"Музыка в дороге",route:"music",action:"Открыть музыку",steps:[
    "Откройте «Музыку» → «С устройства». Выберите один или несколько аудиофайлов. Они проигрываются без сети и не публикуются.",
    "Перейдите в сообщения. Управление останется в мини-плеере. При закрытии плеера или блокировке профиля локальная очередь исчезнет, а файлы останутся на устройстве.",
    "Плейлист хранит ссылки. Перед поездкой сохраните запись в медиатеке, если эта функция доступна, и проверьте её без сети. Поток требует связи с источником."]},
  {id:"space",name:"Зачем хранить чужие файлы",route:"profile",action:"К настройкам места",steps:[
    "У сайта может быть несколько источников. Закрепляя копию, вы помогаете другим открыть её, пока автор офлайн. Одна копия не гарантирует постоянного доступа.",
    "На диске отдельно учитываются кэш просмотра, ваши загрузки и раздача. Закреплённое не очищается вместе с кэшем. Снимайте закрепление только с тех копий, которые вам больше не нужны.",
    "В разделе «Место и трафик» проверьте свободное место и резерв для себя. На ограниченном тарифе начните без раздачи. Увеличивайте квоту только по собственному желанию."]},
  {id:"pair",name:"Один аккаунт на двух устройствах",route:"profile",action:"К устройствам",steps:[
    "На новом устройстве выберите «Подключить это устройство». На основном откройте «Устройства» → «Подтвердить новое устройство».",
    "Сверьте код на обоих экранах, подтвердите запрос и передайте ответ обратно. Никому не пересылайте секретный код вместе с запросом.",
    "Выберите один профиль на обоих устройствах. Разрешите историю с обеих сторон и проверьте «Обмен изменениями устройств». До проверки входа сохраните старое устройство и резервную копию."]},
  {id:"bridge",name:"Если нет подключения",route:"profile",action:"К настройкам сети",steps:[
    "Сначала проверьте профиль и режим паники. Выход в интернет через внешний браузер доступен в анонимном профиле.",
    "Мост — дополнительная точка входа в Tor. Если соединение работает, менять ничего не требуется. На Windows мосты внешнего браузера находятся в настройках подключения.",
    "На Ubuntu при включённых мостах AltNet проверяет варианты из каталога. Для своего моста вставьте полную строку в «Мосты Tor». Не отправляйте её в общие чаты."]},
  {id:"make",name:"Свой сайт в AltNet",route:"builder",action:"Открыть конструктор",steps:[
    "Выберите шаблон или добавьте секцию. На телефоне нажмите на нужную ячейку, затем выберите виджет. На ПК можно перетащить его.",
    "Вставляйте программный код только как текст для чтения. Проверьте вид страницы на телефоне и настольном экране до публикации."]},
  {id:"join",name:"Как помочь сообществу",route:"explore",action:"Найти сообщество",steps:[
    "Начните с темы, в которой разбираетесь. Составьте подборку, поделитесь своей записью или помогите новичку найти нужный канал.",
    "Хотите следить за порядком? Обсудите с администраторами роль модератора. Доступ выдаёт команда сервера."]}
] as const;
type Topic=typeof articles[number]["id"];
const demos=import.meta.glob<string>("./guide/*.gif",{query:"?inline",import:"default"});
function Demo({topic}:{topic:Topic}){
  const [url,set]=useState("");
  const loader=demos["./guide/"+topic+".gif"];
  if(!loader)return null;
  return <div className="gs-demo">
    <button className="an-text-action" type="button" onClick={()=>url?set(""):void loader().then(set,()=>set("error"))}>{url?"Скрыть пример":"Показать анимацию"}</button>
    {url==="error"?<p>Анимацию не удалось загрузить. Шаги описаны выше.</p>:url&&<img src={url} alt="Показ шагов в интерфейсе AltNet"/>}
  </div>;
}
export function Guide({routes,close,initial}:{routes:Routes;close:()=>void;initial:Topic}){
  const dialog=useRef<HTMLDialogElement>(null);
  const [id,select]=useState<Topic>(initial);
  const active=articles.find(a=>a.id===id)!;
  useEffect(()=>{dialog.current?.showModal();},[]);
  return <dialog className="gs-dialog" aria-label="Справка AltNet" ref={dialog} onClose={close}>
    <header><BookOpen size={19}/>Справка AltNet<button aria-label="Закрыть справку" type="button" onClick={close}><X size={20}/></button></header>
    <div className="gs-layout"><nav aria-label="Статьи">{articles.map(a=>
      <button key={a.id} aria-pressed={a.id===id} onClick={()=>select(a.id)}>{a.name}</button>)}</nav>
      <article><h2>{active.name}</h2><ol>{active.steps.map(step=><li key={step}>{step}</li>)}</ol>
        <Demo key={id} topic={id}/>
        <button className="gs-action" onClick={()=>{
          close();routes[active.route]();
          if(id==="pair"||id==="space"||id==="bridge"){
            const selector=id==="pair"?"[aria-label='Устройства и резервирование'],[data-identity-open=enroll]":id==="space"?"[data-settings-space]":"[data-settings-bridge]";
            let count=0;
            const reveal=()=>{
              const el=document.querySelector<HTMLElement>(selector);
              if(!el&&++count<35){requestAnimationFrame(reveal);return;}
              if(el instanceof HTMLDetailsElement)el.open=true;
              el?.scrollIntoView({block:"start"});
              (el?.querySelector("summary")??el)?.focus({preventScroll:true});
            };
            requestAnimationFrame(reveal);
          }
        }}>{active.action} <ArrowRight size={16}/></button>
      </article>
    </div><HintSetting/>
  </dialog>;
}
function HintSetting(){
  const hints=useHints();
  const [error,setError]=useState(false);
  return <div className="gs-opt"><label><input checked={hints} type="checkbox" onChange={e=>{
    try{toggle(e.target.checked);setError(false);}catch{setError(true);}
  }}/> Показывать советы</label><small>Предупреждения безопасности остаются включёнными.</small>
    {error&&<p role="status">Не удалось сохранить выбор на этом устройстве.</p>}</div>;
}
export function WelcomeGuide({open,music}:{open:()=>void;music:()=>void}){
  const hints=useHints();
  if(!hints)return null;
  return <aside className="gs-welcome"><Map size={23}/><div><b>Первый день в AltNet</b>
    <small>Как подключить второе устройство, найти сайт и помочь сообществу</small></div>
    <button onClick={open}>С чего начать <ArrowRight size={15}/></button><button onClick={music}><Headphones size={16}/> Музыка в дороге</button></aside>;
}
export function QuickSettings({profile,panic,help}:{profile:PrivacyProfile;panic:boolean;help:()=>void}){
  const {queue,state}=useDownloads();
  const [failed,setFailed]=useState(false);
  const [space,setSpace]=useState(false);
  const [unavailable,missing]=useState(false);
  const openSettings=(target:string)=>{
    const button=document.querySelector<HTMLButtonElement>(target);
    missing(!button||button.disabled);
    if(button&&!button.disabled)button.click();
  };
  const win=location.protocol==="resource:"&&!!window.altNetSecurity?.torWeb;
  const managed=!!window.altNetRecords?.linuxSites||!!document.querySelector('meta[name="altnet-session"]')&&!win;
  return <section className="an-pref-section gs-panel" aria-label="Быстрые настройки">
    <header><CircleHelp size={20}/><h2>Настройки и помощь</h2></header>
    <details data-settings-space onToggle={e=>setSpace(e.currentTarget.open)}><summary><HardDrive size={19}/>Место и трафик</summary>
      <p>Кэш просмотра очищается автоматически. Закреплённые копии помогают другим и занимают место до снятия закрепления. Квота ограничивает раздачу, а не все данные приложения.</p>
      {space&&(panic?<p>Сетевые операции остановлены режимом паники.</p>:queue&&state?<DownloadButton storage/>:<>
        <PreviewUsage key={profile} profile={profile}/>
        {win&&profile==="anon"&&window.altNetSecurity?.torCopies?<button type="button" className="gs-action"
          onClick={()=>openSettings("[data-tor-copies]")}>Лимит раздачи и свободное место</button>:
          <p>Управление раздачей и расписанием доступно в сетевом центре клиента Ubuntu после входа.{win?" Для копий через Tor выберите анонимный профиль.":""}</p>}
      </>)}
    </details>
    <details data-settings-bridge><summary><Radio size={19}/>Подключение и мосты Tor</summary>
      <p>Если сайты уже открываются, менять мост не нужно. Строка личного моста хранится на этом устройстве.</p>
      {panic?<p>В режиме паники подключение приостановлено.</p>:win?profile!=="anon"?<p>Для настройки внешнего браузера выберите анонимный профиль.</p>:<>
        <p>Во внешнем браузере откройте раздел мостов и выберите встроенный мост или вставьте свой. Для возврата нажмите «В AltNet».</p>
        <button className="gs-action" onClick={()=>{setFailed(false);void window.altNetSecurity?.torWeb?.("bridges","").catch(()=>setFailed(true));}}>Настроить мосты</button>
        {failed&&<p role="alert">Откройте анонимную карточку и проверьте подключение.</p>}
      </>:managed?<><p>В режиме «Мосты AltNet» клиент проверяет мосты и ищет замену при обрыве. Можно обновить список или добавить адрес вручную.</p>
        <button className="gs-action" onClick={()=>openSettings("[data-bridge-open]")}>Открыть мосты Tor</button></>:<p>Управление мостами доступно в приложении AltNet.</p>}
    </details>
    {unavailable&&<p role="status">Раздел сейчас недоступен. Проверьте профиль и повторите попытку.</p>}
    <button className="an-pref-row" type="button" onClick={help}><BookOpen size={18}/><span><b>Справка AltNet</b><small>Первые шаги и примеры</small></span><ArrowRight size={16}/></button>
    <HintSetting/>
  </section>;
}
