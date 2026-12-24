import {register,community} from "./qa-accounts.mjs";
import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import path from "node:path";
import { parseArgs } from "node:util";
import { chromium, firefox, webkit } from "playwright";

const { values } = parseArgs({ options: {
  url: { type: "string", default: "http://127.0.0.1:5174" }, engine: { type: "string", default: "chromium" }, screenshots: { type: "string" },
} });
const base = new URL("/admin", values.url).href;
const browser = await { chromium, firefox, webkit }[values.engine].launch(values.engine === "chromium" && process.env.DESIGN_BROWSER ? { executablePath: process.env.DESIGN_BROWSER } : {});
try {
  if (values.screenshots) await mkdir(values.screenshots, { recursive: true });
  for (const width of [320, 390, 768, 1440]) {
    const context = await browser.newContext({ viewport: { width, height: width === 320 ? 568 : width === 390 ? 844 : 900 }, reducedMotion: "reduce", locale: "ru" });
    try {
      await context.addInitScript(origin => {
        if (window.top === window && location.origin === origin)
          localStorage.setItem("altnet.security.dismissed.v1", JSON.stringify(["intro/anon","intro/fast"]));
      }, new URL(base).origin);
      const page = await context.newPage();
      page.setDefaultTimeout(7500);
      const errors = [];
      page.on("pageerror", e => errors.push(e.message));
      const btn = name => page.getByRole("button", {name, exact:true});
      for (const [style,name] of [["pulse","Пульс"],["folio","Фолио"]]) {
        if(style==="pulse")await page.goto(base);
        else {
          await page.locator(".browser-return").click();
          await page.evaluate(()=>{location.hash="#section/feed";});
          await page.locator(".an-overview").waitFor();
        }
        await page.locator(".an-brand-switch").click();
        await page.getByRole("radio", {name, exact:true}).check();
        await btn("Готово").click();
        await page.locator('.altnet-client-layout[data-appearance="' + style + '"]').waitFor();
        await page.getByRole("heading", {name:"Ваши сообщества"}).waitFor();
        assert.ok(await page.locator(".an-overview").evaluate(n => n.scrollWidth <= n.clientWidth + 1));
        if (values.screenshots && [1440,390].includes(width)) {
          await page.evaluate(() => document.fonts.ready);
          await page.screenshot({path:path.join(values.screenshots,style + "-feed-" + width + ".png"), animations:"disabled"});
        }
        await page.evaluate(()=>{location.hash="#section/profile";});
        const entry=page.locator("[data-identity-state]");
        await entry.waitFor();
        if(await entry.getAttribute("data-identity-state")==="absent")await register(page);
        await page.evaluate(()=>{location.hash="#section/feed";});
        await btn("Открыть беседу Полярник").click();
        await page.locator("section[data-identity-contact]").waitFor();
        await page.keyboard.press("Control+k");
        const search = page.getByLabel("Поиск по разделам и беседам");
        await search.fill("Путешествия");await search.press("Enter");
        await page.locator("[data-communities]").waitFor();
        if(style==="pulse")await community(page);
        await page.keyboard.press("Control+k");
        await search.fill("Студия полярников");
        await search.press("Enter");
        await page.locator("[data-community-room]").waitFor();
        await page.evaluate(()=>{location.hash="#section/browser";});
        await page.getByRole("textbox",{name:"Адрес сайта"}).click();
        assert.ok(await page.getByRole("textbox",{name:"Адрес сайта"}).evaluate(node => document.activeElement === node));
        await page.evaluate(() => {
          localStorage.setItem("altnet.sites.published.index.v1", JSON.stringify([{slug:"colors",title:"Киноварь",createdAt:1,updatedAt:1}]));
          localStorage.setItem("altnet.sites.published.site.v1:colors", "<h1 style='color:#995533'>Киноварь</h1>");
        });

        const address = page.getByRole("textbox",{name:"Адрес сайта"});
        await address.fill("alt://site/colors"); await address.press("Enter");
        const heading = page.frameLocator("iframe").getByRole("heading",{name:"Киноварь"});
        await heading.waitFor();
        assert.equal(await heading.evaluate(el => getComputedStyle(el).color), "rgb(153, 85, 51)");
        assert.deepEqual(errors,[]);
      }
      console.log(values.engine,width,"— темы, оболочка, беседа, быстрый переход, каталог и авторская страница");
    } finally { await context.close(); }
  }
} finally { await browser.close(); }
