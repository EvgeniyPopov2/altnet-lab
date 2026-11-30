// Один порог для настроек микрофона и индикаторов участников.
export function vadPctToRms(pct: number): number {
  return 0.005 * Math.pow(40, Math.max(0, Math.min(100, pct)) / 100);
}

export const meterIntervalMs = 80;
const releaseMs = 200;

export function measureSpeech(samples: Uint8Array, threshold: number, now: number, lastVoice: number) {
  let sum = 0;
  let clipped = false;
  for (const sample of samples) {
    const value = (sample - 128) / 128;
    sum += value * value;
    if (Math.abs(value) > 0.98) clipped = true;
  }
  const rms = samples.length ? Math.sqrt(sum / samples.length) : 0;
  if (rms >= threshold) lastVoice = now;
  return { rms, level: Math.min(1, rms * 3.2), clipped, lastVoice, speaking: now - lastVoice < releaseMs };
}
