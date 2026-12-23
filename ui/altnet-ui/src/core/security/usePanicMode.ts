import { useEffect, useState } from "react";
import { pushSecurityEvent } from "./bus";
import { getPanicMode, onPanicModeChange, setPanicMode } from "./panic";

/**
 * UI-хук для “паники”.
 * Паника = локальный флаг, который должен блокировать любые сетевые действия (fail-closed).
 */
export function usePanicMode(): [boolean, (enabled: boolean) => void] {
  const [enabled, setEnabled] = useState<boolean>(() => getPanicMode());

  useEffect(() => onPanicModeChange(setEnabled), []);

  function change(next:boolean) {
    void setPanicMode(next).catch(()=>false).then(ok=>{
      if(!ok)pushSecurityEvent({
        severity:"critical",code:"PANIC_CHANGE_FAILED",sticky:true,
        title:"Не удалось изменить режим паники",
        message:"Проверьте доступ к хранилищу. Для полной изоляции отключите сеть в операционной системе.",
      });
    });
  }
  return [enabled, change];
}
