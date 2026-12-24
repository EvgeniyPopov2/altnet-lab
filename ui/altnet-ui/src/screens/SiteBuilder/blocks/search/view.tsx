import { useState, type FormEvent } from "react";
import type { SearchBlock } from "../../types";

// The editing canvas must never submit a draft query to an author's action URL.
export default function SearchView({ block }: { block: SearchBlock }) {
  const [result, setResult] = useState<{ index: number; total: number }>();
  function find(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const query = form.querySelector("input")!.value.trim().toLocaleLowerCase();
    const sheet = form.closest(".studio-sheet");
    if (!query || !sheet) {
      setResult(undefined);
      return;
    }
    const matches = Array.from(sheet.querySelectorAll<HTMLElement>("[data-styled-block]")).filter(node =>
      !node.contains(form) && !node.querySelector("[data-styled-block]") && node.getClientRects().length &&
      node.innerText.toLocaleLowerCase().includes(query)
    );
    const total = matches.length;
    const index = total && result?.total === total ? (result.index + 1) % total : 0;
    setResult({ index, total });
    matches[index]?.scrollIntoView({ block: "nearest", behavior: "instant" });
  }
  return (
    <form role="search" className="flex flex-wrap gap-2" onSubmit={find}>
      <input
        type="search"
        className="min-w-0 flex-1 px-3 py-2 rounded-lg bg-[#0c0f1a] text-[#e6e9f4] border border-[#1f2751]"
        placeholder={block.placeholder || "Поиск…"}
        onChange={() => setResult(undefined)}
        aria-label="Поиск по холсту"
        autoComplete="off"
      />
      <button className="px-3 py-2 rounded-lg border border-[#1f2751] bg-[#101735] text-[#e6e9f4] hover:bg-[#121b3f]" type="submit">
        Искать
      </button>
      <output className="w-full text-xs text-slate-600">
        {!result ? "Поиск только по холсту редактора" : result.total
          ? `На холсте · блок ${result.index + 1} из ${result.total}` : "На холсте ничего не найдено"}
      </output>
    </form>
  );
}
