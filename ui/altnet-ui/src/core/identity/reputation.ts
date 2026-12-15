import { CID } from "multiformats/cid";

export type ReputationKind = "person" | "content";
export type ReputationMark = "trusted" | "caution" | "blocked";
export type ReputationEntry = { kind: ReputationKind; id: string; mark: ReputationMark; label: string };
export type ReputationBook = { anon: ReputationEntry[]; fast: ReputationEntry[] };

export function reputationId(kind: ReputationKind, value: string): string {
  const id = value.trim();
  if (kind === "person") {
    if (!/^[a-f0-9]{64}$/.test(id)) throw new Error("Укажите полный отпечаток профиля.");
    return id;
  }
  if (kind !== "content" || id.length > 200) throw new Error("Укажите корректный CID содержимого.");
  try { return CID.parse(id).toV1().toString(); }
  catch { throw new Error("Укажите корректный CID содержимого."); }
}

export function validateReputation(value: unknown): ReputationBook {
  if (!value || typeof value !== "object" || Array.isArray(value) ||
      Object.keys(value).sort().join(",") !== "anon,fast") throw new Error("Повреждены личные отметки.");
  const source = value as Record<string, unknown>;
  const result = {} as ReputationBook;
  for (const profile of ["anon", "fast"] as const) {
    const list = source[profile];
    if (!Array.isArray(list) || list.length > 1000) throw new Error("Повреждены личные отметки.");
    const seen = new Set<string>();
    result[profile] = list.map((item: unknown) => {
      if (!item || typeof item !== "object" || Array.isArray(item)) throw new Error("Повреждена личная отметка.");
      const row = item as Record<string, unknown>;
      if (Object.keys(row).sort().join(",") !== "id,kind,label,mark" ||
          (row.kind !== "person" && row.kind !== "content") ||
          (row.mark !== "trusted" && row.mark !== "caution" && row.mark !== "blocked") ||
          typeof row.id !== "string" || typeof row.label !== "string" || row.label.length > 120 ||
          row.label.trim() !== row.label || /[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u.test(row.label))
        throw new Error("Повреждена личная отметка.");
      const id = reputationId(row.kind, row.id);
      if (id !== row.id || seen.has(row.kind + id)) throw new Error("Повреждена личная отметка.");
      seen.add(row.kind + id);
      return { kind: row.kind, id, mark: row.mark, label: row.label };
    });
  }
  return result;
}
