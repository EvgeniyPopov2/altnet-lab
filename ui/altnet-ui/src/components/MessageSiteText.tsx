import {SiteLinkContext} from "./siteLinkContext";
import { useContext, memo, type ReactNode } from "react";
import { isJoinLink } from "./identity/contactAddress";
import { parseBrowserAddress } from "../core/sites/browserNavigation";

// Начало слова или типографская кавычка. Вложенный адрес внутри URL остаётся текстом.
const candidates = /(^|[\s(<[{"'`«„“‘])((?:alt:\/\/(?:site|join)\/|ip(?:fs|ld):\/\/)[^\s<>"«»“”„]+)/gu;
const trailingPunctuation = ".,;:!?…)]}’'`";

export default memo(function MessageSiteText({ text, onOpenSite:explicit }: {
  text: string;
  onOpenSite?: (address: string, trigger: HTMLButtonElement) => void;
}) {
  const shared=useContext(SiteLinkContext);
  const onOpenSite=explicit??shared;
  if (typeof text !== "string") return null;
  if (!onOpenSite) return text;

  const parts: ReactNode[] = [];
  let cursor = 0;
  for (const match of text.matchAll(candidates)) {
    const [, separator, token] = match;
    const start = match.index + separator.length;
    let end = token.length;
    while (end > 0 && trailingPunctuation.includes(token[end - 1])) end--;
    const label = token.slice(0, end);
    // Точки отдельного сегмента пути нельзя принять за точку в конце предложения.
    if (label.endsWith("/") && token[end] === ".") continue;
    try {
      if (explicit && isJoinLink(label)) {
        parts.push(text.slice(cursor,start), <button key={start} type="button" className="id-link"
          onClick={()=>window.dispatchEvent(new CustomEvent("altnet:contact-invite",{detail:{uri:label}}))}>
          Открыть приглашение в AltNet</button>);
        cursor=start+end;
        continue;
      }
      const address = parseBrowserAddress(label);
      if (address.kind !== "site" && address.kind !== "ipfs") continue;
      parts.push(text.slice(cursor, start));
      parts.push(
        <button key={start} type="button" title={`Открыть в браузере AltNet · ${address.url}`}
          onClick={event => onOpenSite(address.url, event.currentTarget)}
          className="max-w-full text-left align-baseline text-indigo-200 underline underline-offset-2 [overflow-wrap:anywhere] hover:text-white focus-visible:outline-2">
          {label}
        </button>
      );
      cursor = start + end;
    } catch { /* Неподдерживаемый адрес остаётся частью исходного сообщения. */ }
  }
  return parts.length ? <>{parts}{text.slice(cursor)}</> : text;
});
