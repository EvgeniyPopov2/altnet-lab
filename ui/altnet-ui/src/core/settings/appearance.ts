import { useEffect, useLayoutEffect, useState } from "react";

export type Appearance = "pulse" | "folio";
export type Accent = "default" | "mint" | "violet" | "blue" | "amber";
const key = "altnet.appearance.v1";
const accentKey = "altnet.accent.v1";
const accents: Accent[] = ["default", "mint", "violet", "blue", "amber"];

function read(): Appearance {
  try { return localStorage.getItem(key) === "folio" ? "folio" : "pulse"; }
  catch { return "pulse"; }
}

function readAccent(): Accent {
  try {
    const saved = localStorage.getItem(accentKey);
    return accents.includes(saved as Accent) ? saved as Accent : "default";
  } catch { return "default"; }
}

export function useAppearance() {
  const [appearance, setAppearance] = useState(read);
  const [accent, setAccent] = useState(readAccent);
  useLayoutEffect(() => {
    document.documentElement.dataset.appearance = appearance;
    return () => { delete document.documentElement.dataset.appearance; };
  }, [appearance]);
  useLayoutEffect(() => {
    document.documentElement.dataset.accent = accent;
    return () => { delete document.documentElement.dataset.accent; };
  }, [accent]);
  useEffect(() => {
    const sync = (event: StorageEvent) => {
      if (event.key === key || event.key === null) setAppearance(read());
      if (event.key === accentKey || event.key === null) setAccent(readAccent());
    };
    const receive=(e:Event)=>{
      const v=(e as CustomEvent<{appearance:Appearance;accent:Accent}>).detail;
      setAppearance(v?.appearance??read());setAccent(v?.accent??readAccent());
    };
    window.addEventListener("altnet:look-received",receive);
    window.addEventListener("storage", sync);
    return () => {window.removeEventListener("storage", sync);window.removeEventListener("altnet:look-received",receive);};
  }, []);
  function select(value: Appearance) {
    setAppearance(value);
    window.dispatchEvent(new CustomEvent("altnet:look-edited",{detail:{appearance:value,accent}}));
    try { localStorage.setItem(key, value); } catch { /* Выбор доступен до закрытия окна. */ }
  }
  function selectAccent(value: Accent) {
    setAccent(value);
    window.dispatchEvent(new CustomEvent("altnet:look-edited",{detail:{appearance,accent:value}}));
    try { localStorage.setItem(accentKey, value); } catch { /* Выбор доступен до закрытия окна. */ }
  }
  return [appearance, select, accent, selectAccent] as const;
}
