import {JoinLink} from "./GroupManagement";
import {MediaDoors,type MediaTab} from "./MediaShelf";
import { useState } from "react";
import {receivedBoard} from "../core/communities/useChannels";
import {CommunityCard,CommunityEditor} from "./Community";
import {topics,matchesCommunity} from "../core/communities/directory";
import type {Communities} from "../core/communities/useCommunities";
import { ArrowRight, ChevronDown, Compass, Plus, Search, X } from "lucide-react";
import { RoomMark } from "../design/MotifArt";

const catalogue = [
  { id: "wt", name: "War Thunder", category: "Игры", online: 1240, tags: ["тактика", "сквад"], callsign: "studio-main" },
  { id: "mid", name: "Midjourney", category: "Искусство", online: 12000, tags: ["image-gen", "ai"], callsign: "me" },
  { id: "altdev", name: "AltNet Dev", category: "Технологии", online: 53, tags: ["p2p", "ipfs"], callsign: "studio-notes" },
  { id: "cheb", name: "Cheburashka Lab", category: "Образование", online: 302, tags: ["вики", "файлы"], callsign: "studio-library" },
  { id: "synth", name: "Synthwave Radio", category: "Музыка", online: 860, tags: ["lofi", "24/7"], callsign: "leo" },
];
const categories = ["Все", "Игры", "Музыка", "Развлечения", "Технологии", "Образование", "Искусство"];

function Examples({ servers, onOpenServer }: { servers: { id: string }[]; onOpenServer: (id: string) => void }) {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("Все");
  const term = query.trim().toLocaleLowerCase("ru");
  const filtered = catalogue.filter(s => (category === "Все" || s.category === category)
    && [s.name, ...s.tags].some(word => word.toLocaleLowerCase("ru").includes(term)));
  return <section className="an-explore" aria-label="Каталог сообществ">
    <header><h1>Примеры сообществ</h1><small>Демонстрационный каталог</small></header>
    <label className="an-explore-search"><Search size={18}/><input type="search" aria-label="Поиск сообществ" value={query} onChange={e => setQuery(e.target.value)} placeholder="Название или тег"/>
      {query && <button type="button" aria-label="Очистить поиск" onClick={() => setQuery("")}><X size={16}/></button>}</label>
    <div className="an-filters" role="group" aria-label="Категория">{categories.map(c =>
      <button type="button" key={c} aria-pressed={c === category} onClick={() => setCategory(c)}>{c}</button>
    )}</div>
    <div className="an-directory">{filtered.map(s => {
      const available = servers.some(server => server.id === s.id);
      return <article className="an-card" key={s.id}>
        <header><RoomMark motif="callsign" roomId={s.callsign}/><div><small>{s.category}</small><h2>{s.name}</h2></div></header>
        <p>{s.tags.map(t => "#" + t).join("　")}</p>
        <details><summary>Предпросмотр <ChevronDown size={14}/></summary>
          <p>Онлайн в примере: {s.online.toLocaleString("ru-RU")}. {s.id === "mid" && "В каталоге отмечено как проверенное. "}{available ? "Есть в вашем списке серверов." : "Доступна карточка сообщества."}</p></details>
        {available && <button className="an-text-action" type="button" aria-label={"Открыть сервер " + s.name} onClick={() => onOpenServer(s.id)}>Открыть <ArrowRight size={15}/></button>}
      </article>;
    })}</div>
    {!filtered.length && <p role="status">Ничего не найдено. Попробуйте другую категорию или запрос.</p>}
  </section>;
}

