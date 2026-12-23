import { PREVIEW, PREVIEW_AGE, previewBatch, previewRange } from "./previewStore";
import { workspaceRecords } from "../nativeWorkspaceRecords";
import { createSitePackage, SITE_MAX_CAR_BYTES, filmIndex, verifySitePackage, type VerifiedSite } from "./ipfsSitePackage";
import { parseBrowserRoot } from "./siteCid";
import type { PrivacyProfile } from "../policy/types";

export async function verifyCar(car: Uint8Array, root: string): Promise<VerifiedSite> {
  const cid = parseBrowserRoot(root);
  if (cid.code === 0x71) return verifySitePackage(car, cid.toString());
  const { verifyUnixfsSite } = await import("./unixfsSite");
  return verifyUnixfsSite(car, cid.toString());
}

// Храним исходный CAR и проверяем его заново при каждом открытии по CID.
// Это локальный кэш, он не выполняет сетевых запросов и не подтверждает автора.
const DATABASE = "altnet-ipfs-site-cache";
const STORE = "cars";

export function ipfsCacheKey(root: string, profile?: PrivacyProfile): string {
  const canonical = parseBrowserRoot(root).toString();
  if (profile === undefined) return canonical; // Старый общий список сохраняется без изменений.
  if (profile !== "anon" && profile !== "fast") throw new Error("Неизвестный профиль кэша IPFS.");
  return `profile:${profile}:${canonical}`;
}

async function openDb(name:string): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    let settled = false;
    const request = indexedDB.open(name, 1);
    const timer = setTimeout(() => fail(new Error("Хранилище IPFS не ответило.")), 10000);
    function fail(error: unknown) { if (!settled) { settled = true; clearTimeout(timer); reject(error); } }
    request.onupgradeneeded = () => { if (!request.result.objectStoreNames.contains(STORE)) request.result.createObjectStore(STORE); };
    request.onerror = () => fail(request.error || new Error("Не удалось открыть хранилище IPFS."));
    request.onblocked = () => fail(new Error("Хранилище IPFS занято другой вкладкой."));
    request.onsuccess = () => {
      if (settled) { request.result.close(); return; }
      settled = true; clearTimeout(timer); request.result.onversionchange = () => request.result.close(); resolve(request.result);
    };
  });
}

async function transact<T>(mode: IDBTransactionMode, action: (store: IDBObjectStore, result: (value: T) => void) => void, name=DATABASE): Promise<T> {
  const db = await openDb(name);
  try {
    return await new Promise<T>((resolve, reject) => {
      const tx = db.transaction(STORE, mode);
      let value: T, settled = false;
      const timer = setTimeout(() => { try { tx.abort(); } catch { /* транзакция уже завершена */ } finish(new Error("Хранилище IPFS не ответило.")); }, 30000);
      function finish(error?: unknown) { if (settled) return; settled = true; clearTimeout(timer); if (error !== undefined) reject(error); else resolve(value); }
      tx.oncomplete = () => finish();
      tx.onabort = () => finish(tx.error || new Error("Операция с IPFS прервана."));
      tx.onerror = () => finish(tx.error || new Error("Не удалось обработать кэш IPFS."));
      try { action(tx.objectStore(STORE), result => { value = result; }); } catch (error) { try { tx.abort(); } catch { /* уже завершено */ } finish(error); }
    });
  } finally { db.close(); }
}

// A separate web database keeps temporary keys out of profile migrations.
async function updatePreview(item:{op:"sweep"|"preview";key:string;value?:ArrayBuffer}, signal?:AbortSignal) {
  const native=workspaceRecords();
  if(native)return (await native.batch(DATABASE,[item]))[0];
  const results:unknown[]=[];
  await transact<void>("readwrite", store=>{
    signal?.throwIfAborted();
    previewBatch(IDBKeyRange,store,item,results);
  },PREVIEW);
  return results[0];
}

export async function sweepPreviews(profile:PrivacyProfile) {
  return updatePreview({op:"sweep",key:profile});
}

