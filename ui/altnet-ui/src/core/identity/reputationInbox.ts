import { digest } from "./accountCrypto";
import type { Profile } from "./accountRoster";

export type ReceivedReputation = { id: string; sender: string; token: string };
export type ReputationInbox = Record<Profile, ReceivedReputation[]>;
export type ReputationDelivery = ReceivedReputation & { device: string };

const pin = /^[a-f0-9]{64}$/;
const prefix = "alt://reputation/v1/";
const eventPrefix = "alt://reputation/v2/";
const graphPrefix = "alt://reputation-graph/v2/";
const MAX_TOKEN = 60000;
const MAX_TOTAL = 2 * 1024 * 1024;
const MAX_PER_SENDER = 256;

/** Validate the encrypted, local ledger without relying on network-supplied names. */
export async function validateReputationInbox(value: unknown): Promise<ReputationInbox> {
  if (!value || typeof value !== "object" || Array.isArray(value) ||
      Object.keys(value).sort().join(",") !== "anon,fast") throw Error("Повреждены полученные оценки.");
  const result = {} as ReputationInbox;
  for (const profile of ["anon", "fast"] as const) {
    const records = (value as Record<string, unknown>)[profile];
    if (!Array.isArray(records) || records.length > 512) throw Error("Превышено число полученных оценок.");
    const ids = new Set<string>(), senders = new Map<string, number>();
    let bytes = 0;
    result[profile] = [];
    for (const item of records) {
      if (!item || typeof item !== "object" || Array.isArray(item) ||
          Object.keys(item).sort().join(",") !== "id,sender,token") throw Error("Повреждена полученная оценка.");
      const { id, sender, token } = item as Record<string, unknown>;
      if (typeof id !== "string" || !pin.test(id) || typeof sender !== "string" || !pin.test(sender) ||
          typeof token !== "string" || !(token.startsWith(prefix) || token.startsWith(eventPrefix)) || token.length > MAX_TOKEN ||
          ids.has(id)) throw Error("Повреждена полученная оценка.");
      bytes += token.length;
      const senderSlot=sender+(token.startsWith(eventPrefix)?":v2":":v1");
      const count = (senders.get(senderSlot) ?? 0) + 1;
      if (bytes > MAX_TOTAL || count > (token.startsWith(eventPrefix)?MAX_PER_SENDER:32) || await digest(token) !== id) {
        throw Error("Повреждена полученная оценка или превышен лимит.");
      }
      ids.add(id);
      senders.set(senderSlot, count);
      result[profile].push({ id, sender, token });
    }
  }
  return result;
}

export function validReputationDelivery(value: unknown,allowCommunity=false): value is ReputationDelivery {
  if (!value || typeof value !== "object" || Array.isArray(value) ||
      Object.keys(value).sort().join(",") !== "device,id,sender,token") return false;
  const row = value as Record<string, unknown>;
  return typeof row.id === "string" && pin.test(row.id) &&
    typeof row.sender === "string" && pin.test(row.sender) &&
    typeof row.device === "string" && pin.test(row.device) &&
    typeof row.token === "string" && (row.token.startsWith(prefix) || row.token.startsWith(graphPrefix)||allowCommunity&&row.token.startsWith("alt://community/v1/")) && row.token.length <= MAX_TOKEN;
}
