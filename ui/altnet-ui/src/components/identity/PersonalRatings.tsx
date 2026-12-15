import { useMemo, useState } from "react";
import { Bookmark, Check, ChevronDown, CircleAlert, FileText, Minus, Pencil, Search, Share2, Trash2, UserRound, X } from "lucide-react";
import type { ProfileView } from "../../core/identity/accountService";
import type { ReputationEntry, ReputationMark } from "../../core/identity/reputation";

import { marks } from "./reputationLabels";

const filters = [
  ["all","Все",Bookmark], ["trusted",marks.trusted,Check],
  ["caution",marks.caution,CircleAlert], ["blocked",marks.blocked,Minus],
] as const;
type Props = {
  entries: readonly ReputationEntry[];
  contacts: ProfileView["contacts"];
  busy: boolean;
  onEdit: (entry: ReputationEntry)=>void;
  onShare: (entry: ReputationEntry)=>void;
  onRemove: (entry: ReputationEntry)=>void;
};

export default function PersonalRatings({entries,contacts,busy,onEdit,onShare,onRemove}:Props) {
  const [filter,setFilter]=useState<ReputationMark|"all">("all");
  const [query,setQuery]=useState("");
  const [kind,setKind]=useState("all");
  const people=useMemo(()=>new Map(contacts.map(person=>[person.id,person])),[contacts]);
  const term=query.trim().toLowerCase();
  const matches=entries.filter(row=>{
    if(kind!=="all" && row.kind!==kind)return false;
    const person=row.kind==="person" && people.get(row.id);
    return !term || row.id.includes(term) || row.label.toLowerCase().includes(term) ||
      (person && (person.displayName+" "+person.callsign).toLowerCase().includes(term));
  });
  const result=matches.filter(row=>filter==="all" || row.mark===filter);
  return <section className="rep-list rep-personal" aria-labelledby="rep-saved">
    <h2 id="rep-saved" tabIndex={-1}>Мои отметки <small aria-live="polite">{result.length===entries.length?entries.length:result.length+" из "+entries.length}</small></h2>
    <div className="rep-filters">
      <label className="rep-search"><Search size={16}/>
        <input type="search" value={query} aria-label="Поиск по отметкам" placeholder="Имя, позывной или CID"
          onChange={e=>setQuery(e.target.value)} autoComplete="off" spellCheck={false}/>
        {query && <button type="button" aria-label="Очистить поиск" onClick={()=>setQuery("")}><X size={15}/></button>}
      </label>
      <select aria-label="Тип отметок" value={kind} onChange={e=>setKind(e.target.value)}>
        <option value="all">Все типы</option><option value="person">Люди</option><option value="content">Материалы</option>
      </select>
    </div>
    <div className="rep-scales" role="group" aria-label="Фильтр по отметке">
      {filters.map(([id,text,Icon])=>{
        const count=id==="all"?matches.length:matches.filter(row=>row.mark===id).length;
        return <button type="button" key={id} data-rep-filter={id} aria-pressed={filter===id}
          onClick={()=>setFilter(id)}><Icon size={15}/>{text}<b>{count}</b>
          <span className="rep-scale-line" aria-hidden="true"><i style={{width:100*count/Math.max(1,matches.length)+"%"}}/></span>
        </button>;
      })}
    </div>
    {!entries.length ? <div className="rep-empty"><Bookmark size={24}/>Отметьте контакт или материал. Здесь появится ваш личный список.</div> :
      !result.length ? <div className="rep-empty">Совпадений нет
        <button type="button" className="rep-close" onClick={()=>{setFilter("all");setQuery("");setKind("all");}}>Сбросить фильтры</button></div> :
      result.map(entry=>{
        const isPerson=entry.kind==="person";
        const person=isPerson?people.get(entry.id):undefined;
        const name=person?.displayName || entry.label || (isPerson?"Профиль":"Материал");
        const subject="отметку «"+(person?.displayName || entry.label || entry.id)+"»";
        return <article className="rep-item" data-tone={entry.mark} key={entry.kind+entry.id}>
          <span className="rep-subject-icon">{isPerson?<UserRound size={20}/>:<FileText size={20}/>}</span>
          <div className="rep-subject">
            <strong>{name}</strong>
            <details><summary>{person?.callsign || (isPerson?"Отпечаток":"CID")} · {entry.id.slice(0,8)}…{entry.id.slice(-5)} <ChevronDown size={12}/></summary>
              <small>{entry.id}</small></details>
          </div>
          <span className={"rep-mark rep-mark-"+entry.mark}>{marks[entry.mark]}</span>
          <span className="rep-tools">
            <button type="button" disabled={busy} onClick={()=>onEdit(entry)} aria-label={"Изменить "+subject} title="Изменить"><Pencil size={16}/></button>
            <button type="button" disabled={busy} onClick={()=>onShare(entry)} aria-label={"Поделиться отметкой «"+(person?.displayName || entry.label || entry.id)+"»"} title="Поделиться"><Share2 size={16}/></button>
            <button type="button" disabled={busy} onClick={()=>onRemove(entry)} aria-label={"Удалить "+subject} title="Удалить"><Trash2 size={16}/></button>
          </span>
        </article>;
      })}
  </section>;
}