export async function cacheVerifiedSite(car: Uint8Array, root: string, profile?: PrivacyProfile, signal?: AbortSignal, retention:"saved"|"preview"="saved"): Promise<VerifiedSite> {
  signal?.throwIfAborted();
  if (!(car instanceof Uint8Array) || !car.length || car.length > SITE_MAX_CAR_BYTES) throw new Error("Некорректный размер архива сайта.");
  const snapshot = car.slice();
  const site = await verifyCar(snapshot, root);
  signal?.throwIfAborted();
  const key = ipfsCacheKey(site.root, profile), native = workspaceRecords();
  if(retention==="preview" && profile)await updatePreview({op:"preview",key,value:snapshot.buffer},signal);
  else if (native) await native.batch(DATABASE,[{op:"put",key,value:snapshot.buffer}]);
  else await transact<void>("readwrite", store => { signal?.throwIfAborted(); store.put(snapshot.buffer, key); });
  return site;
}

async function readCar(key: string): Promise<unknown> {
  const native = workspaceRecords();
  if (native) return (await native.batch(DATABASE,[{op:"read",key}]))[0];
  const saved=await transact<unknown>("readonly", (store, result) => {
    const request = store.get(key);
    request.onsuccess = () => result(request.result);
  });
  const part=/^profile:(anon|fast):(b[a-z2-7]{58})$/.exec(key);
  if(saved!==undefined || !part)return saved;
  return transact<unknown>("readonly",(store,result)=>{
    const req=store.openCursor(previewRange(IDBKeyRange,part[1],part[2]),"prev");
    req.onsuccess=()=>{
      const key=req.result?.key;
      if(Array.isArray(key) && Date.now()-Number(key[3])<PREVIEW_AGE)result(req.result?.value);
    };
  },PREVIEW);
}

// Импорт по адресу для чтения не меняет чужую публикацию. Для ручной
// раздачи всегда заново собираем страницы из проверенного содержимого.
export async function prepareCarUpload(bytes:ArrayBuffer,root:string){
  const site=await verifyCar(new Uint8Array(bytes),root);
  if(site.film||site.resources||parseBrowserRoot(root).code!==0x71)
    throw Error("Для публикации нужен проект AltNet со встроенными файлами.");
  for(const {html} of site.pages){
    // Разрешаем только поставляемые вместе с клиентом сценарии конструктора.
    // Данные стороннего сценария нельзя безопасно переписать регулярным выражением.
    const scripts=html.match(/<script\b/gi)?.length??0;
    if(scripts){
      if(scripts>2)throw Error();
      const {SITE_RUNTIME_HASH,LOTTIE_HASH}=await import("../security/scriptHashes");
      let known=0;
      for(const [,body] of html.matchAll(/<script(?: data-altnet-lottie)?>([\s\S]*?)<\/script>/g)){
        const hash=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(body));
        if(![SITE_RUNTIME_HASH,LOTTIE_HASH].includes(btoa(String.fromCharCode(...new Uint8Array(hash)))))throw Error();
        known++;
      }
      if(known!==scripts)throw Error();
    }
    if(/<template\b[^>]*data-animation-json/i.test(html)){
      // Внешний архив с произвольной структурой анимации требует повторного
      // импорта JSON в конструктор, где проверяются все слои.
      const {readAnimation}=await import("../../screens/SiteBuilder/lottie");
      const nodes=html.match(/<template\b[^>]*data-animation-json/gi)?.length;
      let clean=0;
      for(const [,data] of html.matchAll(/<template data-animation-json>([^<]*)<\/template>/g)){
        const text=data.replaceAll("&quot;",'"').replaceAll("&lt;","<").replaceAll("&gt;",">").replaceAll("&amp;","&");
        if(JSON.stringify(readAnimation(text))!==text)throw Error();
        clean++;
      }
      if(clean!==nodes)throw Error();
    }
  }
  return createSitePackage(site.title,site.pages);
}

/** Кнопка раздачи в просмотрщике не имеет права менять адрес сайта. */
export async function cachedAnonArchive(root:string):Promise<ArrayBuffer>{
  const bytes=await readCar(ipfsCacheKey(root,"anon"));
  if(!(bytes instanceof ArrayBuffer) || !bytes.byteLength || bytes.byteLength>SITE_MAX_CAR_BYTES)throw Error();
  const fresh=await prepareCarUpload(bytes,root);
  const source=new Uint8Array(bytes);
  if(fresh.root!==root||source.length!==fresh.car.length||source.some((v,i)=>v!==fresh.car[i]))
    throw Error("После очистки изменится архив.");
  return new Uint8Array(fresh.car).buffer;
}

