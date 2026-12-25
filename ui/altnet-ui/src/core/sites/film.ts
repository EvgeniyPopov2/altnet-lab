import {musicRetries,waitForMusic} from "./musicRecovery";
import { CarBlockIterator, CarWriter } from "@ipld/car";
import * as cbor from "@ipld/dag-cbor";
import { CID } from "multiformats/cid";
import { sha256 } from "multiformats/hashes/sha2";
import { isRecord } from "../records";
import { parseSiteRoot } from "./siteCid";
import type { VideoFile } from "./ipfsSitePackage";

// Вспомогательный CAR не содержит исполняемую разметку и не является страницей.
export const BLOCK = 256 * 1024;
const COUNT = 32;
export const VOLUME = BLOCK * COUNT;
export const MAX_FILM = VOLUME * 128;
export type FilmTrack = {
  container: "webm" | "mp4"; size: number; height: number; duration: number;
  parts: CID[]; chunks: CID[];
};
export type PartRequest = { volume: string; proof: ArrayBuffer };
export type ReadVolume = (select: string[], request: PartRequest) => Promise<Uint8Array>;
type Raw = { cid: CID; bytes: Uint8Array };

function invalid(): never { throw new Error("Повреждено описание видео или его часть."); }
function isLink(x: unknown, code: number) {
  const c = CID.asCID(x);
  return !!c && c.version === 1 && c.code === code && c.multihash.code === sha256.code && c.multihash.size === 32;
}
export function checkTracks(rows: unknown): asserts rows is FilmTrack[] {
  if (!Array.isArray(rows) || !rows.length || rows.length > 3) invalid();
  let total = 0;
  for (const [i,r] of rows.entries()) {
    if (!isRecord(r) || Object.keys(r).sort().join() !== "chunks,container,duration,height,parts,size" ||
        (r.container !== "webm" && r.container !== "mp4") ||
        typeof r.size !== "number" || !Number.isSafeInteger(r.size) || r.size < 1 || (total += r.size) > MAX_FILM ||
        typeof r.duration !== "number" || !Number.isFinite(r.duration) || r.duration < 2 || r.duration > 86400 ||
        typeof r.height !== "number" || !Number.isInteger(r.height) || r.height < 0 || r.height > 8640 || (r.height===0 && (rows.length!==1||r.container!=="webm")) ||
        !Array.isArray(r.parts) || r.parts.length !== Math.ceil(r.size / VOLUME) || !r.parts.every(c => isLink(c, cbor.code)) ||
        !Array.isArray(r.chunks) || r.chunks.length !== Math.ceil(r.size / BLOCK) || !r.chunks.every(c => isLink(c, 0x55)) ||
        (i && (r.container !== rows[0].container || Math.abs(r.duration-rows[0].duration) > 0.25 ||
          r.height <= rows[i-1].height || r.size <= rows[i-1].size))) invalid();
  }
}

async function volumeHeader(size: number, chunks: CID[]): Promise<Raw> {
  const bytes = cbor.encode({ format:"altnet-media", version:2, size, chunks });
  return { bytes, cid:CID.createV1(cbor.code, await sha256.digest(bytes)) };
}

async function archive(header: Raw, blocks: Raw[]) {
  const {writer,out} = CarWriter.create([header.cid]);
  const receive = (async () => {
    const pieces: Uint8Array[] = [];
    let size = 0;
    for await (const p of out) { pieces.push(p); size += p.length; }
    const result = new Uint8Array(size);
    let offset = 0;
    for (const p of pieces) { result.set(p,offset); offset += p.length; }
    return result;
  })();
  await writer.put(header);
  for (const item of blocks) await writer.put(item);
  await writer.close();
  return receive;
}

export async function filmVolume(file: Blob, n: number) {
  if (!Number.isInteger(n) || n < 0 || n * VOLUME >= file.size || file.size > MAX_FILM) invalid();
  const data = new Uint8Array(await file.slice(n*VOLUME,(n+1)*VOLUME).arrayBuffer());
  const chunks: CID[] = [];
  const unique = new Map<string,Raw>();
  for (let i=0; i<data.length; i+=BLOCK) {
    const bytes = data.subarray(i,i+BLOCK);
    const cid = CID.createV1(0x55, await sha256.digest(bytes));
    chunks.push(cid);
    unique.set(cid.toString(), {cid,bytes});
  }
  const header = await volumeHeader(data.length,chunks);
  return {chunks, cid:header.cid, car:()=>archive(header,[...unique.values()])};
}

