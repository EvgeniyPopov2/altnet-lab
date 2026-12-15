import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import path from "node:path";
import { parseArgs } from "node:util";
import { chromium, firefox, webkit } from "playwright";

const { values } = parseArgs({ options: {
  url: { type: "string", default: "http://127.0.0.1:5174" }, engine: { type: "string", default: "chromium" },
  screenshots: { type: "string" },
} });
const browser = await { chromium, firefox, webkit }[values.engine].launch(
  values.engine === "chromium" && process.env.DESIGN_BROWSER ? { executablePath: process.env.DESIGN_BROWSER } : {}
);
try {
  if (values.screenshots) await mkdir(values.screenshots, { recursive: true });
  for (const variant of ["signal", "folio"]) {
    const context = await browser.newContext({ viewport: { width: 390, height: 680 }, reducedMotion: "reduce", locale: "ru" });
    try {
      const page = await context.newPage();
      const button = name => page.getByRole("button", { name, exact: true });
      const pane = page.locator(".db-viewport");
      const folded = button("Загнуть уголок");
      const shelf = page.getByRole("region", { name: "Загнутые уголки" });
      await page.goto(new URL("/design/?motif=altnet&view=" + variant + "#browser", values.url).href);
      await page.locator('.bm-browser-art[data-cover="fold"]').waitFor();
      await page.locator('.db-origin .bm-mark[data-room="air"]').waitFor({ state: "attached" });
      await page.getByRole("button", { name: /Короткие волны.*Выпуск/ }).click();
      await page.getByRole("heading", { name: "Между станциями" }).waitFor();
      await page.evaluate(() => document.fonts.ready);
      const y = await pane.evaluate(el => {
        el.scrollTop = Math.floor((el.scrollHeight - el.clientHeight) * 0.73);
        return el.scrollTop;
      });
      assert.ok(y > 20, "На узком экране журнал должен прокручиваться");
      await folded.click();
      assert.equal(await folded.getAttribute("aria-pressed"), "true");
      await pane.evaluate(el => { el.scrollTop = 0; });
      await button("Новая вкладка").click();
      await shelf.waitFor();
      if (values.screenshots) await page.screenshot({ path: path.join(values.screenshots, variant + "-reading-fold.png"), animations: "disabled" });
      await shelf.getByRole("button", { name: /^Короткие волны/ }).click();
      await page.waitForFunction(y => Math.abs(document.querySelector(".db-viewport").scrollTop - y) <= 2, y);
      await button("Новая вкладка").click();
      await page.reload();
      await shelf.waitFor();
      const second = await context.newPage();
      await second.goto(new URL("/design/?motif=altnet&view=" + variant + "#browser", values.url).href);
      const otherShelf = second.getByRole("region", { name: "Загнутые уголки" });
      await otherShelf.waitFor();
      // Меняем ширину, чтобы текст переверстался, и проверяем результат по положению внутри раздела.
      await page.setViewportSize({ width: 320, height: 568 });
      await shelf.getByRole("button", { name: /^Короткие волны/ }).click();
      await folded.waitFor();
      const restored = await pane.evaluate(el => {
        const [point, fraction] = localStorage.getItem("altnet.designReview.readingFold.v1.1").split("/");
        const anchors = [{ point: "start", y: 0 }, ...Array.from(el.querySelectorAll("[data-reading-point]"), node => ({
          point: node.dataset.readingPoint, y: node.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop,
        }))].sort((a, b) => a.y - b.y);
        const i = anchors.findIndex(a => a.point === point);
        const next = anchors[i + 1]?.y ?? el.scrollHeight;
        const expected = Math.min(el.scrollHeight - el.clientHeight, anchors[i].y + (next - anchors[i].y) * fraction / 1000);
        return { y: el.scrollTop, expected };
      });
      assert.ok(Math.abs(restored.y - restored.expected) <= 2, JSON.stringify(restored));
      await button("Новая вкладка").click();
      await shelf.getByRole("button", {name:"Убрать уголок — Короткие волны"}).click();
      assert.equal(await shelf.count(), 0);
      await otherShelf.waitFor({ state: "detached" });
      await second.close();
      await page.reload();
      await button("Ввести адрес").waitFor();
      assert.equal(await shelf.count(), 0);
      console.log(variant + " — отметка, возврат после прокрутки, восстановление после перезапуска и смены ширины, удаление");
    } finally { await context.close(); }
  }
} finally { await browser.close(); }
