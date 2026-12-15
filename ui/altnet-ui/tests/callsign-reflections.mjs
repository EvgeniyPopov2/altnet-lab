import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import path from "node:path";
import { chromium } from "playwright";
import { createServer } from "vite";

const out = process.argv[2];
if (out) await mkdir(out, { recursive: true });
const server = await createServer({ server: { host: "127.0.0.1", port: 0 }, logLevel: "error" });
await server.listen();
let browser;
try {
  browser = await chromium.launch(process.env.DESIGN_BROWSER ? { executablePath: process.env.DESIGN_BROWSER } : {});
  const url = `http://127.0.0.1:${server.httpServer.address().port}/admin#section/explore`;
  for (const [width, height] of [[1440, 900], [390, 844]]) {
    for (const theme of ["pulse", "folio"]) {
      const page = await browser.newPage({ viewport: { width, height }, hasTouch: width === 390 });
      await page.addInitScript(theme => localStorage.setItem("altnet.appearance.v1", theme), theme);
      await page.goto(url);
      const marks = page.locator(".an-directory .bm-mark");
      await marks.first().waitFor();
      await page.evaluate(() => document.fonts.ready);
      assert.equal(await page.locator("html").getAttribute("data-appearance"), theme);
      const finishes = await marks.evaluateAll(nodes => nodes.map(n => n.dataset.finish));
      assert.deepEqual([...new Set(finishes)].sort(), ["prism", "spark", "sweep"]);
      assert.equal(await page.locator(".an-brand-switch img").evaluate(async img => {
        await img.decode(); return img.naturalWidth;
      }), 256);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      const closeTips = page.getByRole("button", { name: "Закрыть все", exact: true });
      if (await closeTips.isVisible()) await closeTips.click();
      if (out) await page.screenshot({ path: path.join(out, `catalog-${theme}-${width}.png`), animations: "disabled" });

      if (width === 1440 && theme === "pulse") {
        const cards = page.locator(".an-directory article");
        for (let i = 0; i < 3; i++) {
          const card = cards.nth(i);
          await card.hover();
          const signature = await card.locator(".bm-reflection").evaluate(el => {
            const motion = el.getAnimations().find(a => a.effect.getTiming().duration === 850);
            if (!motion) return null;
            motion.pause();
            motion.currentTime = 330;
            return { name: motion.animationName, light: Number(getComputedStyle(el).opacity) };
          });
          assert.equal(signature?.name, "bm-" + finishes[i]);
          assert.ok(signature.light > 0.5);
        }
        if (out) {
          const frames = path.join(out, "frames");
          await mkdir(frames, { recursive: true });
          // Re-enter the category so all marks replay their real entry transitions together.
          await page.getByRole("button", { name: "Музыка", exact: true }).click();
          await page.getByRole("button", { name: "Все", exact: true }).click();
          const firstThree = page.locator(".an-directory article:nth-child(-n+3) header");
          const bounds = await firstThree.evaluateAll(nodes => {
            const rects = nodes.map(n => n.getBoundingClientRect());
            const x = Math.floor(Math.min(...rects.map(r => r.left))) - 8;
            const y = Math.floor(Math.min(...rects.map(r => r.top))) - 8;
            return { x, y, width: Math.ceil(Math.max(...rects.map(r => r.right))) - x + 8,
              height: Math.ceil(Math.max(...rects.map(r => r.bottom))) - y + 8 };
          });
          const timeline = await page.evaluateHandle(() => Array.from(document.querySelectorAll(".an-directory article:nth-child(-n+3) header"), header => {
            const motion = header.querySelector(".bm-reflection").getAnimations()[0];
            motion.pause();
            return motion;
          }));
          for (let frame = 0; frame <= 20; frame++) {
            await timeline.evaluate((motions, time) => motions.forEach(motion => { motion.currentTime = time; }), frame * 70);
            await page.screenshot({ clip: bounds, path: path.join(frames, frame.toString().padStart(2, "0") + ".png") });
          }
          await timeline.dispose();
        }
      }
      await page.emulateMedia({ reducedMotion: "reduce" });
      await marks.first().hover();
      for (const el of await marks.all()) {
        assert.equal(await el.evaluate(mark => mark.getAnimations({ subtree: true }).length), 0);
      }
      await page.close();
    }
  }
  console.log("Catalog, airplane, all three reflection finishes and reduced motion passed in both themes at 390 and 1440 px.");
} finally {
  await browser?.close();
  await server.close();
}