export async function verifyTrackVolumes(tracks: FilmTrack[]) {
  for (const t of tracks) {
    for (const [n,part] of t.parts.entries()) {
      const expected=await volumeHeader(Math.min(VOLUME,t.size-n*VOLUME), t.chunks.slice(n*COUNT,(n+1)*COUNT));
      if (!part.equals(expected.cid)) invalid();
    }
  }
}

export async function verifyFilmLink(proof: Uint8Array, root: string, volume: string, requested?: readonly string[]) {
  if (!proof.length || proof.length > 512*1024 || !parseSiteRoot(root).equals(CID.createV1(cbor.code,await sha256.digest(proof)))) invalid();
  const m = cbor.decode(proof);
  if (!isRecord(m) || m.format !== "altnet-site" || m.version !== 2 || !Array.isArray(m.pages) || m.pages.length > 500) invalid();
  const key = parseSiteRoot(volume);
  for (const page of m.pages) {
    if (!isRecord(page) || !page.film) continue;
    checkTracks(page.film);
    for (const t of page.film) {
      const n = t.parts.findIndex(link=>link.equals(key));
      if (n < 0) continue;
      const chunks=t.chunks.slice(n*COUNT,(n+1)*COUNT);
      const h = await volumeHeader(Math.min(VOLUME,t.size-n*VOLUME),chunks);
      if (!key.equals(h.cid)) invalid();
      const ids=new Set(chunks.map(c=>c.toString()));
      if(requested?.some(id=>!ids.has(id)))invalid();
      return [...ids];
    }
  }
  invalid();
}

// Проверяем корень тома, состав, длину и CID до попадания байтов в плеер.
export async function volumeBlocks(bytes: Uint8Array, root: string, wanted?: string[], exact=false) {
  if (bytes.length > VOLUME+8192 || !bytes.length) invalid();
  const cid = parseSiteRoot(root);
  const items = await CarBlockIterator.fromBytes(bytes,{maxAllowedHeaderSize:1024,maxAllowedSectionSize:BLOCK+64});
  const roots = await items.getRoots();
  if (roots.length !== 1 || !cid.equals(roots[0])) invalid();
  const blocks = new Map<string,Raw>();
  let header: Raw | undefined;
  for await (const b of items) {
    if (!b.bytes.length || b.bytes.length > BLOCK || !b.cid.equals(CID.createV1(b.cid.code,await sha256.digest(b.bytes)))) invalid();
    if (b.cid.equals(cid)) {
      if (header || b.bytes.length > 2048) invalid();
      header = b;
    } else {
      const k=b.cid.toString();
      if (b.cid.code !== 0x55 || blocks.size >= COUNT || blocks.has(k)) invalid();
      blocks.set(k,b);
    }
  }
  if (!header || !blocks.size) invalid();
  const v=cbor.decode(header.bytes);
  if (!isRecord(v) || v.format!=="altnet-media" || v.version!==2 || Object.keys(v).sort().join()!=="chunks,format,size,version" ||
      typeof v.size!=="number" || !Number.isSafeInteger(v.size) || v.size<1 || v.size>VOLUME ||
      !Array.isArray(v.chunks) || v.chunks.length!==Math.ceil(v.size/BLOCK)) invalid();
  const sizes=new Map<string,number>();
  for (const [i,c] of v.chunks.entries()) {
    if (!isLink(c,0x55)) invalid();
    const k=c.toString(), size=Math.min(BLOCK,v.size-i*BLOCK);
    if (sizes.has(k) && sizes.get(k)!==size) invalid();
    sizes.set(k,size);
  }
  for (const [k,b] of blocks) if (sizes.get(k)!==b.bytes.length) invalid();
  if (wanted ? !wanted.every(k=>blocks.has(k)) || (exact && blocks.size!==wanted.length) : blocks.size!==sizes.size) invalid();
  return {header,blocks};
}

