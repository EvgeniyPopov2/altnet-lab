/**
 * Опытный адаптер управления для будущего Windows IPC; приложение его не
 * подключает. Он не подтверждает подлинность IPC и не является сетевым guard.
 * Привилегированный владелец обязан отзывать доступ, останавливать Tor и
 * проверять владельца и ревизию независимо от состояния этого интерфейса.
 */
import {
  createNativeSecurityState,
  type NativeProfile,
  type NativeSecurityBridge,
  type NativeSecurityState,
} from "./nativeSecurityState.experimental";

export type WindowsSecurityView =
  | Readonly<{ status: "loading" | "pending" | "locked" | "error" }>
  | Readonly<{ status: "ready"; profile: NativeProfile; panic: boolean; sessionLocked: boolean }>;

/** Не читает и не перезаписывает существующие настройки DOM. */
export function createWindowsNativeSecurityAdapter(bridge?: NativeSecurityBridge) {
  const native = createNativeSecurityState(bridge);
  let state: NativeSecurityState = native.getSnapshot();
  let view: WindowsSecurityView = Object.freeze({ status: "loading" });
  const subscribers = new Set<() => void>();

  const unsubscribe = native.subscribe(() => {
    state = native.getSnapshot();
    view = state.status === "ready"
      ? Object.freeze({ status: "ready", profile: state.snapshot.profile, panic: state.snapshot.panic, sessionLocked: state.snapshot.sessionLocked })
      : Object.freeze({ status: state.status });
    for (const subscriber of subscribers) {
      try { subscriber(); } catch { /* один подписчик не останавливает остальных */ }
    }
  });

  function ready() {
    if (state.status !== "ready") throw Error("Состояние безопасности недоступно");
    return state.snapshot;
  }

  return Object.freeze({
    getSnapshot: () => view,
    subscribe(callback: () => void) {
      subscribers.add(callback);
      return () => subscribers.delete(callback);
    },
    start: () => native.start(),
    // Учитываем сохранённую панику; при ожидании второй запрос запрещён.
    setProfile(profile: NativeProfile) {
      const { panic } = ready();
      return native.change(profile, panic);
    },
    setPanic(panic: boolean) {
      const { profile } = ready();
      return native.change(profile, panic);
    },
    /** Привязка pagehide/смены владельца и реальная остановка — на стороне native. */
    lock: () => native.lock(),
    /** Событие отзыва не выдаёт прав и не доказывает остановку сети. */
    invalidateOwner: () => native.invalidate(),
    canUse: (profile: NativeProfile) => native.canUse(profile),
    guard: (profile: NativeProfile) => native.guard(profile),
    /** Вызывать только после завершения блокировки; не является самой блокировкой. */
    release() {
      if (state.status !== "locked" && state.status !== "error") throw Error("Сначала заблокируйте окно");
      unsubscribe();
      subscribers.clear();
    },
  });
}