// Экспорт конструктора не должен отправлять в сеть адрес из чужого шаблона.
export async function cachedFilmIndex(root:string, profile:PrivacyProfile) {
  const bytes=await readCar(ipfsCacheKey(root,profile));
  if (!(bytes instanceof ArrayBuffer)) throw Error("Сначала откройте ссылку на ролик в этом профиле AltNet.");
  return filmIndex(new Uint8Array(bytes),root);
}

export async function readCachedSite(root: string, profile?: PrivacyProfile, path="index.html"): Promise<VerifiedSite | null> {
  const canonical = parseBrowserRoot(root).toString();
  const value = await readCar(ipfsCacheKey(canonical, profile));
  if (value === undefined) return null;
  if (!(value instanceof ArrayBuffer) || !value.byteLength || value.byteLength > SITE_MAX_CAR_BYTES) throw new Error("Локальная копия IPFS повреждена; данные не изменены.");
  const site=await verifyCar(new Uint8Array(value), canonical);
  if (!site.film || !profile) return site;
  const {openSitePage}=await import("./ipfsSitePackage");
  return openSitePage(canonical,path,async (select,media)=>{
    if (!media) return new Uint8Array(value);
    const records=workspaceRecords();
    if (!records) throw new Error("Требуется клиент AltNet.");
    const [part]=await records.batch("site-transport",[{cid:canonical,profile,select,...media}]);
    if (!(part instanceof ArrayBuffer)) throw new Error("Часть недоступна.");
    return new Uint8Array(part);
  });
}

export async function deleteCachedSite(root: string, profile?: PrivacyProfile): Promise<void> {
  const canonical = parseBrowserRoot(root).toString();
  const key = ipfsCacheKey(canonical, profile), native = workspaceRecords();
  if (native) await native.batch(DATABASE, [{ op: "delete", key }]);
  else {
    if(profile)await transact<void>("readwrite",store=>{store.delete(previewRange(IDBKeyRange,profile,canonical));},PREVIEW);
    await transact<void>("readwrite", store => { store.delete(key); });
  }
}

/** Копирует старую запись только по запросу, с повторной проверкой и без замены новой. */
export async function copyLegacyCachedSite(root: string, profile: PrivacyProfile): Promise<VerifiedSite | null> {
  const canonical = parseBrowserRoot(root).toString();
  const key = ipfsCacheKey(canonical, profile);
  const value = await readCar(canonical);
  if (value === undefined) return null;
  if (!(value instanceof ArrayBuffer) || !value.byteLength || value.byteLength > SITE_MAX_CAR_BYTES) throw new Error("Старая копия IPFS повреждена; данные не изменены.");
  const snapshot = value.slice(0);
  const site = await verifyCar(new Uint8Array(snapshot), canonical);
  // add выполняется в транзакции и не перезаписывает существующую запись,
  // даже если другая вкладка создала её после начала проверки.
  try {
    const native = workspaceRecords();
    if (native) await native.batch(DATABASE,[{op:"add",key,value:snapshot}]);
    else await transact<void>("readwrite", store => { store.add(snapshot, key); });
  } catch (error) {
    if (error instanceof DOMException && error.name === "ConstraintError") throw new Error("В этом профиле уже есть копия IPFS; данные не изменены.");
    throw error;
  }
  return site;
}

// Только ключи постоянных копий. Не извлекаем весь CAR, временные просмотры и общие записи.
export async function savedRoots(profile:PrivacyProfile){
  if(profile!=="anon"&&profile!=="fast")throw Error();
  const native=workspaceRecords(),prefix="profile:"+profile+":";
  const keys=native?(await native.batch(DATABASE,[{op:"metadata",key:prefix}]))[0]:
    await transact<IDBValidKey[]>("readonly",(store,done)=>{
      const req=store.getAllKeys(IDBKeyRange.bound(prefix,prefix+"\uffff"),500);
      req.onsuccess=()=>done(req.result);
    });
  if(!Array.isArray(keys)||keys.length>500)throw Error();
  return keys.flatMap((k:unknown)=>{
    if(typeof k!=="string"||!k.startsWith(prefix))return [];
    try{const id=k.slice(prefix.length);return parseBrowserRoot(id).toString()===id?[id]:[];}catch{return [];}
  });
}
