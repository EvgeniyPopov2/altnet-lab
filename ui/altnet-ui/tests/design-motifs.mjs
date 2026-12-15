import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import path from "node:path";
import { parseArgs } from "node:util";
import { chromium } from "playwright";

const { values } = parseArgs({ options: {
  url: { type: "string", default: "http://127.0.0.1:5174" },
  screenshots: { type: "string" },
} });
const base = new URL("/design/", values.url);
const browser = await chromium.launch(process.env.DESIGN_BROWSER ? { executablePath: process.env.DESIGN_BROWSER } : {});
if (values.screenshots) await mkdir(values.screenshots, { recursive: true });
try {
  for (const variant of ["signal", "folio"]) {
    for (const width of [1440, 390, 320]) {
      const height = width === 1440 ? 900 : width === 390 ? 844 : 568;
      const authorViews = new Map();
      const marks = new Set();
      for (const motif of ["fold", "callsign", "air"]) {
        const context = await browser.newContext({ viewport: { width, height }, screen: { width, height },
          hasTouch: width < 700, reducedMotion: "reduce" });
        try {
          const page = await context.newPage();
          const errors = [];
          page.on("pageerror", error => errors.push(error.message));
          const button = name => page.getByRole("button", { name, exact: true });
          async function shot(name, target = page) {
            if (!values.screenshots || width === 320) return;
            await target.screenshot({ animations: "disabled", path: path.join(values.screenshots, [variant, motif, width, name].join("-") + ".png") });
          }
          await page.goto(base.href + "?view=" + variant + "&motif=" + motif + "#chat");
          await page.locator(`.dw[data-variant="${variant}"][data-motif="${motif}"]`).waitFor();
          if (width < 700) {
            await button("Ещё").click();
            await button("Оформление и полный экран").click();
          }
          await button("На весь экран").click();
          await page.waitForFunction(() => document.fullscreenElement === document.documentElement);
          await page.evaluate(() => document.fonts.ready);
          const headingMark = page.locator(".dc-thread-head > .bm-mark");
          const room = await headingMark.getAttribute("data-room");
          assert.ok(room);
          marks.add(await headingMark.innerHTML());
          await shot("chat");
          await shot("heading", page.locator(".dc-thread-head"));
          if (width === 1440) await shot("list", page.locator(".dc-room[aria-current=true]"));
          await button("Открыть сайт «Атлас эфира» в браузере").click();
          const back = button(width < 700 ? "Вернуться в общение" : "К общению");
          assert.equal(await back.locator(".bm-mark").getAttribute("data-room"), room);
          await shot("return", back);
          await page.locator(".db-atlas .db-chart canvas").waitFor();
          const viewport = page.locator(".db-viewport");
          // Снимок видимой области не захватывает неподвижную панель браузера поверх длинной статьи.
          for (const edge of ["top", "bottom"]) {
            await viewport.evaluate((el, edge) => { el.scrollTop = edge === "top" ? 0 : el.scrollHeight; }, edge);
            await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
            const pixels = await viewport.screenshot({ animations: "disabled" });
            if (authorViews.has(edge)) assert.ok(pixels.equals(authorViews.get(edge)), "Стиль изменил область чтения: " + edge);
            else authorViews.set(edge, pixels);
          }
          await button("Новая вкладка").click();
          await page.locator(".bm-browser-art").waitFor();
          await shot("browser");
          await shot("art", page.locator(".bm-browser-art"));
          await back.click();
          assert.equal(await headingMark.getAttribute("data-room"), room);
          assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
          assert.deepEqual(errors, []);
        } finally { await context.close(); }
      }
      assert.equal(marks.size, 3, "У трёх вариантов должны различаться силуэты эмблемы");
      console.log(variant, width, "— три стиля, возврат и страница автора проверены");
    }
  }
} finally { await browser.close(); }
