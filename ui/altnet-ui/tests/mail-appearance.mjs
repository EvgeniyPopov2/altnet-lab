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
const engines = { chromium, firefox, webkit };
assert.ok(Object.hasOwn(engines, values.engine));
const browser = await engines[values.engine].launch(values.engine === "chromium" && process.env.DESIGN_BROWSER
  ? { executablePath: process.env.DESIGN_BROWSER } : {});
if (values.screenshots) await mkdir(values.screenshots, { recursive: true });
try {
  for (const [width, height] of [[320, 568], [390, 844], [768, 1024], [1440, 900]]) {
    const ctx = await browser.newContext({ viewport: { width, height }, locale: "ru-RU", reducedMotion: "reduce" });
    try {
      const origin=new URL(values.url).origin;
      assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/);
      await ctx.route("**/*",route=>new URL(route.request().url()).origin===origin?route.continue():route.abort());
      const page=await ctx.newPage(),errors=[];
      page.setDefaultTimeout(12000);
      page.on("pageerror",e=>errors.push(e.message));
      await page.goto(origin+"/admin#section/profile");
      await page.locator("[data-identity-state=absent]").waitFor();
      await page.evaluate(async()=>{
        const {accountService:a}=await import("/src/core/identity/accountService.ts");
        await a.register({name:"Ветер",callsign:"Ветер-1",fastName:"Лёд",fastCallsign:"Станция-5",deviceName:"Стенд",password:crypto.randomUUID()});
        location.hash="#section/mail";
      });
      const mail=page.getByRole("region",{name:"Почта AltNet",exact:true});
      const b=name=>mail.getByRole("button",{name,exact:true});
      await mail.waitFor();
      assert.equal(await mail.locator(".im-entry").count(),0);
      await b("Настройки почты").click();
      const prefs=page.locator(".im-prefs");
      assert.equal(await prefs.locator("nav button").count(),11);
      const choose=async i=>{
        const tab=prefs.locator("nav button").nth(i);
        const picker=prefs.getByLabel("Раздел настроек");
        if(await picker.isVisible())await picker.selectOption(String(i));
        else await tab.click();
        assert.equal(await tab.getAttribute("aria-current"),"true");
        assert.equal(await prefs.locator(".im-options h3").first().textContent(),await tab.textContent());
      };
      for(let i=0;i<11;i++)await choose(i);
      await choose(8);
      await prefs.locator(".im-themes [data-theme=forest]").click();
      await prefs.locator("footer .pm-primary").click();
      await mail.waitFor();
      assert.equal(await mail.getAttribute("data-theme"),"forest");
      await b("Написать").click();
      await mail.getByLabel("Тема",{exact:true}).fill("Письмо с маяка");
      await mail.getByLabel("Текст письма").fill("Вечерний сигнал");
      await mail.getByText("Черновик сохранён",{exact:true}).waitFor();
      assert.ok(await mail.evaluate(n=>n.scrollWidth<=n.clientWidth+1));
      await b("Закрыть письмо").click();
      await b("Написать").waitFor();
      const drafts=mail.locator("[data-folder=drafts]");
      if(!await drafts.isVisible())await b("Папки").click();
      await drafts.click();
      await mail.getByLabel("Поиск в папке").fill("здесь нет результатов");
      assert.equal(await mail.locator(".im-entry").count(),0);
      await b("Очистить поиск").click();
      await mail.locator(".pm-item",{hasText:"Письмо с маяка"}).click();
      assert.equal(await mail.getByLabel("Текст письма").inputValue(),"Вечерний сигнал");
      if(values.screenshots)await page.screenshot({path:path.join(values.screenshots,"mail-"+width+".png"),animations:"disabled"});
      await b("Закрыть письмо").click();
      await b("Написать").waitFor();
      assert(!await page.evaluate(()=>JSON.stringify(localStorage).includes("Вечерний сигнал")));
      await page.evaluate(()=>{location.hash="#section/profile";});
      await page.locator("[data-identity-state=unlocked]").waitFor();
      await page.evaluate(()=>{location.hash="#section/mail";});
      await mail.waitFor();
      assert.equal(await mail.getAttribute("data-theme"),"forest");
      assert.deepEqual(errors,[]);
      console.log(width,"11 вкладок, тема, автосохранение, поиск, открытие черновика OK");
    }finally{await ctx.close();}
  }
}finally{await browser.close();}
