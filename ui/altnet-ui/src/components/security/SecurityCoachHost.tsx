import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion, useMotionValue } from "framer-motion";
import type { SecurityEvent, SecuritySeverity } from "../../core/security/types";
import { defaultTtlMs, subscribeSecurityEvents } from "../../core/security/bus";
import { dismiss } from "../../core/security/storage";
import "./securityCoach.css";

type UiEvent = SecurityEvent & { _receivedAt: number };

function borderBySeverity(s: SecuritySeverity): string {
  switch (s) {
    case "critical":
      return "border-red-500/60";
    case "warning":
      return "border-amber-500/60";
    case "info":
    default:
      return "border-slate-500/40";
  }
}

function titleBySeverity(s: SecuritySeverity): string {
  switch (s) {
    case "critical":
      return "Критично";
    case "warning":
      return "Важно";
    case "info":
    default:
      return "Подсказка";
  }
}

function btnClass(kind: string | undefined): string {
  switch (kind) {
    case "danger":
      return "bg-red-600 text-white hover:bg-red-500";
    case "primary":
      return "bg-slate-100 text-slate-900 hover:bg-white";
    case "secondary":
      return "bg-slate-700 text-white hover:bg-slate-600";
    case "ghost":
    default:
      return "bg-transparent text-slate-200 hover:text-white hover:bg-slate-800";
  }
}

const POS_KEY = "altnet.ui.securityCoach.pos.v1";

