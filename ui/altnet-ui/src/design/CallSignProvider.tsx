import { useEffect, useState, type ReactNode } from "react";
import { CallSignContext, decodeCallSign, defaultCallSigns, isSignRoom, sameCallSign, type CallSign, type SignOverrides, type SignRoom } from "./callSigns";

const prefix = "altnet.designReview.callsign.v1.";
function readOverrides(): SignOverrides {
  const found: SignOverrides = {};
  try {
    for (const room of Object.keys(defaultCallSigns)) {
      if (!isSignRoom(room)) continue;
      const sign = decodeCallSign(localStorage.getItem(prefix + room));
      if (sign) found[room] = sign;
    }
  } catch { /* В ограниченном профиле выбор действует в текущем окне. */ }
  return found;
}

export default function CallSignProvider({ children }: { children: ReactNode }) {
  const [overrides, setOverrides] = useState(readOverrides);
  useEffect(() => {
    function sync(event: StorageEvent) {
      if (event.key === null || (event.key.startsWith(prefix) && isSignRoom(event.key.slice(prefix.length)))) setOverrides(readOverrides());
    }
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, []);

  function apply(room: SignRoom, sign: CallSign) {
    const original = sameCallSign(sign, defaultCallSigns[room]);
    setOverrides(previous => {
      const next = { ...previous };
      if (original) delete next[room];
      else next[room] = sign;
      return next;
    });
    try {
      if (original) localStorage.removeItem(prefix + room);
      else localStorage.setItem(prefix + room, sign.glyph + "/" + sign.palette);
    } catch { /* Остальные беседы продолжают работать в памяти окна. */ }
  }
  return <CallSignContext.Provider value={{ overrides, apply }}>{children}</CallSignContext.Provider>;
}
