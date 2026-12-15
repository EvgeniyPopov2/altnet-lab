import { describe, expect, it, vi } from "vitest";
import { nativeVoiceRoom } from "./nativeVoice";

const api = { status: vi.fn(), join: vi.fn(), leave: vi.fn(), mute: vi.fn() };
const workspace = "resource://altnet-workspace/index.html";
describe("native voice room", () => {
  it("accepts the fast voice channel in the installed workspace", () => {
    expect(nativeVoiceRoom(new URL(workspace), api, "fast", "altdev", "voice")).toBe(api);
    expect(api.join).not.toHaveBeenCalled();
    expect(nativeVoiceRoom(new URL(workspace), undefined, "fast", "altdev", "voice")).toBeUndefined();
  });
  it("does not make the call available in a web page, an anonymous profile or another room", () => {
    for (const url of ["http://127.0.0.1:5174/admin", "https://altnet-workspace/index.html",
      "resource://other/index.html", "resource://altnet-workspace/other.html"]) {
      expect(nativeVoiceRoom(new URL(url), api, "fast", "altdev", "voice")).toBeUndefined();
    }
    expect(nativeVoiceRoom(new URL(workspace), api, "anon", "altdev", "voice")).toBeUndefined();
    expect(nativeVoiceRoom(new URL(workspace), api, "fast", "wt", "voice")).toBeUndefined();
    expect(nativeVoiceRoom(new URL(workspace), api, "fast", "altdev", "gen")).toBeUndefined();
  });
});
