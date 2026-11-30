import { useEffect, useLayoutEffect, useState } from "react";

export type Appearance = "pulse" | "folio";
const key = "altnet.appearance.v1";

function read(): Appearance {
  try { return localStorage.getItem(key) === "folio" ? "folio" : "pulse"; }
  catch { return "pulse"; }
}

export function useAppearance() {
  const [appearance, setAppearance] = useState(read);
  useLayoutEffect(() => {
    document.documentElement.dataset.appearance = appearance;
    return () => { delete document.documentElement.dataset.appearance; };
  }, [appearance]);
  useEffect(() => {
    const sync = (event: StorageEvent) => { if (event.key === key || event.key === null) setAppearance(read()); };
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, []);
  function select(value: Appearance) {
    setAppearance(value);
    try { localStorage.setItem(key, value); } catch { /* Выбор доступен до закрытия окна. */ }
  }
  return [appearance, select] as const;
}
