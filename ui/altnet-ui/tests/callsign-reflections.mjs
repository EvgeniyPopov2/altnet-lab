import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import path from "node:path";
import { chromium } from "playwright";
import { createServer } from "vite";

const out = process.argv[2];
if (out) await mkdir(out, { recursive: true });
const origin=process.env.ALT_QA_OUT && process.env.ALTNET_TEST_ORIGIN;
if(origin)assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/);
const server = origin ? null : await createServer({ server: { host: "127.0.0.1", port: 0 }, logLevel: "error" });
await server?.listen();
let browser;
try {
  browser = await chromium.launch(process.env.DESIGN_BROWSER ? { executablePath: process.env.DESIGN_BROWSER } : {});
  const url = (origin || "http://127.0.0.1:"+server.httpServer.address().port)+"/admin#section/profile";
  for (const [width, height] of [[1440, 900], [390, 844]]) {
    for (const theme of ["pulse", "folio"]) {
      const page = await browser.newPage({ viewport: { width, height }, hasTouch: width === 390 });
      await page.addInitScript(theme => localStorage.setItem("altnet.appearance.v1", theme), theme);
      await page.addInitScript(()=>localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]'));
      await page.goto(url);
      await page.locator("[data-identity-state=absent]").waitFor();
      await page.evaluate(async()=>{
        const {accountService:a}=await import("/src/core/identity/accountService.ts");
        const {createAccount,invitation}=await import("/src/core/identity/account.ts");
        const options=name=>({name,callsign:name,fastName:name,fastCallsign:name,
          deviceName:"Лаборатория",password:crypto.randomUUID()});
        await a.register(options("Маяк"));
        const {renameAccount}=await import("/src/core/identity/account.ts");
        for(const glyph of ["wave","beacon","ridge"]){
          const {session}=await createAccount(options(glyph));
          const current=await renameAccount(session,{profile:"anon",name:glyph,callsign:glyph,showcase:{glyph,palette:"frost",bio:"Проверка",items:[]}});
          await a.trustContact("anon",invitation(current.session,"anon"),current.session.personas.anon.id);
        }
        location.hash="#section/feed";
      });
      const marks = page.locator(".an-home-row .bm-mark");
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
        const cards = page.locator(".an-home-row");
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
          if(out){
            // Leaving the row cancels its CSS animation. Sample it while hovered.
            const frames=path.join(out,"frames",finishes[i]);
            await mkdir(frames,{recursive:true});
            const light=card.locator(".bm-reflection");
            for(let frame=0;frame<=20;frame++){
              await light.evaluate((node,time)=>{
                const animation=node.getAnimations().find(a=>a.effect.getTiming().duration===850);
                animation.pause();
                animation.currentTime=time;
              },frame*42);
              await card.screenshot({path:path.join(frames,String(frame).padStart(2,"0")+".png")});
            }
          }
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
  console.log("Contacts, airplane, all three reflection finishes and reduced motion passed in both themes at 390 and 1440 px.");
} finally {
  await browser?.close();
  await server?.close();
}
