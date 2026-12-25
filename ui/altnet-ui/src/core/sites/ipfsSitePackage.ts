import { CarBlockIterator, CarWriter } from "@ipld/car";
import * as cbor from "@ipld/dag-cbor";
import { CID } from "multiformats/cid";
import * as raw from "multiformats/codecs/raw";
import { sha256 } from "multiformats/hashes/sha2";
import { equals as digestEquals } from "multiformats/hashes/digest";
import { checkTracks, verifyTrackVolumes, filmFile, type FilmTrack, type PartRequest } from "./film";
import { isRecord } from "../records";
import type { PublishedPage } from "./publishedDb";
import { cleanPublicationMarkup } from "../security/publication";
import { parseSiteRoot } from "./siteCid";
export type { PartRequest } from "./film";
export { parseSiteRoot } from "./siteCid";

// Ограничения применяются до разбора и до выделения памяти под страницы.
export const SITE_CHUNK_BYTES = 256 * 1024;
export const SITE_MAX_PAGE_BYTES = 16 * 1024 * 1024;
export const SITE_MAX_TOTAL_BYTES = 64 * 1024 * 1024;
export const SITE_MAX_CAR_BYTES = 72 * 1024 * 1024;
const MAX_PAGES = 500;
const MAX_BLOCKS = 1024;
const MAX_MANIFEST_BYTES = 512 * 1024;
const encoder = new TextEncoder();
const decoder = new TextDecoder("utf-8", { fatal: true });
const validPath = (path: string) => /^[a-z0-9][a-z0-9-]{0,63}\.html$/.test(path);
const validTitle = (value: unknown): value is string => typeof value === "string" && value.length <= 300;

