/** Доступен только установленному интерфейсу AltNet в его нативном окне. */
export type BridgeAction = "status"|"pause"|"resume"|"enable"|"disable"|"manual"|"refresh"|"switch"|"exchange"|"import";
type Change = {op:"registry"|"status";key:"anon"|"fast";value?:unknown} | { profile: "anon" | "fast"; cid: string; movieLink?: string; volume?: string; queueTicket?: number; offlineTicket?: number; proof?: ArrayBuffer; onion?: string; select?: "start" | string[] } | { op: BridgeAction | "external" | "attachment" | "sanitize-transfer" | "sanitize" | "contacts" | "configure" | "pin" | "unpin" | "pending" | "traffic" | "budget" | "schedule" | "enqueue" | "site-done" | "dequeue" | "control" | "queue" | "resume" | "forget" | "plan" | "store" | "cancel" | "read" | "add" | "put" | "delete" | "preview" | "sweep" | "metadata" | "start" | "stop" | "mesh-configured" | "route-status"; key: string; value?: unknown };
type Records = { globalNames?: boolean; linuxSites?: boolean; batch(database: string, changes: Change[]): Promise<unknown[]> };
declare global { interface Window { altNetRecords?: Records } }

export function workspaceRecords(): Records | undefined {
  if (typeof window === "undefined" || window.location.protocol !== "resource:" || window.location.hostname !== "altnet-workspace") return;
  if (!window.altNetRecords && document.querySelector('meta[name="altnet-native-storage"]')) throw new Error("Личное хранилище AltNet недоступно. Перезапустите рабочее окно.");
  return window.altNetRecords;
}
