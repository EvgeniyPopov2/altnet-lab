// Внутренний идентификатор очищенного вложения. Формат совместим с архивом
// сообщений и не предназначен для адресации блоков IPFS.
import {requireCleanAttachment} from "../security/cdr";

export type CID = string;

function bufToHex(buf: ArrayBuffer): string {
  const bytes = new Uint8Array(buf);
  return Array.from(bytes)
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

export async function fileToCid(file: Blob): Promise<CID> {
  requireCleanAttachment(file);
  const c = globalThis.crypto;
  if (!c?.subtle) {
    // Без WebCrypto нельзя надёжно идентифицировать содержимое.
    throw new Error("Хеширование недоступно: файл не может быть добавлен.");
  }

  const ab = await file.arrayBuffer();
  const digest = await c.subtle.digest("SHA-256", ab);
  const hex = bufToHex(digest);

  return `cidv1-sha256-${hex}`;
}

export function shortCid(cid: CID): string {
  if (cid.length <= 22) return cid;
  return `${cid.slice(0, 14)}…${cid.slice(-6)}`;
}
