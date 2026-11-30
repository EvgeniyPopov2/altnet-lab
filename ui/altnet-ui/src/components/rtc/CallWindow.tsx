import { useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion, useDragControls, useMotionValue } from "framer-motion";
import { usePrivacyProfile } from "../../core/settings/profile";
import { presetTitle, useRtcAudioConfig } from "../../core/rtc/audio";
import { AudioTuning } from "./AudioTuning";
import type { EffectiveSessionMode, RtcPolicy } from "../../core/policy/types";

import { AirTile } from "./AirStage";
import type { AirParticipant } from "./airParticipants";

export type CallParticipant = AirParticipant;

export type CallWindowModel = {
  kind: "voice" | "video";
  title: string;
  group?: boolean;

  /**
   * Политика сессии (что именно было разрешено policy-движком на момент старта).
   * Это НЕ “живая” политика: если пользователь потом переключит профиль —
   * в MVP мы не пересчитываем её и не “дропаем” звонок автоматически.
   * (Сделаем на следующих шагах.)
   */
  policy: {
    esm: EffectiveSessionMode;
    rtc: RtcPolicy;
  };

  /**
   * Участники с уже выданными транспортом аудиопотоками.
   * До получения потока у позывного нет голосовой активности.
   */
  participants?: CallParticipant[];
};

type Phase = "lobby" | "open";

const LS_POS_KEY = "altnet.callWindow.pos.v1";
const LS_MIN_KEY = "altnet.callWindow.minimized.v1";

function pad2(n: number) {
  return String(n).padStart(2, "0");
}

function durationMmSs(ms: number) {
  const s = Math.max(0, Math.floor(ms / 1000));
  const mm = pad2(Math.floor(s / 60));
  const ss = pad2(s % 60);
  return `${mm}:${ss}`;
}

