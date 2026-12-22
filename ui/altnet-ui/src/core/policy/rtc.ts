import type { EffectiveSessionMode, RtcPolicy } from "./types";

export function computeRtcPolicy(esm: EffectiveSessionMode): RtcPolicy {
  return esm.family === "fast"
    ? {transport: "yggdrasil", note: "Эфир передаёт зашифрованный звук через Yggdrasil."}
    : {transport: "unavailable", note: "Для голосового звонка на двоих откройте «Эфир через Tor» и создайте отдельное приглашение."};
}
