import {register} from "./qa-accounts.mjs";
import {strict as assert} from "node:assert";
import {parseArgs} from "node:util";
import {chromium,firefox} from "playwright";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
for(const engine of [chromium,firefox]){
  const browser=await engine.launch();
  try{
    for(const width of [1440,390]){
      const p=await browser.newPage({viewport:{width,height:900},reducedMotion:"reduce"});
      const errors=[];
      p.on("pageerror",e=>errors.push(e.message));
      p.setDefaultTimeout(5800);
      p.setDefaultNavigationTimeout(16000);
      await p.addInitScript(()=>window===window.top&&localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]'));
      const btn=(name,root=p)=>root.getByRole("button",{name,exact:true});
      const click=(name,root)=>btn(name,root).click();
      const profile=width===390?"anon":"fast";
      await p.route("**/*",route=>route.request().url().startsWith(url)&&route.request().method()==="GET"?route.continue():route.abort());
      await p.addInitScript(active=>localStorage.setItem("altnet.profile.v1",active),profile);
      await p.goto(url+"tests/fixtures/platform-dialog.html");
      await p.evaluate(async()=>{await (await import("/src/core/identity/accountService.ts")).accountService.initialize();});
      await register(p,["Полюс"],profile);
      await p.evaluate(async profile=>{window.qa=await (await import("/tests/fixtures/platform-answer.tsx")).setup(profile);},profile);
      const refresh=btn("Проверить ответы");
      for(const result of ["Устройство вне связи","Проверено устройств — 1"]){
        await refresh.click();
        await p.getByText("Проверяем ответы…").waitFor();
        assert.ok(await refresh.isDisabled());
        await p.evaluate(()=>window.qa.receive());
        await p.getByText(result).waitFor();
        assert.ok(await refresh.isEnabled());
      }
      const claim=btn("Добавить и закрепить");
      const pending=p.locator(".im-claim").filter({hasText:"empty@mail.alt"});
      await click("Закрыть запрос",pending);
      await pending.waitFor({state:"detached"});
      assert.ok(await claim.isDisabled());
      const key=p.getByLabel("Отпечаток от собеседника");
      const check=()=>p.evaluate(()=>window.qa.verify());
      await key.fill("a".repeat(64));await claim.click();await p.getByRole("alert").waitFor();
      assert.deepEqual(await check(),{accepted:false,pinned:false,trusted:false,isolated:true,requests:2});
      await key.fill(await p.evaluate(()=>window.qa.peer.id));await claim.click();
      await p.getByText("Нет активных запросов").waitFor();
      assert.deepEqual(await check(),{accepted:true,pinned:true,trusted:true,isolated:true,requests:2});
      assert.deepEqual(errors,[]);
      await p.close();console.log(engine.name(),width,"OK");
    }
  }finally{await browser.close();}
}
