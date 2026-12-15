import { describe, expect, it } from "vitest";
import { measureSpeech, vadPctToRms } from "./speechMeter";

describe("измерение сигнала для Эфира", () => {
  const silence = new Uint8Array(64).fill(128);
  const tone = new Uint8Array([96, 160, 96, 160]);
  it("оставляет тишину тихой при запуске и вычисляет RMS по отсчётам", () => {
    expect(measureSpeech(silence, 0.1, 0, -Infinity)).toMatchObject({ rms: 0, level: 0, speaking: false });
    expect(measureSpeech(tone, 0.1, 20, -Infinity)).toMatchObject({ rms: 0.25, speaking: true, clipped: false });
  });
  it("сглаживает паузу между звуками и гасит знак после окончания", () => {
    const { lastVoice } = measureSpeech(tone, 0.1, 100, -Infinity);
    expect(measureSpeech(silence, 0.1, 240, lastVoice).speaking).toBe(true);
    expect(measureSpeech(silence, 0.1, 330, lastVoice).speaking).toBe(false);
  });
  it("учитывает выбранный порог и ограничивает индикатор при перегрузке", () => {
    const faint = new Uint8Array([124, 132]);
    expect(measureSpeech(faint, vadPctToRms(0), 10, -Infinity).speaking).toBe(true);
    expect(measureSpeech(faint, vadPctToRms(100), 10, -Infinity).speaking).toBe(false);
    expect(measureSpeech(new Uint8Array([0, 255]), 0.1, 10, -Infinity)).toMatchObject({ clipped: true, level: 1 });
  });
});
