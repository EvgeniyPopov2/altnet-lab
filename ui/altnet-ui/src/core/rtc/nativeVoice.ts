import type { PrivacyProfile } from "../policy/types";

export type NativeVoiceState = {
  phase: "idle" | "waiting" | "proving" | "checking" | "incoming" | "ringing" | "connected" | "error";
  nonce?: string;
  peerNonce?: string;
  peerProof?: string;
  self: string;
  peer: string;
  muted: boolean;
  localLevel: number;
  remoteLevel: number;
  localSpeaking: boolean;
  remoteSpeaking: boolean;
  participants?: {id: string; name: string; level: number; speaking: boolean}[];
  error?: string;
};
export type NativeVoice = {
  air?(op:string,json:string): Promise<unknown>;
  identity?(): Promise<{localCert:string;peerCert:string}>;
  dial?(localCert:string,peerCert:string): Promise<NativeVoiceState>;
  listen?(localCert:string,peerCert:string): Promise<NativeVoiceState>;
  prove?(proof:string): Promise<NativeVoiceState>;
  verified?(): Promise<NativeVoiceState>;
  accept?(): Promise<NativeVoiceState>;
  status(): Promise<NativeVoiceState>;
  join(): Promise<unknown>;
  mute(muted: boolean): Promise<unknown>;
  leave(): Promise<unknown>;
};
declare global { interface Window { altNetVoice?: NativeVoice } }

export function nativeVoiceRoom(
  host: Pick<Location, "protocol" | "hostname" | "pathname">,
  api: NativeVoice | undefined, profile: PrivacyProfile, server: string, channel: string
): NativeVoice | undefined {
  if (host.protocol !== "resource:" || host.hostname !== "altnet-workspace" || host.pathname !== "/index.html") return;
  if (profile !== "fast" || server !== "altdev" || channel !== "voice") return;
  return api;
}

// A pending join must finish its teardown before a new click can acquire the native microphone.
let releasing = false;
export function nativeVoiceReleasing() { return releasing; }
export function releaseNativeVoice(api: NativeVoice, pending?: Promise<unknown>) {
  releasing = true;
  const leave = async () => { try { await api.leave(); } catch { /* The native watchdog also releases on loss of its owner. */ } };
  void Promise.allSettled([leave(), pending]).then(async () => {
    if (pending) await leave();
    releasing = false;
  });
}
