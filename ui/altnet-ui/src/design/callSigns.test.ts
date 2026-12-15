import { describe, expect, it } from "vitest";
import { decodeCallSign, defaultCallSigns, isSignRoom, signPalettes, signShapes } from "./callSigns";

describe("локальные позывные", () => {
  it("разрешает любую пару из предложенных рисунков и палитр", () => {
    for (const glyph of Object.keys(signShapes)) for (const palette of Object.keys(signPalettes)) {
      expect(decodeCallSign(glyph + "/" + palette)).toEqual({ glyph, palette });
    }
  });
  const invalid = [null, "", "cascade", "bad/coral", "cascade/bad", "comet/coral/extra", "__proto__/coral", "comet/toString", "a".repeat(100)];
  it.each(invalid)("отбрасывает постороннюю запись %s", raw => { expect(decodeCallSign(raw)).toBeUndefined(); });
  it("сохраняет настройки только демонстрационных групп и каналов", () => {
    for (const room of Object.keys(defaultCallSigns)) expect(isSignRoom(room)).toBe(true);
    for (const item of ["unknown", "maya", "mail", "me", "constructor", "__proto__"]) expect(isSignRoom(item)).toBe(false);
  });
});