function safeLoadPos(): { x: number; y: number } | null {
  try {
    const raw = localStorage.getItem(POS_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { x?: unknown; y?: unknown };
    if (typeof parsed.x !== "number" || typeof parsed.y !== "number") return null;
    if (!Number.isFinite(parsed.x) || !Number.isFinite(parsed.y)) return null;
    return { x: parsed.x, y: parsed.y };
  } catch {
    return null;
  }
}

function safeSavePos(x: number, y: number) {
  try {
    localStorage.setItem(POS_KEY, JSON.stringify({ x, y }));
  } catch {
    // ignore
  }
}

export function SecurityCoachHost({reading=false}:{reading?:boolean}) {
  const [events, setEvents] = useState<UiEvent[]>([]);
  const [mobileExpanded, setMobileExpanded] = useState(false);

  // Drag/position (перетаскивание окна подсказок)
  const host=useRef<HTMLDivElement>(null);
  const drag=useRef<{id:number;left:number;top:number}|null>(null);
  const x = useMotionValue(0);
  const y = useMotionValue(0);

  const position=useCallback((left:number,top:number)=>{
    const el=host.current;
    if(!el||window.innerWidth<640)return;
    const clamp=(n:number,origin:number,size:number,screen:number)=>
      Math.max(8-origin,Math.min(n,screen-size-origin-8));
    x.set(clamp(left,el.offsetLeft,el.offsetWidth,window.innerWidth));
    y.set(clamp(top,el.offsetTop,el.offsetHeight,window.innerHeight));
  },[x,y]);

  const showing=events.some(ev=>!reading||ev.code!=="UI_INTRO"||ev.severity!=="info");
  useLayoutEffect(()=>{
    const el=host.current;
    if(!el||!showing)return;
    function fit(){
      if(drag.current)return;
      const pos=safeLoadPos();
      position(pos?.x??0,pos?.y??0);
    }
    fit();
    const observer=new ResizeObserver(fit);
    observer.observe(el);
    window.addEventListener("resize",fit);
    return ()=>{drag.current=null;observer.disconnect();window.removeEventListener("resize",fit);};
  },[position,showing]);

  const resetPos = () => {
    x.set(0);
    y.set(0);
    safeSavePos(0, 0);
  };

  useEffect(() => {
    const unsub = subscribeSecurityEvents((ev) => {
      setEvents((prev) => {
        // дедуп внутри текущей сессии
        if (ev.dedupeKey && prev.some((xx) => xx.dedupeKey === ev.dedupeKey)) return prev;
        return [{ ...ev, _receivedAt: Date.now() }, ...prev].slice(0, 4);
      });
    });
    return unsub;
  }, []);

  // авто-dismiss по ttl
  useEffect(() => {
    const timers: number[] = [];
    for (const ev of events) {
      if (ev.sticky) continue;
      const ttl = ev.ttlMs ?? defaultTtlMs(ev.severity);
      if (ttl <= 0) continue;

      const t = window.setTimeout(() => {
        setEvents((prev) => prev.filter((x0) => x0.id !== ev.id));
      }, ttl);
      timers.push(t);
    }
    return () => timers.forEach((t) => window.clearTimeout(t));
  }, [events]);

  // Выбор профиля уже виден в браузере. Предупреждения и критичные события остаются.
  const visible = events.filter(ev=>!reading||ev.code!=="UI_INTRO"||ev.severity!=="info");
  const containerClass = useMemo(
    () =>
      // Важно: делаем как “toast stack”, но с одной «шапкой» (перетаскивание)
      "security-coach fixed bottom-4 right-4 z-[9999] w-[380px] max-w-[calc(100vw-2rem)] select-none",
    []
  );

  return (
    <AnimatePresence>
      {visible.length>0 && (
        <motion.div
          className={containerClass}
          data-expanded={mobileExpanded}
          aria-live="polite"
          aria-relevant="additions"
          ref={host}
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.18, ease: "easeOut" }}
          style={{ x, y }}
        >
          {/* Header / drag handle */}
          <div
            className={[
              "security-coach-header mb-2 flex items-center justify-between gap-2",
              "rounded-xl border border-white/10 bg-slate-900/95 px-3 py-2 text-slate-100 shadow-lg backdrop-blur",
            ].join(" ")}
          >
            <div
              className="security-coach-drag min-w-0 cursor-grab text-xs font-semibold uppercase tracking-wide text-slate-200"
              title="Перетащите, чтобы переместить окно подсказок"
              style={{touchAction:"none"}}
              onPointerDown={e=>{
                if(!e.isPrimary||e.button!==0||drag.current)return;
                e.currentTarget.setPointerCapture(e.pointerId);
                drag.current={id:e.pointerId,left:e.clientX-x.get(),top:e.clientY-y.get()};
              }}
              onPointerMove={e=>{
                const start=drag.current;
                if(start?.id===e.pointerId)position(e.clientX-start.left,e.clientY-start.top);
              }}
              onLostPointerCapture={e=>{
                if(drag.current?.id!==e.pointerId)return;
                drag.current=null;
                safeSavePos(x.get(),y.get());
              }}
            >
              {visible.some(event=>event.severity!=="info")?"Уведомления безопасности":"Подсказки безопасности"}
            </div>
            <button type="button" className="security-coach-toggle" aria-expanded={mobileExpanded}
              aria-controls="security-coach-events" onClick={() => setMobileExpanded(value => !value)}>
              {visible.some(event => event.severity !== "info") ? "Важное уведомление" : "Подсказки безопасности"} · {visible.length}
              <span aria-hidden="true">{mobileExpanded ? "⌄" : "⌃"}</span>
            </button>

            <div className="security-coach-actions flex items-center gap-2">
              <button
                type="button"
                className="rounded-md px-2 py-1 text-xs text-slate-300 hover:bg-slate-800 hover:text-white"
                onClick={resetPos}
                title="Сбросить позицию"
              >
                Сброс
              </button>

              <button
                type="button"
                className="rounded-md px-2 py-1 text-slate-300 hover:bg-slate-800 hover:text-white"
                onClick={() => setEvents([])}
                aria-label="Закрыть все"
                title="Закрыть все"
              >
                ✕
              </button>
            </div>
          </div>

          <div id="security-coach-events" className="security-coach-events space-y-2">
            <AnimatePresence initial={false}>
              {visible.map((ev) => (
                <motion.div
                  key={ev.id}
                  layout
                  initial={{ opacity: 0, y: 12 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: 12 }}
                  transition={{ duration: 0.16, ease: "easeOut" }}
                  className={[
                    "rounded-xl border p-3 shadow-lg",
                    "bg-slate-900/95 text-slate-100 backdrop-blur",
                    borderBySeverity(ev.severity),
                  ].join(" ")}
                >
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <div className="text-xs uppercase tracking-wide text-slate-300">
                        {titleBySeverity(ev.severity)} · {ev.code}
                      </div>
                      <div className="mt-1 text-sm font-semibold">{ev.title}</div>
                    </div>

                    <button
                      className="shrink-0 rounded-md px-2 py-1 text-slate-300 hover:bg-slate-800 hover:text-white"
                      onClick={() =>
                        setEvents((prev) => prev.filter((x0) => x0.id !== ev.id))
                      }
                      aria-label="Закрыть"
                      title="Закрыть"
                      type="button"
                    >
                      ✕
                    </button>
                  </div>

                  <div className="mt-2 text-sm text-slate-200">{ev.message}</div>

                  {ev.details && ev.details.length > 0 && (
                    <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-slate-300">
                      {ev.details.map((d, idx) => (
                        <li key={idx}>{d}</li>
                      ))}
                    </ul>
                  )}

                  {ev.actions && ev.actions.length > 0 && (
                    <div className="mt-3 flex flex-wrap gap-2">
                      {ev.actions.map((a, idx) => (
                        <button
                          key={a.id ?? idx}
                          type="button"
                          className={[
                            "rounded-lg px-3 py-1.5 text-xs transition",
                            btnClass(a.kind),
                          ].join(" ")}
                          onClick={() => {
                            a.onClick?.();
                            if (a.closeOnClick) setEvents(prev => prev.filter(item => item.id !== ev.id));
                          }}
                        >
                          {a.label}
                        </button>
                      ))}
                    </div>
                  )}

                  {ev.dedupeKey && ev.severity !== "critical" && (
                    <div className="mt-2 text-[11px] text-slate-400">
                      <button
                        type="button"
                        className="underline underline-offset-2 hover:text-slate-200"
                        onClick={() => {
                          dismiss(ev.dedupeKey!);
                          setEvents(prev => prev.filter(item => item.id !== ev.id));
                        }}
                      >
                        Не показывать такие подсказки снова
                      </button>
                    </div>
                  )}
                </motion.div>
              ))}
            </AnimatePresence>
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
