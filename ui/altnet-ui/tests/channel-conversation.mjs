import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import path from "node:path";
import { parseArgs } from "node:util";
import { chromium, firefox, webkit } from "playwright";

const { values } = parseArgs({ options: { url:{type:"string", default:"http://127.0.0.1:5174"}, engine:{type:"string", default:"chromium"}, screenshots:{type:"string"} } });
const engines = { chromium, firefox, webkit };
assert.ok(Object.hasOwn(engines,values.engine));
const browser = await engines[values.engine].launch(values.engine === "chromium" && process.env.DESIGN_BROWSER
  ? { executablePath:process.env.DESIGN_BROWSER } : {});
const url = new URL("/admin", values.url);
try {
  if (values.screenshots) await mkdir(values.screenshots, { recursive:true });
  for (const [width,height] of [[320,568],[390,844],[768,1024],[1440,900]]) for (const theme of ["pulse","folio"]) {
    const context = await browser.newContext({viewport:{width,height}, screen:{width,height}, reducedMotion:"reduce", locale:"ru"});
    try {
      await context.addInitScript(({origin,theme}) => {
        if (window.top === window && location.origin === origin) {
          localStorage.setItem("altnet.security.dismissed.v1",JSON.stringify(["intro/anon","intro/fast"]));
          localStorage.setItem("altnet.appearance.v1", theme);
        }
      }, {origin:url.origin,theme});
      const page = await context.newPage();
      const errors = [];
      page.on("pageerror", e => errors.push(e.message));
      const btn = (name, root=page) => root.getByRole("button",{name,exact:true});
      async function choose(name) {
        const toggle = btn("Каналы сервера");
        if (await toggle.isVisible()) await toggle.click();
        await page.locator("#altnet-server-channels").getByRole("button",{name:new RegExp("\\b" + name + "\\b")}).click();
      }
      await page.goto(url.href);
      await btn("Открыть сервер AltNet Dev").click();
      await page.locator(".altnet-server").waitFor();
      await choose("general");
      const history = page.getByRole("region",{name:"Переписка канала #general"});
      const draft = page.getByRole("textbox",{name:"Текст сообщения в канале"});
      const art = btn("Просмотреть изображение Знак AltNet.png", history);
      await art.waitFor();
      await history.getByRole("blockquote",{name:"Цитата"}).waitFor();
      if (values.screenshots && ((width === 390 && theme === "pulse") || (width === 1440 && theme === "folio"))) {
        await page.evaluate(async () => { await document.fonts.ready; await Promise.all([...document.images].map(img => img.decode().catch(() => undefined))); });
        await page.screenshot({path:path.join(values.screenshots, "channel-" + width + ".png"), animations:"disabled"});
      }
      assert.ok(await history.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
      await art.click();
      const preview = page.getByRole("dialog",{name:"Знак AltNet.png"});
      await preview.waitFor();
      assert.ok(await preview.locator("img").evaluate(el => el.naturalWidth > 0));
      await page.keyboard.press("Escape");
      await preview.waitFor({state:"hidden"});
      const attached = history.getByRole("link", {name:"Скачать Знак AltNet.png"});
      const actualCid = await attached.evaluate(async el => {
        const data = await (await fetch(el.href)).arrayBuffer();
        const digest = await crypto.subtle.digest("SHA-256",data);
        return "cidv1-sha256-" + Array.from(new Uint8Array(digest), x => x.toString(16).padStart(2,"0")).join("");
      });
      assert.ok((await btn("Скопировать CID файла Знак AltNet.png",history).getAttribute("title")).endsWith(actualCid.slice(-6)));
      await history.locator("button.cv-reply").click();
      assert.match(await page.evaluate(() => document.activeElement.textContent),/Какой знак берём/);
      await btn("Ответить — Майя",history).click();
      await draft.fill("Вернусь к этому знаку.");
      await btn("Цитировать — Майя",history).click();
      const value = await draft.inputValue();
      assert.ok(value.includes("\n> Какой знак берём"));
      await choose("announcements");
      assert.equal(await draft.inputValue(),"");
      assert.equal(await page.locator(".cc-reply-draft").count(),0);
      await choose("general");
      assert.equal(await draft.inputValue(),value);
      await page.locator(".cc-reply-draft").waitFor();
      await btn("Отменить ответ").click();
      assert.equal(await draft.inputValue(),value);
      const count = await history.locator("article").count();
      await btn("Отправить").click();
      const warning=page.getByText("Отправка заблокирована",{exact:true});
      await warning.waitFor({state:"attached"});
      const collapsed=page.locator('.security-coach-toggle[aria-expanded="false"]');
      if(await collapsed.isVisible())await collapsed.click();
      await warning.waitFor();
      assert.equal(await history.locator("article").count(),count);
      assert.equal(await draft.inputValue(),value);
      if (width === 1440) {
        await page.goto(new URL("#section/servers/altdev/gen", url).href);
        await page.reload();
        await art.waitFor();
        await page.goto(new URL("#section/servers/altdev/ops", url).href);
        await page.reload();
        await page.getByRole("region",{name:"Переписка канала #announcements"}).waitFor();
        assert.equal(await page.getByRole("region",{name:"Переписка канала #ops"}).count(),0);
        await choose("general");
        await page.getByText("Моки (для разработки)",{exact:true}).click();
        await page.getByRole("combobox",{name:/Моя роль/}).selectOption("guest");
        await page.getByRole("region",{name:"Переписка канала #announcements"}).waitFor();
        assert.equal(await history.count(),0);
        await choose("ops");
        await page.getByText("Нет доступа к каналу",{exact:true}).waitFor();
        assert.equal(await page.getByRole("region",{name:"Переписка канала #ops"}).count(),0);
      }
      assert.deepEqual(errors,[]);
      console.log(values.engine,theme,width,"— ответ, переход к источнику, цитата, вложение, черновик и блокировка отправки");
    } finally { await context.close(); }
  }
} finally { await browser.close(); }