type DiscoverProps={onMedia?:(tab:MediaTab)=>void;hub:Communities;demo:{id:string}[];onOpenServer:(id:string)=>void;openProfile:()=>void};
export default function ExploreDiscover({hub,demo,onMedia,onOpenServer,openProfile}:DiscoverProps){
  const [query,search]=useState(""),[category,choose]=useState(""),[mine,onlyMine]=useState(false);
  const [creating,create]=useState(false),[error,fail]=useState(false);
  const {owner,rows}=hub;
  const {state}=hub.channels;
  if(!owner)return <>
    <div className="an-explore cm-head"><Compass size={32}/><div><h1>Путешествия</h1>
      <p>Откройте профиль, чтобы найти сообщества проверенных контактов.</p></div>
      <button className="cm-btn cm-primary" onClick={openProfile}>Открыть профиль</button></div>
    <Examples servers={demo} onOpenServer={onOpenServer}/>
  </>;
  const filtered=rows.filter(row=>(!mine||row.joined)&&(!category||category===row.topic)&&matchesCommunity(row,query));
  return <section className="an-explore cm-page" aria-label="Каталог сообществ" data-communities={hub.profile}>
    <div className="cm-head">
      <div><h1>Путешествия</h1><p>Сообщества из подписанных карточек · {hub.profile==="fast"?"Быстрый":"Анонимный"} профиль</p></div>
      {owner.primary&&<button type="button" className="cm-btn cm-primary" data-community-create aria-expanded={creating} onClick={()=>create(!creating)}><Plus size={16}/>Создать сообщество</button>}
    </div>
    {onMedia&&<MediaDoors open={onMedia}/>}
    <JoinLink hub={hub} server key={hub.scope}/>
    {creating&&owner.primary&&<CommunityEditor key={owner.revision} owner={owner} profile={hub.profile}
      cancel={()=>create(false)} done={id=>{create(false);if(id)onOpenServer(id);}}/>}
    {hub.error&&<p role="alert">Список серверов недоступен. <button className="an-text-action" onClick={hub.retry}>Повторить</button></p>}
    <div className="cm-head cm-filter">
      <label className="an-explore-search"><Search size={18}/><input aria-label="Поиск сообществ" type="search" value={query} onChange={e=>search(e.target.value)} placeholder="Название, позывной или метка"/>
        {query&&<button type="button" aria-label="Очистить поиск" onClick={()=>search("")}><X size={15}/></button>}</label>
      <button type="button" className="cm-btn" aria-pressed={mine} onClick={()=>onlyMine(!mine)}>Мои серверы · {rows.filter(c=>c.joined).length}</button>
    </div>
    <div className="an-filters" role="group" aria-label="Категория">
      {Object.entries({"":"Все",...topics}).map(([code,label])=><button type="button" key={code} aria-pressed={code===category} onClick={()=>choose(code)}>{label}</button>)}
    </div>
    {filtered.length?<div className="an-directory cm-grid">
      {filtered.map(row=><CommunityCard key={row.id+":"+row.person.revision} row={row} invitation={receivedBoard(state,row)?.packet} open={onOpenServer} hub={hub}/>)}
    </div>:<div className="an-card cm-empty" role="status">
      <Compass size={26}/>
      {rows.length?<><h2>По этим условиям ничего нет</h2><button className="an-text-action" onClick={()=>{choose("");search("");onlyMine(false);}}>Сбросить фильтры</button></>:
        <><h2>Пока нет объявлений</h2><p>Когда проверенный контакт объявит сообщество, оно появится здесь с обновлением карточки.</p>
          <button className="an-text-action" onClick={openProfile}>Открыть профиль и контакты <ArrowRight size={15}/></button></>}
    </div>}
    {!!hub.missing.length&&<details className="cm-missing"><summary>Недоступные серверы · {hub.missing.length}</summary>
      <p>Карточка недоступна, объявление снято или стоит отметка «Избегать». Можно убрать запись с устройства.</p>
      {hub.missing.map(id=><button type="button" key={id} className="cm-btn" data-community-forget onClick={()=>void hub.change({id,join:false}).catch(()=>fail(true))}>Убрать · {id.slice(0,8)} · {id.slice(-6)}</button>)}
      {error&&<p role="alert">Не удалось обновить список.</p>}
    </details>}
  </section>;
}
