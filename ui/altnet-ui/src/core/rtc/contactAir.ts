import {cinemaAir} from "./cinemaAir";
import type { NativeVoiceState } from "./nativeVoice";
export type AirEndpoint = {device:string; address:string; certificate:string};
export type AirMember = AirEndpoint & {id:string; name:string};
export type AirInvite = {cinema?:string;room:string; group:string; sender:string; cards:string[]};
export type LinkCandidate={card:string; pin:string; address:string; owner?:string; code?:string};
export type FastPeers={total:number; online:number; ready:boolean; backup:boolean; shared:boolean; rtt:number|null; kbps:number|null};
export type FastSurvey={checked:number; total:number; running:boolean; rtt?:number; up?:number; down?:number; level?:number; reason?:"latency"|"speed"|"ok"};
export type LinkStatus={peers?:FastPeers;recommendations?:{enabled:boolean;accepted:number;pending:number};request?:LinkCandidate; ready?:LinkCandidate; waiting?:string; joined?:string; transportError?:boolean; mixedAccess?:"allowed"|"blocked"; entryRoute?:"tor"; entryConnected?:boolean};
export type AirStatus = {liveActive?:boolean;cinema?:string;room:string|null; host:string|null; roster:string[]; delivery:Record<string,"sending"|"queued"|"delivered"|"unavailable"|"accepted"|"declined">;
  invite:AirInvite|null; state:NativeVoiceState; missed?:{offer:string;sender:string;at:number}[]; update?:{hash:string;device:string;sender:string;card:string};
  links?:LinkStatus;
  survey?:FastSurvey|null;
  networkInvites?:{id:string;sender:string;issuer:string;until:number}[]};
export async function airRequest<T>(op:string, data:unknown={}):Promise<T> {
  if (!window.altNetVoice?.air) throw Error("Откройте быстрый профиль в приложении AltNet.");
  // Включая опросы фоновой синхронизации устройств.
  const probe=op==="airPoll" && data && typeof data==="object" && "probe" in data && Array.isArray(data.probe)
    ? {probe:data.probe} : {};
  const body=op==="airPoll"?{cinema:cinemaAir.policy(),...probe}:data;
  const result=await window.altNetVoice.air(op,JSON.stringify(body));
  if (result && typeof result==="object" && "airError" in result) throw Error(String(result.airError));
  return result as T;
}

export function inviteToAir(contact="") {
  window.dispatchEvent(new CustomEvent("altnet-open-contact-air",{detail:contact}));
}

export function voiceSign(name: string) {
  const signs = ["maya", "leo", "sonya", "walk", "me"];
  // The same participant keeps their glyph and palette at both ends.
  let hash = 0;
  for (const char of name) hash = (Math.imul(hash, 31) + char.charCodeAt(0)) >>> 0;
  return signs[hash % signs.length];
}
