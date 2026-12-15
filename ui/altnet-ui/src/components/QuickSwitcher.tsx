import { useLayoutEffect, useRef, useState } from "react";
import { ArrowRight, Layers3, MessageCircle, Search, X } from "lucide-react";

export type QSItem = {
  id: string;
  kind: "section" | "dm" | "server";
  label: string;
  hint?: string;
  action: () => void;
};

export default function QuickSwitcher({ open, onClose, items }: {
  open: boolean; onClose: () => void; items: QSItem[];
}) {
  return open ? <QuickDialog items={items} onClose={onClose}/> : null;
}

function QuickDialog({ items, onClose }: { items: QSItem[]; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  useLayoutEffect(() => {
    const el = dialog.current;
    if (el && !el.open) el.showModal();
  }, []);
  const term = query.trim().toLocaleLowerCase("ru");
  const filtered = items.filter(it => [it.label, it.hint ?? ""].some(value => value.toLocaleLowerCase("ru").includes(term)));
  const active = filtered[index];
  function choose(item: QSItem) {
    dialog.current?.close();
    item.action();
  }
  function move(next: number) {
    setIndex(next);
    document.getElementById("an-result-" + filtered[next].id)?.scrollIntoView({block:"nearest"});
  }
  return <dialog className="an-quick-sheet" aria-label="Быстрый переход" ref={dialog} onClose={onClose}>
    <header><Search size={18}/><input autoFocus role="combobox" aria-label="Поиск по разделам и беседам" aria-expanded="true" aria-autocomplete="list" aria-controls="an-quick-items"
      aria-activedescendant={active ? "an-result-" + active.id : undefined} value={query} placeholder="Раздел, беседа или сервер" onChange={e => { setQuery(e.target.value); setIndex(0); }}
      onKeyDown={e => {
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); dialog.current?.close(); return; }
        if (!filtered.length || e.nativeEvent.isComposing) return;
        if (e.key === "ArrowDown") { e.preventDefault(); move(Math.min(index + 1, filtered.length - 1)); }
        if (e.key === "ArrowUp") { e.preventDefault(); move(Math.max(index - 1, 0)); }
        if (e.key === "Enter" && active) { e.preventDefault(); choose(active); }
      }}/>
      <button type="button" aria-label="Закрыть поиск" onClick={() => dialog.current?.close()}><X size={18}/></button></header>
    <div role="listbox" aria-label="Результаты поиска" id="an-quick-items">{filtered.map((it, i) => {
      const Icon = it.kind === "section" ? ArrowRight : it.kind === "dm" ? MessageCircle : Layers3;
      return <button key={it.id} id={"an-result-" + it.id} type="button" role="option" aria-selected={index === i} tabIndex={-1} onMouseEnter={() => setIndex(i)} onClick={() => choose(it)}>
        <Icon size={17}/><span><b>{it.label}</b>{it.hint && <small>{it.hint}</small>}</span></button>;
    })}</div>
    {!filtered.length && <p role="status">Ничего не найдено</p>}
  </dialog>;
}
