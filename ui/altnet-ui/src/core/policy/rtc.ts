import type { EffectiveSessionMode, RtcPolicy } from "./types";

export function computeRtcPolicy(esm: EffectiveSessionMode): RtcPolicy {
  return esm.family === "fast"
    ? {transport: "yggdrasil", note: "Эфир передаёт зашифрованный звук через Yggdrasil."}
    : {transport: "unavailable", note: "Звонки через отдельную анонимную личность Tor пока недоступны."};
}