export async function mergeVolumes(replies: ArrayBuffer[], cid: string, wanted: string[]) {
  const verified=await Promise.all(replies.map(r=>volumeBlocks(new Uint8Array(r),cid,[])));
  const blocks=new Map(verified.flatMap(v=>Array.from(v.blocks)));
  const merged=await archive(verified[0].header, wanted.map(k=>blocks.get(k)??invalid()));
  return merged.buffer;
}

export function filmFile(track: FilmTrack, proof: ArrayBuffer, fetch: ReadVolume, active: ()=>boolean, sample?:(bytes:number,seconds:number)=>void, startBlocks:0|1|2=0, musicSignal?:AbortSignal): VideoFile {
  const cache = new Map<string,Uint8Array>();
  const {container,size,chunks,parts}=track;
  const check=()=>{ if (!active()) throw new Error("Вкладка закрыта."); };
  let planned=2;
  return {container,size,
    planRead(bytes) {
      // Для последовательного HD-чтения собираем до 2 МиБ в границах одного
      // тома. Диспетчер транспорта распределяет разные CID по хранителям.
      planned=Number.isFinite(bytes)?Math.max(2,Math.min(8,Math.ceil(bytes/BLOCK))):2;
    },
    async read(a,b) {
    check();
    if (!Number.isSafeInteger(a) || !Number.isSafeInteger(b) || a<0 || b<=a || b>size || b-a>VOLUME) invalid();
    const result = new Uint8Array(b-a);
    let offset=0;
    for (let i=Math.floor(a/BLOCK); i<Math.ceil(b/BLOCK); i++) {
      const key=chunks[i].toString();
      const n=Math.floor(i/COUNT);
      if (!cache.has(key)) {
        // Подсказка меняет только опережение. Произвольный адрес или номер блока
        // из разметки сюда не попадает. Старые WebM могут хранить индекс в конце.
        const first=container==="webm" && i===0 && !cache.size;
        const tail=first && !startBlocks && parts.length===1 && chunks.length>2;
        const count=first && startBlocks ? startBlocks : planned;
        const batch=tail?[chunks[0],chunks.at(-1)!]:chunks.slice(i,Math.min((n+1)*COUNT,i+count));
        const plannedIds=[...new Set(batch.map(c=>c.toString()).filter(k=>!cache.has(k)))];
        const volume=parts[n].toString();
        // Нативный клиент проверяет доказательство и разрешает не более двух
        // CID за запрос. Каждая пара имеет собственные повторы и проверку.
        for(let pos=0;pos<plannedIds.length;pos+=2) {
          const ids=plannedIds.slice(pos,pos+2);
          check();
          const start=performance.now();
          // При кратком обрыве повторяем запрос только текущего диапазона.
          // Остаток трафика проверяет транспорт перед каждым сетевым чтением.
          // Не повторяем получение при ошибке проверки содержимого.
          let car:Uint8Array;
          for(let attempt=0;;attempt++){
            check();
            try{car=await fetch(ids,{volume,proof});break;}
            catch(error){
              const resume=track.height===0?musicSignal:undefined;
              if(attempt>=(resume?musicRetries:2))throw error;
              check();
              if(resume)await waitForMusic(attempt,resume);
              else await new Promise(resolve=>setTimeout(resolve,300*2**attempt));
            }
          }
          check();
          const {blocks}=await volumeBlocks(car,volume,ids);
          check();
          const useful=ids.reduce((sum,k)=>sum+blocks.get(k)!.bytes.length,0);
          sample?.(useful,Math.max(0.001,(performance.now()-start)/1000));
          for (const id of ids) {
            if (cache.size>=24) cache.delete(cache.keys().next().value!);
            cache.set(id,blocks.get(id)!.bytes.slice());
          }
        }
      }
      const bytes=cache.get(key)!;
      if (bytes.length!==Math.min(BLOCK,size-i*BLOCK)) invalid();
      const sub=bytes.subarray(Math.max(0,a-i*BLOCK),b-i*BLOCK);
      result.set(sub,offset);
      offset+=sub.length;
    }
    if (offset!==result.length) invalid();
    return result;
  }};
}
