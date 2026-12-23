// ui/altnet-ui/src/core/mail/storage.ts
// Хранилище почты в localStorage (MVP).

import type { MailMessage, MailStoreV1 } from "./types";

function getLS(): Storage | null {
  try {
    return globalThis.localStorage ?? null;
  } catch {
    return null;
  }
}

const LS_KEY = "altnet.mail.store.v1";

function isStringArray(v: unknown): v is string[] {
  return Array.isArray(v) && v.every((x) => typeof x === "string");
}

function isMailMessage(v: unknown): v is MailMessage {
  if (!v || typeof v !== "object") return false;
  const o = v as Partial<MailMessage>;
  if (typeof o.id !== "string" || !o.id) return false;
  if (o.folder !== "inbox" && o.folder !== "sent" && o.folder !== "drafts") return false;
  if (typeof o.createdAt !== "number" || !Number.isFinite(o.createdAt)) return false;
  if (typeof o.updatedAt !== "number" || !Number.isFinite(o.updatedAt)) return false;
  if (typeof o.from !== "string") return false;
  if (!isStringArray(o.to)) return false;
  if (typeof o.subject !== "string") return false;
  if (typeof o.body !== "string") return false;
  if (typeof o.readAt !== "undefined" && (typeof o.readAt !== "number" || !Number.isFinite(o.readAt))) return false;
  if (typeof o.expiresAt !== "undefined" && (typeof o.expiresAt !== "number" || !Number.isFinite(o.expiresAt))) return false;

  return true;
}

function parseStore(raw: string): MailStoreV1 | null {
  try {
    const parsed = JSON.parse(raw) as Partial<MailStoreV1>;
    if (parsed.version !== 1) return null;
    if (!Array.isArray(parsed.messages)) return null;
    const messages = parsed.messages.filter(isMailMessage);
    return { version: 1, messages };
  } catch {
    return null;
  }
}

function isExpired(m: MailMessage, now: number): boolean {
  return typeof m.expiresAt === "number" && Number.isFinite(m.expiresAt) && m.expiresAt <= now;
}

/** Удаляет письма, у которых истёк expiresAt (TTL). */
export function gcMailStoreByTTL(store: MailStoreV1, now = Date.now()): MailStoreV1 {
  const before = store.messages.length;
  const messages = store.messages.filter((m) => !isExpired(m, now));
  if (messages.length === before) return store;
  return { ...store, messages };
}


export function seedMailStore(): MailStoreV1 {
  return {version:1,messages:[]};
}

export function loadMailStore(now = Date.now(), readOnly = false): MailStoreV1 | null {
  const ls = getLS();
  if (!ls) return null;
  const raw = ls.getItem(LS_KEY);
  if (!raw) return null;

  const parsed = parseStore(raw);
  if (!parsed) return null;

  const cleaned = gcMailStoreByTTL(parsed, now);
  if (!readOnly && cleaned !== parsed) {
    try {
      ls.setItem(LS_KEY, JSON.stringify(cleaned));
    } catch {
      // ignore
    }
  }

  return cleaned;
}


export function saveMailStore(store: MailStoreV1): void {
  const ls = getLS();
  if (!ls) return;
  ls.setItem(LS_KEY, JSON.stringify(store));
}

export function clearMailStore(): void {
  const ls = getLS();
  if (!ls) return;
  ls.removeItem(LS_KEY);
}
