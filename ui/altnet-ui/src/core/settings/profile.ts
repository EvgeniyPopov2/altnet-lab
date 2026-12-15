import { useEffect, useState } from "react";
import type { PrivacyProfile } from "../policy/types";
import { changePolicy, nativePanel, panelSettings } from "../security/panelPolicy";

const LS_KEY = "altnet.profile.v1";

export function getPrivacyProfile(): PrivacyProfile {
  if (typeof window === "undefined") return "anon";
  if (nativePanel()) return panelSettings().profile;
  const v = window.localStorage.getItem(LS_KEY);
  return v === "fast" ? "fast" : "anon";
}

export async function setPrivacyProfile(profile: PrivacyProfile): Promise<boolean> {
  if (typeof window === "undefined") return false;
  if (nativePanel()) return changePolicy({profile});
  try {
    window.localStorage.setItem(LS_KEY, profile);
  } catch {
    return false;
  }
  window.dispatchEvent(new CustomEvent("altnet:profile", { detail: { profile } }));
  return true;
}

export function onPrivacyProfileChange(cb: (profile: PrivacyProfile) => void): () => void {
  const handler = (e: Event) => {
    const ce = e as CustomEvent<{ profile: PrivacyProfile }>;
    const p = ce.detail?.profile === "fast" ? "fast" : "anon";
    if (!nativePanel() || panelSettings().profile === p) cb(p);
  };
  window.addEventListener("altnet:profile", handler as EventListener);
  return () => window.removeEventListener("altnet:profile", handler as EventListener);
}

export function usePrivacyProfile(): [PrivacyProfile, (p: PrivacyProfile) => void] {
  const [profile, setProfile] = useState<PrivacyProfile>(() => getPrivacyProfile());

  useEffect(() => onPrivacyProfileChange(setProfile), []);

  return [profile, setPrivacyProfile];
}
