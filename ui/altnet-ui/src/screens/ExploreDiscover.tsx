import { useState } from "react";
import { ArrowRight, ChevronDown, Search, X } from "lucide-react";
import { RoomMark } from "../design/MotifArt";

const catalogue = [
  { id: "wt", name: "War Thunder", category: "Игры", online: 1240, tags: ["тактика", "сквад"], callsign: "studio-main" },
  { id: "mid", name: "Midjourney", category: "Искусство", online: 12000, tags: ["image-gen", "ai"], callsign: "me" },
  { id: "altdev", name: "AltNet Dev", category: "Технологии", online: 53, tags: ["p2p", "ipfs"], callsign: "studio-notes" },
  { id: "cheb", name: "Cheburashka Lab", category: "Образование", online: 302, tags: ["вики", "файлы"], callsign: "studio-library" },
  { id: "synth", name: "Synthwave Radio", category: "Музыка", online: 860, tags: ["lofi", "24/7"], callsign: "leo" },
];
const categories = ["Все", "Игры", "Музыка", "Развлечения", "Технологии", "Образование", "Искусство"];

export default function ExploreDiscover({ servers, onOpenServer }: { servers: { id: string }[]; onOpenServer: (id: string) => void }) {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("Все");
  const term = query.trim().toLocaleLowerCase("ru");
  const filtered = catalogue.filter(s => (category === "Все" || s.category === category)
    && [s.name, ...s.tags].some(word => word.toLocaleLowerCase("ru").includes(term)));
  return <section className="an-explore" aria-label="Каталог сообществ">
    <header><h1>Сообщества</h1><small>Демонстрационный каталог</small></header>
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
