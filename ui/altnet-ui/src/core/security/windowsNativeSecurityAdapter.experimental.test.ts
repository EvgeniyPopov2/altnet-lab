import { afterEach, describe, expect, it, vi } from "vitest";
import { getPrivacyProfile, setPrivacyProfile } from "../settings/profile";
import { getPanicMode, setPanicMode } from "./panic";
import type { NativeSecurityBridge } from "./nativeSecurityState.experimental";
import { createWindowsNativeSecurityAdapter } from "./windowsNativeSecurityAdapter.experimental";

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return { promise, resolve };
}
function bridge(): NativeSecurityBridge {
  let revision = 3;
  return {
    read: async () => ({ profile: "anon", panic: false, revision, sessionLocked: false }),
    change: async (profile, panic) => ({ profile, panic, revision: ++revision, sessionLocked: true }),
    lock: async () => true,
  };
}
afterEach(() => vi.unstubAllGlobals());

describe("Неподключённый Windows адаптер интерфейса", () => {
  it("не подставляет профиль при отсутствии или ожидании native", async () => {
    const missing = createWindowsNativeSecurityAdapter();
    expect(missing.getSnapshot()).toEqual({ status: "loading" });
    expect(missing.canUse("anon")).toBe(false);
    expect(() => missing.setProfile("fast")).toThrow();
    await expect(missing.start()).rejects.toThrow();
    expect(missing.getSnapshot()).toEqual({ status: "error" });
    const result = deferred<unknown>();
    const client = createWindowsNativeSecurityAdapter({ ...bridge(), read: () => result.promise });
    const start = client.start();
    expect(client.canUse("fast")).toBe(false);
    result.resolve({ profile: "fast", panic: false, revision: 3, sessionLocked: false });
    await start;
    expect(client.getSnapshot()).toEqual({ status: "ready", profile: "fast", panic: false, sessionLocked: false });
  });

  it("при смене профиля сохраняет панику, до подтверждения всё закрыто", async () => {
    const change = deferred<unknown>();
    const native = bridge();
    native.read = async () => ({ profile: "anon", panic: true, revision: 3, sessionLocked: false });
    const invoke = vi.fn(() => change.promise);
    native.change = invoke;
    const client = createWindowsNativeSecurityAdapter(native);
    await client.start();
    const switching = client.setProfile("fast");
    expect(invoke).toHaveBeenCalledWith("fast", true, 3);
    expect(client.getSnapshot()).toEqual({ status: "pending" });
    expect(client.canUse("anon")).toBe(false);
    expect(client.canUse("fast")).toBe(false);
    expect(() => client.setPanic(false)).toThrow();
    change.resolve({ profile: "fast", panic: true, revision: 4, sessionLocked: true });
    await switching;
    expect(client.getSnapshot()).toEqual({ status: "ready", profile: "fast", panic: true, sessionLocked: true });
    expect(client.canUse("fast")).toBe(false);
  });

  it("при панике сохраняет профиль и отзывает ранее полученный guard", async () => {
    const client = createWindowsNativeSecurityAdapter(bridge());
    await client.start();
    const check = client.guard("anon");
    await client.setPanic(true);
    expect(client.getSnapshot()).toEqual({ status: "ready", profile: "anon", panic: true, sessionLocked: true });
    expect(() => check()).toThrow();
    expect(client.canUse("anon")).toBe(false);
  });

  it("ошибку native не преобразует в выбор профиля и прекращает уведомления после освобождения", async () => {
    const client = createWindowsNativeSecurityAdapter({ ...bridge(), lock: async () => false });
    const listener = vi.fn();
    client.subscribe(listener);
    await client.start();
    expect(() => client.release()).toThrow();
    await expect(client.lock()).rejects.toThrow();
    expect(client.getSnapshot()).toEqual({ status: "error" });
    expect(client.canUse("anon")).toBe(false);
    client.release();
  });

  it("не меняет старые настройки, установленные реальными profile.ts и panic.ts", async () => {
    const data = new Map<string, string>();
    const events = new EventTarget();
    const localStorage = {
      getItem: (key: string) => data.get(key) ?? null,
      setItem: (key: string, value: string) => { data.set(key, value); },
    };
    vi.stubGlobal("CustomEvent", class extends Event { detail: unknown; constructor(type: string, init: {detail: unknown}) { super(type); this.detail = init.detail; } });
    vi.stubGlobal("window", { localStorage, dispatchEvent: events.dispatchEvent.bind(events) });
    setPrivacyProfile("fast");
    setPanicMode(true);
    const saved = [...data.entries()];
    const client = createWindowsNativeSecurityAdapter(bridge());
    await client.start();
    await client.setPanic(true);
    await client.lock();
    expect([...data.entries()]).toEqual(saved);
    expect(getPrivacyProfile()).toBe("fast");
    expect(getPanicMode()).toBe(true);
    expect(client.getSnapshot()).toEqual({ status: "locked" });
  });
});
