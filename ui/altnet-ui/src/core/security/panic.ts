import { changePolicy, nativePanel, panelSettings, policyStatus } from "./panelPolicy";

const LS_KEY = "altnet.panic.v1";

export function getPanicMode(): boolean {
  if (typeof window === "undefined") return false;
  if (nativePanel()) return policyStatus() !== "ready" || panelSettings().panic;
  try { return window.localStorage.getItem(LS_KEY) === "1"; }
  catch { return true; }
}

export async function setPanicMode(enabled: boolean): Promise<boolean> {
  if (typeof window === "undefined") return false;
  if (nativePanel()) return changePolicy({panic:enabled});
  try {
    window.localStorage.setItem(LS_KEY, enabled ? "1" : "0");
  } catch {
    return false;
  }
  window.dispatchEvent(
    new CustomEvent("altnet:panic", { detail: { enabled } })
  );
  return true;
}

export function onPanicModeChange(cb: (enabled: boolean) => void): () => void {
  const handler = (e: Event) => {
    const ce = e as CustomEvent<{ enabled: boolean }>;
    const enabled = Boolean(ce.detail?.enabled);
    if (!nativePanel() || getPanicMode() === enabled) cb(enabled);
  };
  window.addEventListener("altnet:panic", handler as EventListener);
  return () => window.removeEventListener("altnet:panic", handler as EventListener);
}
