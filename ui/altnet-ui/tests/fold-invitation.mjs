import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import path from "node:path";
import { parseArgs } from "node:util";
import { chromium, firefox, webkit } from "playwright";

const { values } = parseArgs({ options: {
  url: { type: "string", default: "http://127.0.0.1:5174" }, engine: { type: "string", default: "chromium" },
  screenshots: { type: "string" },
} });
const engines = { chromium, firefox, webkit };
assert.ok(Object.hasOwn(engines, values.engine));
const browser = await engines[values.engine].launch(values.engine === "chromium" && process.env.DESIGN_BROWSER
  ? { executablePath: process.env.DESIGN_BROWSER } : {});
if (values.screenshots) await mkdir(values.screenshots, { recursive: true });
try {
  for (const view of ["signal", "folio"]) for (const [width, height] of [[320, 568], [390, 844], [1440, 900]]) {
    const mobile = width < 700;
    const context = await browser.newContext({ viewport: { width, height }, screen: { width, height },
      hasTouch: mobile, reducedMotion: width === 320 ? "reduce" : "no-preference", locale: "ru-RU" });
    try {
      const page = await context.newPage();
      page.setDefaultTimeout(6000);
      const errors = [];
      page.on("pageerror", e => errors.push(e.message));
      await page.goto(new URL("/design/?view=" + view + "&motif=altnet#server", values.url).href);
      const button = name => page.getByRole("button", { name, exact: true });
      const capture = values.screenshots && ((view === "folio" && width === 1440) || (view === "signal" && width === 390));
      if (capture) {
        if (mobile) {
          await button("Ещё").click();
          await button("Оформление и полный экран").click();
        }
        await button("На весь экран").click();
        await page.waitForFunction(() => document.documentElement === document.fullscreenElement);
      }
      const rooms = page.locator(".dc-directory");
      if (mobile) await button("К списку каналов").click();
      assert.equal(await rooms.getByText("У причала", {exact:true}).count(), 0);
      assert.equal(await rooms.getByText("Карта маяков", {exact:true}).count(), 0);
      await button("Чаты").click();
      await page.getByRole("heading", {name:"Полевой эфир"}).waitFor();
      const draft = page.getByRole("textbox", {name:"Текст сообщения"});
      await draft.fill("Возьму приёмник с собой");
      const card = page.getByRole("article", {name:"Приглашение в сообщество «Северная частота»"});
      const summary = card.getByRole("button", {name:/Приглашение от Майи/});
      assert.equal(await summary.getAttribute("aria-expanded"), "false");
      await summary.focus();
      await summary.press("Enter");
      await button("Вступить").waitFor();
      assert.equal(await page.evaluate(() => localStorage.getItem("altnet.designReview.community.north.v1")), null);
      const channels = card.getByRole("list", {name:"Каналы сообщества"});
      assert.deepEqual(await channels.getByRole("listitem").allTextContents(), ["У причала", "Карта маяков"]);
      await summary.press("Space");
      assert.equal(await button("Вступить").count(), 0);
      await summary.press("Enter");
      if (capture) {
        await page.evaluate(() => document.fonts.ready);
        await summary.click();
        await summary.click();
        await card.evaluate(el => el.scrollIntoView({block:"center"}));
        await page.screenshot({animations:"disabled", path:path.join(values.screenshots, `invite-${width}.png`)});
        await card.screenshot({animations:"disabled", path:path.join(values.screenshots, `invite-card-${width}.png`)});
      }
      await button("Вступить").focus();
      await button("Вступить").press("Enter");
      await card.getByRole("status").getByText("Вы в сообществе").waitFor();
      const visit = button("Открыть «У причала»");
      await visit.press("Enter");
      const target = page.getByRole("heading", {name:"У причала", exact:true});
      await target.waitFor();
      assert.ok(await target.evaluate(el => document.activeElement === el));
      assert.equal(await draft.inputValue(), "");
      await draft.fill("Вижу новый канал");
      await button("К приглашению в «Полевом эфире»").click();
      await visit.waitFor();
      assert.ok(await visit.evaluate(el => document.activeElement === el));
      assert.equal(await draft.inputValue(), "Возьму приёмник с собой");
      await visit.click();
      await target.waitFor();
      if (mobile) await button("К списку каналов").click();
      await rooms.getByRole("button", {name:/Карта маяков/}).click();
      await page.getByRole("heading", {name:"Карта маяков", exact:true}).waitFor();
      assert.equal(await draft.inputValue(), "");
      await page.goto(new URL("/design/#server", values.url).href);
      await page.getByRole("heading", {name:"Карта маяков", exact:true}).waitFor();
      await button("К приглашению в «Полевом эфире»").click();
      await visit.waitFor();
      await page.goto(new URL("/design/?view=" + view + "&invite=north#chat", values.url).href);
      await page.waitForFunction(() => {
        const card = document.querySelector(".fi-card");
        const thread = document.querySelector(".dc-thread");
        if (!card || !thread || !card.querySelector('[aria-expanded="true"]')) return false;
        const box = card.getBoundingClientRect(), pane = thread.getBoundingClientRect();
        return box.top >= pane.top - 2 && box.bottom <= pane.bottom + 2;
      });
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      assert.deepEqual(errors, []);
      console.log(view, width, "— приглашение, вступление, оба канала и исходная беседа");
    } finally { await context.close(); }
  }
} finally { await browser.close(); }
