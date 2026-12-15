import { describe, expect, it } from "vitest";

import { computeRtcPolicy } from "./rtc";
import type { EffectiveSessionMode } from "./types";

describe("computeRtcPolicy", () => {
  it("anon family has no supported call transport", () => {
    const anonEsm: EffectiveSessionMode = {
      family: "anon",
      compat: false,
      commonPath: true,
      reason: "test",
    };

    const anonRtc = computeRtcPolicy(anonEsm);
    expect(anonRtc.transport).toBe("unavailable");
  });

  it("fast family uses only the mesh endpoint", () => {
    const fastEsm: EffectiveSessionMode = {
      family: "fast",
      compat: false,
      commonPath: true,
      reason: "test",
    };

    const fastRtc = computeRtcPolicy(fastEsm);
    expect(fastRtc.transport).toBe("yggdrasil");
  });
});
