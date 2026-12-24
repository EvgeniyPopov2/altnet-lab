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
  // The initiating tab receives the local event. Other tabs sharing this
  // installation receive a storage event instead. Native policy is separate.
  const stored = (event: StorageEvent) => {
    if (nativePanel() || event.key !== LS_KEY) return;
    try {
      if (event.storageArea && event.storageArea !== window.localStorage) return;
    } catch {
      cb(true);
      return;
    }
    // A rapid on/off must still invalidate the old account session. Never
    // release a newer panic on the strength of a delayed "off" notification.
    cb(event.newValue === "1" || getPanicMode());
  };
  window.addEventListener("altnet:panic", handler);
  window.addEventListener("storage", stored);
  return () => {
    window.removeEventListener("altnet:panic", handler);
    window.removeEventListener("storage", stored);
  };
}
