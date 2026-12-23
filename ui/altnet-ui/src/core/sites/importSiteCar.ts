import type {PrivacyProfile} from "../policy/types";
import {parseBrowserRoot} from "./siteCid";

type Source = {source:"file";file:File|null} | {source:"onion";onion:string} | {source:"mesh"} | {source:"contacts"};

/** CID задаёт получатель. Файл и шлюз не могут подменить его или выбрать другой профиль. */
export async function importSiteCar(input:Source,cid:string,profile:PrivacyProfile,signal:AbortSignal){
  const root=parseBrowserRoot(cid.trim()).toString();
  signal.throwIfAborted();
  let bytes:Uint8Array;
  if(input.source==="mesh" && typeof window!=="undefined" && window.location.protocol==="resource:" && window.altNetSecurity?.windowsMesh){
    if(profile!=="fast") throw Error("Выберите быстрый профиль.");
    // Выполнить до первой динамической загрузки, пока браузер подтверждает нажатие.
    const data=await window.altNetSecurity.windowsMesh("meshCar",root);
    signal.throwIfAborted();
    if(!(data instanceof ArrayBuffer)||!data.byteLength||data.byteLength>72*1024*1024)throw Error("Некорректный ответ узла.");
    bytes=new Uint8Array(data);
  }else if(input.source==="file"){
    const {SITE_MAX_CAR_BYTES}=await import("./ipfsSitePackage");
    const file=input.file;
    if(!file || !file.size || file.size>SITE_MAX_CAR_BYTES)throw new Error("Некорректный размер файла CAR.");
    bytes=new Uint8Array(await file.arrayBuffer());
  }else{
    const {fetchMeshCar,fetchOnionCar,fetchContactCar}=await import("./onionCar");
    signal.throwIfAborted();
    bytes=input.source==="contacts"?await fetchContactCar(root,profile,signal):
      input.source==="mesh"?await fetchMeshCar(root,profile,signal):
      await fetchOnionCar(input.onion.trim(),root,profile,signal);
  }
  const {cacheVerifiedSite}=await import("./ipfsSiteCache");
  signal.throwIfAborted();
  return cacheVerifiedSite(bytes,root,profile,signal,input.source==="file"?"saved":"preview");
}