export default function CallWindow({ call, onEnd }: { call: CallWindowModel | null; onEnd: () => void }) {
  const constraintsRef = useRef<HTMLDivElement | null>(null);
  const controls = useDragControls();

  // drag offsets (смещение относительно стартовой позиции bottom-left)
  const x = useMotionValue(0);
  const y = useMotionValue(0);

  const [minimized, setMinimized] = useState<boolean>(() => {
    if (typeof window === "undefined") return false;
    return window.localStorage.getItem(LS_MIN_KEY) === "1";
  });
    // Групповой звонок/голосовой канал: >2 участников.
  // Для DM обычно 2 ("Вы" + собеседник).
  const isGroupCall = useMemo(() => {
    const n = call?.participants?.length ?? 0;
    return call?.group || n > 2;
  }, [call]);

  const self = useMemo(() => {
    return call?.participants?.find((p) => p.id === "me") ?? null;
  }, [call]);

  const [phase, setPhase] = useState<Phase>("lobby");
  const [startedAt, setStartedAt] = useState<number>(Date.now());
  const [tick, setTick] = useState<number>(Date.now());

  const [micMuted, setMicMuted] = useState(false);
  const [camOn, setCamOn] = useState(false);
  const [speakerOn, setSpeakerOn] = useState(true);
  const [profile] = usePrivacyProfile();
  const [audio, patchAudio, resetAudio] = useRtcAudioConfig(profile);

  // загрузка сохранённой позиции окна (один раз)
  useEffect(() => {
    if (typeof window === "undefined") return;
    try {
      const raw = window.localStorage.getItem(LS_POS_KEY);
      if (!raw) return;
      const v = JSON.parse(raw) as { x?: unknown; y?: unknown };
      if (typeof v.x === "number") x.set(v.x);
      if (typeof v.y === "number") y.set(v.y);
    } catch {
      // ignore
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // persist minimized
  useEffect(() => {
    if (typeof window === "undefined") return;
    try {
      window.localStorage.setItem(LS_MIN_KEY, minimized ? "1" : "0");
    } catch {
      // ignore
    }
  }, [minimized]);

    // reset UI when new call appears
  useEffect(() => {
    if (!call) return;
    const now = Date.now();
    const group = call.group || (call.participants?.length ?? 0) > 2;

    // Для группового звонка показываем "лобби" (перед подключением).
    // Для DM оставляем прежний UX: сразу подключаемся.
    setPhase(group ? "lobby" : "open");
    if (!group) setStartedAt(now);
    setTick(now);

    setMicMuted(false);
    setCamOn(call.kind === "video");
    setSpeakerOn(true);

  }, [call]);


  // timer tick
  useEffect(() => {
    if (!call || phase !== "open") return;
    const i = window.setInterval(() => setTick(Date.now()), 1000);
    return () => window.clearInterval(i);
  }, [call, phase]);

  // esc => end
  useEffect(() => {
    if (!call) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onEnd();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [call, onEnd]);

  const durationText = useMemo(() => {
    if (!call) return "";
    if (phase === "lobby") return "Лобби";
    return durationMmSs(tick - startedAt);
  }, [call, phase, tick, startedAt]);

  const esmText = useMemo(() => {
    if (!call) return "";
    const esm = call.policy.esm;
    return `${esm.family.toUpperCase()}${esm.compat ? " (compat)" : ""}`;
  }, [call]);

  const rtcText = useMemo(() => {
    if (!call) return "";
    return call.policy.rtc.note;
  }, [call]);

  function persistPos() {
    if (typeof window === "undefined") return;
    try {
      window.localStorage.setItem(LS_POS_KEY, JSON.stringify({ x: x.get(), y: y.get() }));
    } catch {
      // ignore
    }
  }

  function setLocalMute(muted: boolean) {
    for (const track of self?.audioStream?.getAudioTracks() ?? []) {
      track.enabled = !muted && !self?.muted;
    }
    setMicMuted(muted);
  }

  function joinLobby() {
    const now = Date.now();
    setStartedAt(now);
    setTick(now);
    setPhase("open");
  }

  function joinLobbyMuted() {
    setLocalMute(true);
    joinLobby();
  }

  return (
    <AnimatePresence>
      {call && (
        <div ref={constraintsRef} className="fixed inset-0 z-50 pointer-events-none">
          <motion.div
            className={[
              "air-call-window pointer-events-auto absolute left-4 bottom-4",
              "rounded-2xl border border-white/10 bg-neutral-900/95 text-white shadow-xl backdrop-blur",
              minimized ? "w-[340px]" : "w-[420px]",
            ].join(" ")}
            style={{ x, y }}
            initial={{ opacity: 0, y: 16, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 16, scale: 0.98 }}
            transition={{ duration: 0.15 }}
            drag
            dragListener={false}
            dragControls={controls}
            dragConstraints={constraintsRef}
            dragMomentum={false}
            onDragEnd={persistPos}
          >
            {/* Drag handle (шапка) */}
            <div
              className="flex items-center justify-between gap-2 px-4 py-3 cursor-grab select-none"
              onPointerDown={(e) => controls.start(e)}
              title="Перетащите окно"
            >
              <div className="min-w-0">
                <div className="flex items-center gap-2 min-w-0">
                  <span className="text-lg">{call.kind === "video" ? "🎥" : "📞"}</span>
                  <div className="truncate font-semibold text-sm">{call.title}</div>
                  <span className="text-xs text-white/60">{durationText}</span>
                              </div>
                              <div className="text-xs text-white/60 mt-0.5">{phase === "open" ? "Окно звонка" : "Лобби"}</div>
                              <div className="mt-1 flex flex-wrap gap-1 text-[11px]">
                                  <span className="inline-flex items-center rounded-full border border-white/10 bg-white/5 px-2 py-0.5 text-white/70">
                                      NS: {presetTitle(audio.preset)}
                                  </span>
                                  {audio.aec && (
                                      <span className="inline-flex items-center rounded-full border border-white/10 bg-white/5 px-2 py-0.5 text-white/70">
                                          AEC
                                      </span>
                                  )}
                                  {audio.agc && (
                                      <span className="inline-flex items-center rounded-full border border-white/10 bg-white/5 px-2 py-0.5 text-white/70">
                                          AGC
                                      </span>
                                  )}
                                  {audio.dtx && (
                                      <span className="inline-flex items-center rounded-full border border-white/10 bg-white/5 px-2 py-0.5 text-white/70">
                                          DTX
                                      </span>
                                  )}
                              </div>

              </div>

              <div className="flex items-center gap-1 shrink-0">
                <button
                  type="button"
                  className="rounded-lg px-2 py-1 bg-white/10 hover:bg-white/20"
                  onPointerDown={(e) => e.stopPropagation()}
                  onClick={() => setMinimized((v) => !v)}
                  title={minimized ? "Развернуть" : "Свернуть"}
                >
                  {minimized ? "▢" : "—"}
                </button>
                <button
                  type="button"
                  className="rounded-lg px-2 py-1 bg-white/10 hover:bg-white/20"
                  onPointerDown={(e) => e.stopPropagation()}
                  onClick={onEnd}
                  title="Завершить звонок"
                >
                  ✕
                </button>
                            </div>
                        </div>

                        {!minimized && (
                            <div className="px-4 pb-4 space-y-3">
                                {/* Лобби (только для группового звонка) */}
                                {phase === "lobby" && isGroupCall && (
                                    <div className="rounded-xl border border-white/10 bg-white/5 p-3">
                                        <div className="flex items-start justify-between gap-2">
                                            <div>
                                                <div className="text-sm font-semibold text-white/90">Лобби перед входом</div>
                                                <div className="text-xs text-white/60 mt-0.5">
                                                    Вы войдёте как: {self?.label ?? "участник"}. Настройте микрофон/камеру и нажмите «Войти».
                                                </div>
                                            </div>
                                        </div>

                                        <div className="mt-3 grid grid-cols-2 gap-2">
                                            <button
                                                type="button"
                                                className="rounded-xl border border-white/10 bg-white/10 hover:bg-white/15 px-3 py-2 text-sm text-white font-semibold"
                                                onClick={joinLobby}
                                                title="Подключиться к каналу"
                                            >
                                                Войти
                                            </button>
                                            <button
                                                type="button"
                                                className="rounded-xl border border-white/10 bg-white/5 hover:bg-white/10 px-3 py-2 text-sm text-white/90"
                                                onClick={joinLobbyMuted}
                                                title="Подключиться без микрофона"
                                            >
                                                Войти без микрофона
                                            </button>
                                        </div>

                                        <div className="mt-2 text-[11px] text-white/50">Позывной откликается на звук участника.</div>
                                    </div>
                                )}

                {/* Политика/шифрование */}
                <div className="flex flex-wrap gap-2 text-xs">
                  <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/30 bg-emerald-500/15 px-2.5 py-1 text-emerald-200">
                    Политика · E2E
                  </span>
                  <span className="inline-flex items-center gap-1 rounded-full border border-white/10 bg-white/5 px-2.5 py-1 text-white/80">
                    {esmText}
                  </span>
                  <span className="inline-flex items-center gap-1 rounded-full border border-white/10 bg-white/5 px-2.5 py-1 text-white/70">
                    {rtcText}
                  </span>
                </div>

                {Boolean(call.participants?.length) && (
                  <section aria-label="Эфир">
                    <h3 className="mb-2 text-sm font-semibold">Эфир</h3>
                    <ul className="air-stage air-call-stage" aria-label="Участники эфира">
                      {call.participants?.map(person =>
                        <AirTile key={person.id}
                          person={person.id === "me" && micMuted ? { ...person, muted: true } : person}
                          enabled={phase === "open"} />
                      )}
                    </ul>
                  </section>
                )}

                {/* Кнопки управления */}
                <div className="grid grid-cols-4 gap-2">
                  <button
                    type="button"
                    className={[
                      "rounded-xl px-3 py-2 text-sm border transition",
                      micMuted
                        ? "border-red-500/30 bg-red-500/15 text-red-200"
                        : "border-white/10 bg-white/5 text-white/90 hover:bg-white/10",
                    ].join(" ")}
                    onClick={() => setLocalMute(!micMuted)}
                    title={micMuted ? "Включить микрофон" : "Выключить микрофон"}
                  >
                    {micMuted ? "🔇" : "🎙️"}
                  </button>

                  <button
                    type="button"
                    disabled={call.kind !== "video"}
                    className={[
                      "rounded-xl px-3 py-2 text-sm border transition",
                      call.kind !== "video"
                        ? "border-white/10 bg-white/5 text-white/30 cursor-not-allowed"
                        : camOn
                        ? "border-white/10 bg-white/10 text-white"
                        : "border-white/10 bg-white/5 text-white/90 hover:bg-white/10",
                    ].join(" ")}
                    onClick={() => setCamOn((v) => !v)}
                    title={
                      call.kind !== "video"
                        ? "Камера доступна только в видео-звонке"
                        : camOn
                        ? "Выключить камеру"
                        : "Включить камеру"
                    }
                  >
                    {camOn ? "📷" : "🚫📷"}
                  </button>

                  <button
                    type="button"
                    className={[
                      "rounded-xl px-3 py-2 text-sm border transition",
                      speakerOn
                        ? "border-white/10 bg-white/5 text-white/90 hover:bg-white/10"
                        : "border-amber-500/30 bg-amber-500/15 text-amber-200",
                    ].join(" ")}
                    onClick={() => setSpeakerOn((v) => !v)}
                    title={speakerOn ? "Отключить вывод" : "Включить вывод"}
                  >
                    {speakerOn ? "🔊" : "🔈"}
                  </button>

                  <button
                    type="button"
                    className="rounded-xl px-3 py-2 text-sm border border-red-500/30 bg-red-600 hover:bg-red-500 text-white font-semibold transition"
                    onClick={onEnd}
                    title="Завершить"
                  >
                    ⛔
                                  </button>
                              </div>
                              {/* Звук/шумоподавление (мок) */}
                              <AudioTuning profile={profile} cfg={audio} patch={patchAudio} reset={resetAudio} />
                              <details className="rounded-xl border border-white/10 bg-white/5 p-3">
                                  <summary className="cursor-pointer text-sm text-white/80">Детали соединения</summary>
                                  <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-white/60">
                    <li>Сессия: {esmText}</li>
                    <li>{rtcText}</li>
                    <li>
                      ICE: {call.policy.rtc.iceTransportPolicy === "relay" ? "relay-only" : "all"}
                      {call.policy.rtc.requireTurnAllowList ? " (TURN allow-list required)" : ""}
                    </li>
                    <li>STUN: {call.policy.rtc.allowStun ? "allowed" : "blocked"}</li>
                    <li>MVP: реальные WebRTC/WebTransport пайплайны подключим позже.</li>
                  </ul>
                </details>
              </div>
            )}
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  );
}
