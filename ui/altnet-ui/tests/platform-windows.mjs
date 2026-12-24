// Two tabs of one disposable installation, plus an unrelated browser context.
import {strict as assert} from "node:assert";
import {randomUUID} from "node:crypto";
import {parseArgs} from "node:util";
import {chromium,firefox} from "playwright";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
for(const engine of [chromium,firefox]){
  const browser=await engine.launch();
  try{
    const ctx=await browser.newContext({viewport:{width:1350,height:850},reducedMotion:"reduce"});
    const errors=[];
    const setup=async p=>{
      p.setDefaultTimeout(7500);
      p.on("pageerror",e=>errors.push(e.message));
      await p.addInitScript(()=>{if(window===window.top)localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast","panic/security-center"]');});
      await p.goto(url+"admin#section/profile");
      return p;
    };
    const first=await setup(await ctx.newPage());
    const isolated=await setup(await browser.newPage({viewport:{width:1350,height:850}}));
    const password=randomUUID();
    const status=(p,name)=>p.locator("[data-identity-state="+name+"]").waitFor();
    const panic=p=>p.locator(".altnet-header").getByRole("button",{name:"Паника",exact:true});
    const expectPanic=(p,on)=>p.locator('.altnet-header button[title*="fail-closed"][aria-pressed="'+on+'"]').waitFor();
    const unlock=async p=>{
      await status(p,"locked");
      await p.locator("[data-identity-field=password]:visible").fill(password);
      await p.locator("[data-identity-action=unlock]:visible").click();
      await status(p,"unlocked");
    };
    await status(first,"absent");await status(isolated,"absent");
    await first.evaluate(async password=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      await a.register({name:"Север",callsign:"Заря",fastName:"Лёд",fastCallsign:"Ветер",deviceName:"Стенд",password});
    },password);
    await status(first,"unlocked");
    const second=await setup(await ctx.newPage());
    await unlock(second);
    await panic(first).click();
    await status(first,"locked");await status(second,"locked");
    await expectPanic(first,true);await expectPanic(second,true);
    await expectPanic(isolated,false);await status(isolated,"absent");
    await second.reload();await status(second,"locked");await expectPanic(second,true);
    await panic(second).click();
    await expectPanic(first,false);await expectPanic(second,false);
    await status(first,"locked");await status(second,"locked");
    await unlock(first);
    await status(second,"locked");
    await panic(second).click();await status(first,"locked");await expectPanic(first,true);
    await panic(first).click();await expectPanic(second,false);
    await unlock(second);await status(first,"locked");
    await status(isolated,"absent");
    await second.setViewportSize({width:engine===chromium?390:320,height:engine===chromium?844:568});
    await second.evaluate(()=>{location.hash="#section/reputation";});
    await second.locator(".rep-jump").click();
    await second.locator("#rep-network-title:focus").waitFor();
    await second.evaluate(()=>{location.hash="#section/profile";});
    await status(second,"unlocked");
    await second.getByRole("button",{name:"Я думаю, устройство скомпрометировано"}).click();
    await expectPanic(first,true);
    await status(second,"locked");
    await second.getByRole("button",{name:"Выключить панику",exact:true}).click();
    await expectPanic(first,false);
    await status(second,"locked");
    await status(first,"locked");
    await status(isolated,"absent");
    assert.deepEqual(errors,[]);
    console.log(engine.name(),"two windows, panic, reload, explicit unlock and separate storage OK");
  }finally{await browser.close();}
}
