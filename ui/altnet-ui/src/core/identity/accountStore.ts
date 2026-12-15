import { workspaceRecords } from "../nativeWorkspaceRecords";

export const ACCOUNT_DATABASE = "altnet-account-v1";
const STORE = "vault";
const KEY = "current";
export type StoredAccount = {revision: number; vault: string; book: string; reputation?: string};
export type AccountStore = {
  read(): Promise<StoredAccount | null>;
  write(expected: number, next: StoredAccount, signal?: AbortSignal): Promise<void>;
};
declare global {
  interface Window { altNetAccount?: {read():Promise<unknown>;write(expected:number,next:StoredAccount):Promise<boolean>}; }
}
function windowsPanel() {
  return typeof window !== "undefined" && window.location.protocol === "resource:" &&
    window.location.hostname === "altnet-workspace" ? window.altNetAccount : undefined;
}
const closed = "Личное хранилище недоступно.";
const changed = "Учётная запись изменилась в другом окне. Откройте её заново.";
function compact(value: unknown) {
  return typeof value === "string" && value.length <= 8 * 1024 * 1024 && /^[\w-]+\.[\w-]*\.[\w-]+\.[\w-]+\.[\w-]+$/.test(value);
}
export function validateStored(value: unknown): StoredAccount | null {
  if (value === undefined || value === null) return null;
  const data = value as Partial<StoredAccount>;
  if (typeof value !== "object" || !["book,revision,vault","book,reputation,revision,vault"].includes(Object.keys(data).sort().join(",")) || !Number.isSafeInteger(data.revision) ||
      data.revision! < 1 || !compact(data.vault) || !compact(data.book) || (data.reputation!==undefined && !compact(data.reputation))) {
    throw new Error("Формат учётной записи не поддерживается. Исходные данные сохранены.");
  }
  return {revision: data.revision!, vault: data.vault!, book: data.book!, ...(data.reputation===undefined?{}:{reputation:data.reputation})};
}

export function accountStore(): AccountStore {
  function native() {
    if (typeof window !== "undefined" && window.location.protocol === "resource:") {
      const records = workspaceRecords();
      if (!records) throw new Error(closed);
      return records;
    }
  }
  async function open() {
    return new Promise<IDBDatabase>((resolve, reject) => {
      const req = indexedDB.open(ACCOUNT_DATABASE, 1);
      let blocked = false;
      req.onupgradeneeded = event => {
        if (!blocked && event.oldVersion === 0) req.result.createObjectStore(STORE);
        else req.transaction?.abort();
      };
      req.onblocked = () => {blocked = true; reject(new Error(closed));};
      req.onerror = () => reject(new Error(closed));
      req.onsuccess = () => {
        const db = req.result;
        if (blocked || db.objectStoreNames.length !== 1 || !db.objectStoreNames.contains(STORE)) {
          db.close(); reject(new Error(closed));
        } else { db.onversionchange = () => db.close(); resolve(db); }
      };
    });
  }
  async function transact(next?: StoredAccount, expected?: number, signal?: AbortSignal) {
    const db = await open();
    try {
      return await new Promise<StoredAccount | null>((resolve, reject) => {
        signal?.throwIfAborted();
        const tx = db.transaction(STORE, next ? "readwrite" : "readonly", {durability: "strict"});
        const store = tx.objectStore(STORE);
        let row: StoredAccount | null = null, failure: unknown;
        const abort = () => { try { tx.abort(); } catch { /* already committed */ } };
        signal?.addEventListener("abort", abort, {once:true});
        tx.onabort = () => {signal?.removeEventListener("abort", abort); reject(failure ?? new Error(closed));};
        tx.oncomplete = () => {signal?.removeEventListener("abort", abort); resolve(row);};
        const req = store.openCursor(KEY);
        req.onsuccess = () => {
          try {
            if (store.keyPath !== null || store.autoIncrement || store.indexNames.length) throw new Error(closed);
            row = req.result ? validateStored(req.result.value) : null;
            if (req.result && !row) throw new Error("Неполная запись в хранилище. Исходные данные сохранены.");
            if (next) {
              if ((row?.revision ?? 0) !== expected) throw new Error(changed);
              store.put(next, KEY);
            }
          } catch (e) { failure = e; tx.abort(); }
        };
      });
    } finally { db.close(); }
  }
  return {
    async read() {
      const panel = windowsPanel();
      if (panel) {
        const value = await panel.read();
        if (value === undefined) throw new Error(closed);
        return validateStored(value);
      }
      const records = native();
      if (!records) return transact();
      const reply = await records.batch(ACCOUNT_DATABASE, [{op:"read", key:KEY}]);
      if (reply.length !== 1 || reply[0] === undefined) throw new Error(closed);
      return validateStored(reply[0]);
    },
    async write(expected, next, signal) {
      validateStored(next);
      if (!Number.isSafeInteger(expected) || expected < 0 || next.revision !== expected + 1) throw new Error(changed);
      signal?.throwIfAborted();
      const panel = windowsPanel();
      if (panel) {
        if (await panel.write(expected,next) !== true) throw new Error(changed);
        return;
      }
      const records = native();
      if (!records) { await transact(next, expected, signal); return; }
      const [ok] = await records.batch(ACCOUNT_DATABASE, [{op:"put",key:KEY,value:{expected, next}}]);
      if (ok !== true) throw new Error(changed);
    },
  };
}
