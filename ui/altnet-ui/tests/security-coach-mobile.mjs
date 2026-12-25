import assert from "node:assert/strict";
import { chromium } from "playwright";

const browser = await chromium.launch(process.env.DESIGN_BROWSER ? { executablePath: process.env.DESIGN_BROWSER } : {});
const origin = process.env.ALTNET_TEST_ORIGIN || "http://127.0.0.1:5187";
const password = "Local fixture password 28";
const changed = "Local fixture password 47";

try {
  for (const width of [320, 390]) {
    const context = await browser.newContext({ viewport: { width, height: width === 320 ? 568 : 844 }, locale: "ru-RU", reducedMotion: "reduce" });
    try {
      const page = await context.newPage();
      page.setDefaultTimeout(20000);
      await page.goto(`${origin}/admin#section/profile`);
      await page.locator('[data-identity-state="absent"]').waitFor();
      await page.locator('[data-identity-open="register"]').click();
      for (const [name, value] of Object.entries({ name:"Гость", callsign:"искра", fastName:"Путник", fastCallsign:"луч", deviceName:"Устройство", password, confirmPassword:password })) {
        await page.locator(`[data-identity-field="${name}"]:visible`).fill(value);
      }
      await page.locator('[data-identity-action="register"]').click();
      await page.locator('[data-identity-state="unlocked"]').waitFor();
      await page.getByRole("checkbox", { name:"Я сохранил копию и код отдельно" }).check();
      await page.locator('[data-identity-action="backup-done"]').click();
      await page.evaluate(async () => {
        const { pushSecurityEvent } = await import("/src/core/security/bus.ts");
        pushSecurityEvent({ severity:"critical", code:"TEST_NOTICE", dedupeKey:"critical/qa", title:"Проверка безопасности", message:"Важная подсказка", sticky:true });
      });
      const toggle = page.getByRole("button", { name:/Важное уведомление/ });
      assert.equal(await toggle.getAttribute("aria-expanded"), "false");
      await toggle.click();
      assert.equal(await toggle.getAttribute("aria-expanded"), "true");
      assert.ok(await page.getByText("Важная подсказка", { exact:true }).isVisible());
      await toggle.click();
      await page.locator('[data-identity-action="password-toggle"]').click();
      for (const [name, value] of Object.entries({ currentPassword:password, password:changed, confirmPassword:changed })) {
        await page.locator(`[data-identity-field="${name}"]:visible`).fill(value);
      }
      await page.locator('[data-identity-action="password-change"]').click();
      await page.getByText("Пароль изменён.", { exact:true }).waitFor();
      assert.ok(await toggle.isVisible());
      await toggle.click();
      assert.ok(await page.getByText("Важная подсказка", { exact:true }).isVisible());
      const warn=()=>page.evaluate(async()=>{
        const {SecurityCoach}=await import("/src/core/security/coach.ts");
        SecurityCoach.deniedByPolicy({ok:false,code:"TEST_DENIAL",title:"Отказ правила",message:"Запрос остановлен"});
      });
      const notice=page.getByText("Запрос остановлен",{exact:true});
      const understood=page.getByRole("button",{name:"Понятно",exact:true});
      assert.equal(await page.getByText("Важная подсказка",{exact:true}).locator("..").getByRole("button",{name:/^Не показывать/}).count(),0);
      await warn();await understood.click();await notice.waitFor({state:"detached",timeout:2500});
      await warn();await notice.waitFor();
      const suppression=notice.locator("..").getByRole("button",{name:/^Не показывать/});
      assert.equal(await suppression.count(),1);
      await suppression.click();
      await notice.waitFor({state:"detached",timeout:2500});
      assert.ok(await page.evaluate(async()=>(await import("/src/core/security/storage.ts")).isDismissed("deny/TEST_DENIAL")));
      await warn();
      await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
      assert.equal(await notice.count(),0);
      assert.ok(await page.getByText("Важная подсказка", {exact:true}).isVisible());
      const critical=page.getByText("Важная подсказка",{exact:true});
      await critical.locator("..").getByRole("button",{name:"Закрыть",exact:true}).click();
      await critical.waitFor({state:"detached"});
      await page.setViewportSize({width:1280,height:890});
      await page.evaluate(async()=>{
        const { pushSecurityEvent }=await import("/src/core/security/bus.ts");
        for(const n of [1,2])pushSecurityEvent({severity:"info",code:"QA_"+n,title:"Проверка "+n,message:"Дополнительная подсказка "+n,sticky:true});
      });
      const handle=page.locator(".security-coach-drag");
      await handle.waitFor();
      const bounds=await handle.boundingBox();
      const x=bounds.x+bounds.width/2,y=bounds.y+bounds.height/2;
      await page.mouse.move(x,y);await page.mouse.down();
      await page.mouse.move(x-60,y+30,{steps:10});await page.mouse.up();
      const key="altnet.ui.securityCoach.pos.v1";
      await page.waitForFunction(k=>Math.abs(JSON.parse(localStorage.getItem(k)||"{}").x)>20,key,{timeout:3500});
      // Движение за границу и уменьшение рабочего окна не должны прятать заголовок.
      const current=await handle.boundingBox();
      await page.mouse.move(current.x+10,current.y+6);
      await page.mouse.down();
      await page.mouse.move(-400,-900,{steps:10});
      await page.mouse.up();
      await page.setViewportSize({width:680,height:460});
      await page.waitForFunction(()=>{
        const el=document.querySelector(".security-coach-header");
        if(!el)return false;
        const r=el.getBoundingClientRect();
        return r.left>=0&&r.top>=0&&r.right<=innerWidth&&r.bottom<=innerHeight;
      });
      await page.getByTitle("Сбросить позицию").click();
      assert.deepEqual(await page.evaluate(k=>JSON.parse(localStorage.getItem(k)),key),{x:0,y:0});
      await page.getByRole("button",{name:"Закрыть все",exact:true}).click();
      await handle.waitFor({state:"detached"});
      assert.equal(await page.getByText(/^Дополнительная подсказка/).count(),0);
      console.log(`${width}px — пароль изменён, критическое уведомление закрыто вручную, правило подсказок сохранено`);
    } finally { await context.close(); }
  }
} finally { await browser.close(); }