type FileRef = { size: number; chunks: CID[] };
type SitePage = FileRef & { path: string; title: string; assets?: FileRef[]; film?: FilmTrack[] };
type SiteManifest = {
  format: "altnet-site";
  version: 1 | 2;
  title: string;
  pages: SitePage[];
};
export type VideoFile = {
  container: "webm" | "mp4";
  size: number;
  read: (start: number, end: number) => Promise<Uint8Array>;
  planRead?: (lookaheadBytes: number) => void;
};
export type MediaLoader = {
  (ids: number[], active: () => boolean): Promise<string[]>;
  film?: {id:number; tracks:FilmTrack[]; file:(i:number, active:()=>boolean, sample?:(bytes:number,seconds:number)=>void)=>VideoFile};
  privateVideo?: () => Promise<Pick<import("./videoReader").VideoReader,"part"|"dispose">&{suspend?:()=>void}>;
  video?: (id: number, active: () => boolean) => Promise<VideoFile | null>;
};
export type SiteSlice = "start" | string[];
const inline = /(\s(?:src|poster)\s*=\s*["'])(data:(?:image\/(?:png|jpeg|webp|gif)|video\/(?:mp4|webm)|audio\/(?:mpeg|ogg|wav));base64,[a-z0-9+/]+={0,2})(?=["'])/gi;
const validMedia = /^data:(?:image\/(?:png|jpeg|webp|gif)|video\/(?:mp4|webm)|audio\/(?:mpeg|ogg|wav));base64,[a-z0-9+/]+={0,2}$/i;
const token = /alt-media:(\d+):/g;
type Block = { cid: CID; bytes: Uint8Array };
export type SitePackage = { root: string; car: Uint8Array };
export type VerifiedSite = { film?:boolean; loadMedia?: MediaLoader; assetCount?: number; root: string; title: string; pages: PublishedPage[]; resources?: { path: string; mime: string; data: string }[] };

function assertCid(cid: CID, codec: number) {
  if (cid.version !== 1 || cid.code !== codec || cid.multihash.code !== sha256.code || cid.multihash.size !== 32) {
    throw new Error("Неподдерживаемый формат CID сайта.");
  }
}

async function makeBlock(codec: number, bytes: Uint8Array): Promise<Block> {
  return { cid: CID.createV1(codec, await sha256.digest(bytes)), bytes };
}

function join(parts: Uint8Array[], length: number): Uint8Array {
  const result = new Uint8Array(length);
  let offset = 0;
  for (const part of parts) { result.set(part, offset); offset += part.length; }
  if (offset !== length) throw new Error("Размер данных сайта не совпадает.");
  return result;
}

// Допуск на отправку действует только для байтов, полученных после очистки.
const prepared=new WeakMap<Uint8Array,{root:string;hash:Uint8Array}>();
export async function publicationBytes(cid:string,car:Uint8Array){
  const entry=prepared.get(car);
  if(!entry||entry.root!==cid)throw Error("Соберите сайт заново перед публикацией.");
  const snapshot=new Uint8Array(car);
  const digest=await sha256.digest(snapshot);
  if(!entry.hash.every((b,i)=>b===digest.digest[i]))throw Error("Архив изменился после очистки.");
  return snapshot.buffer;
}

/** Создаёт настоящий CAR с IPLD-ссылками, но не устанавливает сетевое соединение. */
export async function createSitePackage(title: string, pages: PublishedPage[], films?: Map<string,FilmTrack[]>): Promise<SitePackage> {
  if (!validTitle(title) || !Array.isArray(pages) || pages.length < 1 || pages.length > MAX_PAGES) throw new Error("Некорректный состав сайта.");
  if (pages.some(page => !page || typeof page.path !== "string")) throw new Error("Некорректная страница сайта.");
  const ordered = pages.map(({title,path,html})=>({title,path,html})).sort((a, b) => a.path < b.path ? -1 : a.path > b.path ? 1 : 0);
  const seen = new Set<string>();
  const chunks = new Map<string, Block>();
  const records: SiteManifest["pages"] = [];
  let total = 0;
  for (const page of ordered) {
    if (!page || typeof page.path !== "string" || !validPath(page.path) || seen.has(page.path) || !validTitle(page.title) || typeof page.html !== "string" || !page.html) throw new Error("Некорректная страница сайта.");
    seen.add(page.path);
    if (page.html.length > SITE_MAX_PAGE_BYTES) throw new Error("Сайт превышает допустимый размер.");
    page.html=await cleanPublicationMarkup(page.html);
    const bytes = encoder.encode(page.html);
    total += bytes.length;
    if (bytes.length > SITE_MAX_PAGE_BYTES || total > SITE_MAX_TOTAL_BYTES) throw new Error("Сайт превышает допустимый размер.");
  }
  for(const page of ordered){
    const bytes=encoder.encode(page.html);
    const assets: FileRef[] = [];
    const urls: string[] = [];
    // Только адреса встроенных файлов. Зарезервированная строка в тексте
    // пользователя остаётся обычным текстом без подстановок.
    const html = page.html.includes("alt-media:") ? page.html :
      page.html.replace(inline, (_, prefix: string, url: string) => {
        if (url.length < 128 || urls.length >= MAX_BLOCKS) return prefix + url;
        return prefix + "alt-media:" + (urls.push(url) - 1) + ":";
      });
    const file = async (data: Uint8Array): Promise<FileRef> => {
      const links: CID[] = [];
      for (let i = 0; i < data.length; i += SITE_CHUNK_BYTES) {
        const block = await makeBlock(raw.code, data.slice(i, i + SITE_CHUNK_BYTES));
        links.push(block.cid);
        chunks.set(block.cid.toString(), block);
        if (chunks.size > MAX_BLOCKS) throw new Error("Слишком много блоков сайта.");
      }
      return { size: data.length, chunks: links };
    };
    const body = await file(urls.length ? encoder.encode(html) : bytes);
    for (const url of urls) assets.push(await file(encoder.encode(url)));
    const film=films?.get(page.path);
    if (film) {
      checkTracks(film);
      if (html.split("alt-film:0:").length !== 2) throw new Error("На странице нужен один видеоплеер.");
    }
    records.push({ path: page.path, title: page.title, ...body, ...(film ? {film} : {}), ...(assets.length ? { assets } : {}) });
  }
  if (!seen.has("index.html")) throw new Error("В сайте отсутствует главная страница.");
  const manifest: SiteManifest = { format: "altnet-site", version: records.some(page => page.assets || page.film) ? 2 : 1, title, pages: records };
  const manifestBytes = cbor.encode(manifest);
  if (manifestBytes.length > MAX_MANIFEST_BYTES) throw new Error("Описание сайта слишком большое.");
  const root = await makeBlock(cbor.code, manifestBytes);
  const { writer, out } = CarWriter.create([root.cid]);
  const reading = (async () => {
    const parts: Uint8Array[] = [];
    let size = 0;
    for await (const part of out) {
      size += part.length;
      if (size > SITE_MAX_CAR_BYTES) throw new Error("Архив сайта слишком большой.");
      parts.push(part);
    }
    return join(parts, size);
  })();
  await writer.put(root);
  // В версии 2 начальный ответ состоит из манифеста и первого блока главной.
  const first = manifest.version === 2 ? records.find(page => page.path === "index.html")!.chunks[0].toString() : "";
  if (first) await writer.put(chunks.get(first)!);
  for (const [key, block] of chunks) if (key !== first) await writer.put(block);
  await writer.close();
  const result={root:root.cid.toString(),car:await reading};
  prepared.set(result.car,{root:result.root,hash:(await sha256.digest(result.car)).digest});
  return result;
}

/** Проверяет CAR, корневой CID и каждый блок до передачи HTML в песочницу. */
export async function checkedBlocks(car: Uint8Array, expectedRoot: string) {
  const root = parseSiteRoot(expectedRoot);
  if (!(car instanceof Uint8Array) || !car.length || car.length > SITE_MAX_CAR_BYTES) throw new Error("Некорректный размер архива сайта.");
  let reader: CarBlockIterator;
  try { reader = await CarBlockIterator.fromBytes(car.slice(), {maxAllowedHeaderSize:1024,maxAllowedSectionSize:MAX_MANIFEST_BYTES + 128}); }
  catch { throw new Error("Архив сайта повреждён."); }
  const roots = await reader.getRoots();
  if (roots.length !== 1 || !roots[0].equals(root)) throw new Error("Корень архива не совпадает с адресом сайта.");
  const blocks = new Map<string, Uint8Array>();
  for await (const block of reader) {
    if (blocks.size >= MAX_BLOCKS + 1 || blocks.has(block.cid.toString())) throw new Error("Некорректный набор блоков сайта.");
    if (block.cid.equals(root)) {
      assertCid(block.cid, cbor.code);
      if (block.bytes.length > MAX_MANIFEST_BYTES) throw new Error("Описание сайта слишком большое.");
    } else {
      assertCid(block.cid, raw.code);
      if (!block.bytes.length || block.bytes.length > SITE_CHUNK_BYTES) throw new Error("Некорректный размер блока сайта.");
    }
    if (!digestEquals(await sha256.digest(block.bytes), block.cid.multihash)) throw new Error("Проверка целостности блока сайта не прошла.");
    blocks.set(block.cid.toString(), block.bytes);
  }
  const rootBytes = blocks.get(root.toString());
  if (!rootBytes) throw new Error("Отсутствует описание сайта.");
  let manifest: unknown;
  try { manifest = cbor.decode(rootBytes); } catch { throw new Error("Описание сайта повреждено."); }
  if (!isRecord(manifest) || Object.keys(manifest).sort().join(",") !== "format,pages,title,version" || manifest.format !== "altnet-site" || (manifest.version !== 1 && manifest.version !== 2) || !validTitle(manifest.title) || !Array.isArray(manifest.pages) || !manifest.pages.length || manifest.pages.length > MAX_PAGES) throw new Error("Некорректное описание сайта.");
  const sizes = new Map<string, number>(), paths = new Set<string>();
  const checkFile = (file: unknown, keys: string): number => {
    if (!isRecord(file) || Object.keys(file).sort().join(",") !== keys ||
        typeof file.size !== "number" || !Number.isInteger(file.size) || file.size < 1 || file.size > SITE_MAX_PAGE_BYTES ||
        !Array.isArray(file.chunks) || file.chunks.length !== Math.ceil(file.size / SITE_CHUNK_BYTES)) throw new Error("Некорректное описание страницы.");
    for (const [i, value] of file.chunks.entries()) {
      const cid = CID.asCID(value);
      if (!cid) throw new Error("Некорректная ссылка на блок.");
      assertCid(cid, raw.code);
      const key = cid.toString(), size = Math.min(file.size - i * SITE_CHUNK_BYTES, SITE_CHUNK_BYTES);
      if (sizes.has(key) && sizes.get(key) !== size) throw new Error("Противоречивый размер блока.");
      sizes.set(key, size);
      if (sizes.size > MAX_BLOCKS) throw new Error("Слишком много блоков сайта.");
    }
    return file.size;
  };
  let total = 0;
  for (const page of manifest.pages) {
    if (!isRecord(page) || typeof page.path !== "string" || !validPath(page.path) || paths.has(page.path) || !validTitle(page.title)) throw new Error("Некорректное описание страницы.");
    paths.add(page.path);
    const media = manifest.version === 2 && "assets" in page;
    const film = manifest.version === 2 && "film" in page;
    if (film) checkTracks(page.film);
    let size = checkFile(page, (media ? "assets," : "") + "chunks," + (film ? "film," : "") + "path,size,title");
    if (media) {
      if (!Array.isArray(page.assets) || !page.assets.length || page.assets.length > MAX_BLOCKS) throw new Error("Неверный список вложений.");
      for (const [i, asset] of page.assets.entries()) {
        const bytes = checkFile(asset, "chunks,size");
        if (bytes < 128) throw new Error("Неверная длина вложения.");
        size += bytes - ("alt-media:" + i + ":").length;
      }
    }
    total += size;
    if (size > SITE_MAX_PAGE_BYTES || total > SITE_MAX_TOTAL_BYTES) throw new Error("Сайт превышает допустимый размер.");
  }
  blocks.delete(root.toString());
  if (!paths.has("index.html")) throw new Error("Архив содержит лишние или отсутствующие данные.");
  for (const [key, data] of blocks) {
    if (!sizes.has(key)) throw new Error("Архив содержит лишние данные.");
    if (sizes.get(key) !== data.length) throw new Error("Блок страницы отсутствует или повреждён.");
  }
  return { manifest: manifest as SiteManifest, blocks, sizes, proof:rootBytes.slice().buffer };
}

type Blocks = Map<string, Uint8Array>;
function readFile(file: FileRef, blocks: Blocks) {
  const parts = file.chunks.map(cid => {
    const data = blocks.get(cid.toString());
    if (!data) throw new Error("Блок страницы отсутствует или повреждён.");
    return data;
  });
  return decoder.decode(join(parts, file.size));
}

function mediaUrl(file: FileRef, blocks: Blocks) {
  const url = readFile(file, blocks);
  if (!validMedia.test(url)) throw new Error("Недопустимый формат вложения.");
  return url;
}

function readPage(page: SitePage, blocks: Blocks, expand: boolean) {
  let html = readFile(page, blocks);
  if (page.assets) {
    let count = 0;
    const assets = page.assets;
    html = html.replace(token, (match, id: string) => {
      if (id !== String(count) || count >= assets.length) throw new Error("Неверный номер вложения.");
      const asset = assets[count++];
      return expand ? mediaUrl(asset, blocks) : match;
    });
    if (count !== assets.length) throw new Error("Отсутствует ссылка на вложение.");
  }
  if (page.film) {
    if (html.split("alt-film:0:").length!==2) throw new Error("Нет ссылки на видео.");
    html=html.replace("alt-film:0:", "alt-media:"+(page.assets?.length??0)+":");
  }
  return { path: page.path, title: page.title, html };
}

/** Предварительная проверка транспорта. Полноту запрошенного набора проверяет вкладка. */
export async function verifySiteSlice(car: Uint8Array, root: string, requested?: readonly string[], exact=false): Promise<void> {
  const { blocks } = await checkedBlocks(car, root);
  if (requested && (requested.some(id => !blocks.has(id)) || (exact && blocks.size!==requested.length)))
    throw new Error("Не получено вложение или набор блоков не совпал.");
}

/** Собирается только заказанный диапазон одного проверенного описания. */
export async function mergeSiteSlices(replies:ArrayBuffer[],root:string,ids:string[]){
  const wanted=new Set(ids);
  if(!ids.length || ids.length>64 || wanted.size!==ids.length || !replies.length || replies.length>ids.length)
    throw Error("Некорректный диапазон.");
  const parts=new Map<string,Uint8Array>();
  let header:Uint8Array|undefined;
  for(const reply of replies){
    const {blocks,proof}=await checkedBlocks(new Uint8Array(reply),root);
    header??=new Uint8Array(proof);
    for(const [id,bytes] of blocks){
      if(!wanted.delete(id))throw Error("Лишний или повторный блок.");
      parts.set(id,bytes);
    }
  }
  if(!header || wanted.size)throw Error("Неполный ответ хранителей.");
  const cid=parseSiteRoot(root);
  const {writer,out}=CarWriter.create([cid]);
  const reading=(async()=>{
    const items:Uint8Array[]=[];
    let size=0;
    for await(const piece of out){items.push(piece);size+=piece.length;}
    return join(items,size);
  })();
  await writer.put({cid,bytes:header});
  for(const id of ids)await writer.put({cid:CID.parse(id),bytes:parts.get(id)!});
  await writer.close();
  const data=await reading;
  await verifySiteSlice(data,root,ids,true);
  return data.buffer;
}

// Любое другое значение означает обычное чтение. Подсказка из проверенной
// страницы не меняет манифест, порядок CID или правила проверки томов.
function startBlocks(html:string):0|1|2 {
  const hint=/src="alt-media:\d+:" data-alt-head="([12])"/.exec(html)?.[1];
  return hint==="1" ? 1 : hint==="2" ? 2 : 0;
}

export async function filmIndex(car:Uint8Array, root:string) {
  if(car.length>1024*1024) throw Error("Слишком большой индекс.");
  const {manifest,proof,blocks,sizes}=await checkedBlocks(car,root);
  const page=manifest.pages[0];
  if(manifest.pages.length!==1 || !page.film || page.assets || blocks.size!==sizes.size) throw Error("Это не страница ролика.");
  const {html}=readPage(page,blocks,true);
  await verifyTrackVolumes(page.film);
  return {tracks:page.film,title:manifest.title,proof,startBlocks:startBlocks(html)};
}

/** Полный импорт и закрепление всегда требуют ВСЕ блоки. */
export async function verifySitePackage(car: Uint8Array, expectedRoot: string): Promise<VerifiedSite> {
  const { manifest, blocks, sizes } = await checkedBlocks(car, expectedRoot);
  if (blocks.size !== sizes.size) throw new Error("Блок страницы отсутствует или повреждён.");
  return { root: expectedRoot, title: manifest.title, ...(manifest.pages.some(p=>p.film)?{film:true}:{}), pages: manifest.pages.map(page => readPage(page, blocks, true)) };
}

/** Только чтение вкладкой. Частичный CAR не попадает в хранилище полных копий. */
export async function openSitePage(root: string, path: string, fetch: (slice: SiteSlice, media?:PartRequest) => Promise<Uint8Array>,playbackSignal?:AbortSignal) {
  const { manifest, blocks, sizes, proof } = await checkedBlocks(await fetch("start"), root);
  if (manifest.version === 1 && blocks.size !== sizes.size) throw new Error("Неполная копия сайта.");
  async function ensure(files: FileRef[], active: () => boolean) {
    const missing = new Map<string, CID>();
    for (const file of files) for (const cid of file.chunks) {
      if (!blocks.has(cid.toString())) missing.set(cid.toString(), cid);
    }
    const ids = [...missing.values()];
    for (let i = 0; i < ids.length; i += 64) {
      if (!active()) throw new Error("Вкладка закрыта.");
      const batch = ids.slice(i, i + 64);
      const { blocks: received } = await checkedBlocks(await fetch(batch.map(cid => cid.toString())), root);
      if (!active()) throw new Error("Вкладка закрыта.");
      if (received.size !== batch.length && received.size !== sizes.size) throw new Error("Лишние блоки в ответе.");
      for (const cid of batch) if (!received.has(cid.toString())) throw new Error("Не получено вложение.");
      for (const [key, data] of received) blocks.set(key, data);
      if (blocks.size === sizes.size) break;
    }
  }
  const complete = blocks.size === sizes.size;
  const selected = manifest.pages.find(page => page.path === path);
  if (selected) await ensure([selected], () => true);
  const pages = manifest.pages.map(page => page === selected ? readPage(page, blocks, false) : { path: page.path, title: page.title, html: "" });
  const tracks=selected?.film;
  const assets = selected?.assets ?? (tracks ? [] : undefined);
  const loadMedia: MediaLoader | undefined = assets && (async (ids, active) => {
    if (ids.length > 12 || !ids.every(id => Number.isInteger(id) && id >= 0 && id < assets.length)) throw new Error("Нет такого вложения.");
    const files = ids.map(id => assets[id]);
    await ensure(files, active);
    return files.map(file => mediaUrl(file, blocks));
  });
  // У v2 границы блоков проходят прямо через base64. Привязываем интервал
  // декодированных байтов к четвёркам base64 и только затем к CID.
  if (assets && loadMedia) loadMedia.video = async (id, active) => {
    if (!Number.isInteger(id) || id < 0 || id >= assets.length) throw new Error("Нет такого вложения.");
    const file = assets[id];
    if (file.chunks.length < 3) return null;
    let lookahead = 0;
    const piece = async (from: number, to: number) => {
      if (!active()) throw new Error("Вкладка закрыта.");
      const index = Math.floor(from / SITE_CHUNK_BYTES);
      const chunks = file.chunks.slice(index, Math.ceil(to / SITE_CHUNK_BYTES));
      // Расширяем только промах по уже запрошенному диапазону этого видео.
      // Прочитанный блок из кэша не должен сам запускать дополнительные запросы.
      if (lookahead && chunks.some(cid => !blocks.has(cid.toString()))) {
        const end = Math.min(file.size, to + lookahead);
        const limit = Math.min(index + chunks.length + 2, Math.ceil(end / SITE_CHUNK_BYTES));
        await ensure([{size:file.size, chunks:file.chunks.slice(index,limit)}], active);
      } else await ensure([{ size: file.size, chunks }], active);
      return chunks.map((cid, i) => {
        const base = (index + i) * SITE_CHUNK_BYTES;
        return decoder.decode(blocks.get(cid.toString())!.subarray(Math.max(0, from - base), to - base));
      }).join("");
    };
    // Последний блок нужен для точной длины и таблицы перемотки в конце файла.
    await ensure([{ size: file.size, chunks: [file.chunks[0], file.chunks[file.chunks.length - 1]] }], active);
    const head = /^data:video\/(webm|mp4);base64,/i.exec(await piece(0, 32));
    if (!head) return null;
    const prefix = head[0].length;
    const tail = await piece(file.size - 4, file.size);
    if ((file.size - prefix) % 4 || !/^[a-z0-9+/]{2,4}={0,2}$/i.test(tail)) return null;
    const size = (file.size - prefix) / 4 * 3 - (tail.endsWith("==") ? 2 : tail.endsWith("=") ? 1 : 0);
    return {
      container: head[1].toLowerCase() === "webm" ? "webm" : "mp4", size,
      planRead(bytes) {
        lookahead = Number.isFinite(bytes) ? Math.min(2 * SITE_CHUNK_BYTES, Math.max(0, Math.floor(bytes / 3) * 4)) : 0;
      },
      async read(start, end) {
        if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start < 0 || start >= end || end > size)
          throw new Error("Неверный диапазон видео.");
        const left = Math.floor(start / 3), right = Math.ceil(end / 3);
        const text = await piece(prefix + left * 4, prefix + right * 4);
        if (!/^[a-z0-9+/]+={0,2}$/i.test(text)) throw new Error("Повреждён фрагмент видео.");
        const binary = atob(text), shift = start % 3;
        if (binary.length < shift + end - start) throw new Error("Недостаточно данных.");
        const result = new Uint8Array(end - start);
        for (let i = 0; i < result.length; i++) result[i] = binary.charCodeAt(shift + i);
        return result;
      },
    };
  };
  if (tracks && loadMedia && assets) {
    const head=startBlocks(pages.find(p=>p.path===path)?.html??"");
    // Недоступное высокое качество быстро уступает место базовой дорожке.
    // Длительное восстановление нужно только последнему доступному варианту.
    loadMedia.film={id:assets.length,tracks,file:(i,active,sample)=>
      filmFile(tracks[i],proof,fetch,active,sample,i===0?head:0,i===0?playbackSignal:undefined)};
  }
  return { root, title: manifest.title, pages, loadMedia, assetCount: tracks ? (assets?.length??0)+1 : assets?.length, complete,
    ...(tracks ? {film:true} : {}) };
}
