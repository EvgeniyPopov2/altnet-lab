import type {PrivacyProfile} from "../policy/types";
import {parseBrowserRoot} from "./siteCid";

type Source = {source:"file";file:File|null} | {source:"onion";onion:string} | {source:"mesh"} | {source:"contacts"};

/** CID задаёт получатель. Файл и шлюз не могут подменить его или выбрать другой профиль. */
export async function importSiteCar(input:Source,cid:string,profile:PrivacyProfile,signal:AbortSignal){
  const root=parseBrowserRoot(cid.trim()).toString();
  signal.throwIfAborted();
  let bytes:Uint8Array;
  if(input.source==="file"){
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
