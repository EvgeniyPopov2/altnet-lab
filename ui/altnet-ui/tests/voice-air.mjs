import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import path from "node:path";
import { parseArgs } from "node:util";
import { chromium, firefox, webkit } from "playwright";

const { values } = parseArgs({ options: {
  url: { type: "string", default: "http://127.0.0.1:5174" },
  engine: { type: "string", default: "chromium" },
  screenshots: { type: "string" },
} });
const browser = await ({ chromium, firefox, webkit }[values.engine]).launch(
  values.engine === "chromium" && process.env.DESIGN_BROWSER ? { executablePath: process.env.DESIGN_BROWSER } : {}
);
const button = (scope, name) => scope.getByRole("button", { name, exact: true });
if (values.screenshots) await mkdir(values.screenshots, { recursive: true });

// A real MediaStream made from an oscillator. No physical device or audio output is used.
function installInput({ appearance, ptt }) {
  localStorage.setItem("altnet.security.dismissed.v1", JSON.stringify(["intro/anon", "intro/fast"]));
  localStorage.setItem("altnet.appearance.v1", appearance);
  if (ptt) for (const profile of ["anon", "fast"]) {
    localStorage.setItem("altnet.settings.voiceVideo.v1." + profile, JSON.stringify({ inputMode: "ptt", pttHotkey: "V" }));
  }
  const fixture = window.airFixture = { requests: 0, deny: false };
  if (!navigator.mediaDevices) Object.defineProperty(navigator, "mediaDevices", { value: {} });
  Object.defineProperty(navigator.mediaDevices, "getUserMedia", { value: async constraints => {
    fixture.requests++;
    if (fixture.deny) throw new DOMException("Доступ запрещён", "NotAllowedError");
    if (constraints.video) throw new Error("Запрошена камера");
    const ctx = new AudioContext();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    const sink = ctx.createMediaStreamDestination();
    gain.gain.value = .5;
    osc.connect(gain).connect(sink);
    osc.start();
    await ctx.resume();
    Object.assign(fixture, { ctx, gain, track: sink.stream.getAudioTracks()[0] });
    return sink.stream;
  } });
}

try {
  for (const [width, height] of [[320, 568], [390, 844], [768, 1024], [1440, 900]]) {
    const ptt = width === 768;
    const context = await browser.newContext({ viewport: { width, height }, screen: { width, height },
      hasTouch: width < 700, locale: "ru-RU", reducedMotion: "reduce" });
    try {
      await context.addInitScript(installInput, { appearance: width >= 768 ? "folio" : "pulse", ptt });
      const page = await context.newPage();
      page.setDefaultTimeout(9000);
      const errors = [];
      page.on("pageerror", err => errors.push(err.message));
      await page.goto(new URL("/admin", values.url).href);
      await button(page, "Серверы").click();
      await page.locator(".altnet-sidebar").getByRole("button", { name: /^War Thunder/ }).click();
      const voice = page.getByTitle("Голосовой (мок)", { exact: true });
      await voice.waitFor({ state: "attached" });
      if (!await voice.isVisible()) await button(page, "Каналы сервера").click();
      await voice.click();
      const entry = page.getByRole("region", { name: "Эфир голосовой комнаты" });
      const example = button(entry, "Пример разговора");
      await example.click();
      const room = page.getByRole("dialog", { name: "Эфир", exact: true });
      await room.waitFor();
      const speaker = id => room.locator('[data-person="' + id + '"][data-speaking="true"]');
      const speaking = room.locator('[data-speaking="true"]');
      const silent = async () => { await speaking.waitFor({ state: "hidden" }); };
      await speaker("alice").waitFor();
      assert.equal(await room.getByRole("status").innerText(), "Говорит Алиса");
      assert.equal(await room.locator(".air-waves path").first().evaluate(el => getComputedStyle(el).animationName), "none");
      assert.ok(await button(room, "Говорит Борис").isDisabled());
      assert.ok(await room.evaluate(el => el.scrollWidth <= el.clientWidth + 1), "Горизонтальный скролл в Эфире");
      const bounds = await room.boundingBox();
      assert.ok(bounds && bounds.x >= -1 && bounds.y >= -1 && bounds.x + bounds.width <= width + 1 && bounds.y + bounds.height <= height + 1);
      await page.evaluate(() => document.fonts.ready);
      if (values.screenshots && [390, 1440].includes(width)) {
        await page.screenshot({ animations: "disabled", path: path.join(values.screenshots, "voice-" + width + ".png") });
      }
      await button(room, "Говорит Модератор").click();
      await speaker("mod").waitFor();
      assert.equal(await speaking.count(), 1);
      await button(room, "Тишина").click();
      await silent();
      assert.equal(await room.getByRole("status").innerText(), "Все молчат");
      await page.keyboard.press("Escape");
      await room.waitFor({ state: "hidden" });
      assert.ok(await example.evaluate(el => el === document.activeElement));
      assert.equal(await page.evaluate(() => window.airFixture.requests), 0);
      await button(entry, "Мой микрофон").click();
      const start = button(room, "Проверить микрофон");
      await start.waitFor();
      assert.equal(await page.evaluate(() => window.airFixture.requests), 0);
      await start.click();
      if (!await page.evaluate(() => Boolean(window.AudioContext || window.webkitAudioContext))) {
        await room.getByText("Этот браузер не поддерживает измерение уровня звука.", { exact: true }).waitFor();
        assert.equal(await page.evaluate(() => window.airFixture.requests), 0);
        await button(room, "Пример").click();
        await speaker("alice").waitFor();
        assert.deepEqual(errors, []);
        console.log(values.engine, width, "— проверены пример и сообщение об отсутствии Web Audio");
        continue;
      }
      if (ptt) {
        await room.getByRole("status").getByText("Тишина", { exact: true }).waitFor();
        await page.keyboard.down("v");
      }
      await speaker("me").waitFor();
      assert.equal(await room.getByRole("status").innerText(), "Вы говорите");
      if (values.screenshots && width === 390) {
        await page.screenshot({ animations: "disabled", path: path.join(values.screenshots, "voice-mic-390.png") });
      }
      if (ptt) await page.keyboard.up("v");
      else await page.evaluate(() => { window.airFixture.gain.gain.value = 0; });
      await silent();
      await button(room, "Пример").click();
      await page.waitForFunction(() => window.airFixture.track.readyState === "ended");
      await page.evaluate(() => window.airFixture.ctx.close());
      await button(room, "Микрофон").click();
      await page.evaluate(() => { window.airFixture.deny = true; });
      await start.click();
      await room.getByRole("status").getByText("Проверка недоступна", { exact: true }).waitFor();
      await silent();
      await button(room, "Остановить проверку").click();
      await page.evaluate(() => { window.airFixture.deny = false; });
      await start.click();
      await page.waitForFunction(() => window.airFixture.track?.readyState === "live");
      if (width === 320) {
        await page.evaluate(() => {
          localStorage.setItem("altnet.panic.v1", "1");
          window.dispatchEvent(new CustomEvent("altnet:panic", { detail: { enabled: true } }));
        });
      } else await page.keyboard.press("Escape");
      await room.waitFor({ state: "hidden" });
      if (width === 320) assert.ok(await button(entry, "Мой микрофон").isDisabled());
      await page.waitForFunction(() => window.airFixture.track.readyState === "ended");
      await page.evaluate(() => window.airFixture.ctx.close());
      assert.deepEqual(errors, []);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
      console.log(values.engine, width, "— Эфир, микрофон, остановка и отказ проверены");
    } finally { await context.close(); }
  }
} finally { await browser.close(); }
