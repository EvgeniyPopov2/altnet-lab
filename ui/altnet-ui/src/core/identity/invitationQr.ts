import { base64url } from "jose";

const chunkSize = 480;
const maxParts = 192;
const maximum = 256 * 1024;
const marker = "ALTNET-QR1:";

async function digest(bytes: Uint8Array<ArrayBuffer>) {
  return base64url.encode(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)));
}

export async function invitationParts(value: string): Promise<string[]> {
  const bytes = new TextEncoder().encode(value);
  if (!bytes.length || bytes.length > maximum) throw new Error("Для этого приглашения используйте файл.");
  if (bytes.length <= chunkSize || (bytes.length <= 1414 && /^alt:\/\/join\/v[23]\/[A-Za-z0-9_-]+$/.test(value))) return [value];
  const packed = new Uint8Array(await new Response(new Blob([bytes]).stream().pipeThrough(new CompressionStream("deflate"))).arrayBuffer());
  const data = base64url.encode(packed);
  const tag = await digest(packed);
  const total = Math.ceil(data.length / chunkSize);
  if (total > maxParts) throw new Error("Для этого приглашения используйте файл.");
  return Array.from({length:total}, (_, i) => [marker + tag, i+1, total, data.slice(i*chunkSize,(i+1)*chunkSize)].join(":"));
}

export type Scan = {tag:string; count:number; chunks: Map<number,string>};
export async function readInvitationPart(text:string, scan:Scan|null) {
  if (!text.startsWith(marker)) return {value:text,scan:null};
  const match = /^ALTNET-QR1:([\w-]{43}):([1-9]\d{0,2}):([1-9]\d{0,2}):([\w-]{1,480})$/.exec(text);
  if (!match) throw new Error("Повреждён QR-код.");
  const [,tag,part,length,chunk] = match, count=Number(length), index=Number(part);
  if (index>count || count>maxParts || (index<count && chunk.length!==chunkSize)) throw new Error("Неверный номер части.");
  if (scan && (scan.tag!==tag || scan.count!==count)) throw new Error("Это часть другого приглашения.");
  const state = scan ?? {tag,count,chunks:new Map<number,string>()};
  if (state.chunks.has(index) && state.chunks.get(index)!==chunk) throw new Error("Части не совпадают.");
  state.chunks.set(index,chunk);
  if (state.chunks.size !== count) return {value:null,scan:state};
  const packed = new Uint8Array(base64url.decode(Array.from({length:count},(_,i)=>state.chunks.get(i+1)).join("")));
  if (await digest(packed)!==tag) throw new Error("Повреждён набор QR-кодов.");
  const stream = new Blob([packed]).stream().pipeThrough(new DecompressionStream("deflate")).getReader();
  const result:Uint8Array<ArrayBuffer>[]=[];
  let size=0;
  try {
    for (;;) {
      const piece=await stream.read();
      if (piece.done) break;
      size+=piece.value.length;
      if (size>maximum) throw new Error("Слишком большое приглашение.");
      result.push(new Uint8Array(piece.value));
    }
  } finally { await stream.cancel(); }
  return {value:await new Blob(result).text(),scan:null};
}

