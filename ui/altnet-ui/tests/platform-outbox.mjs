import {chromium,firefox} from "playwright";
import {register} from "./qa-accounts.mjs";
import {strict as assert} from "node:assert";
import {parseArgs} from "node:util";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
for(const engine of [chromium,firefox]){
  const browser=await engine.launch();
  try{
    const p=await browser.newPage({viewport:{width:engine===chromium?1280:390,height:840}});
    const errors=[];
    p.setDefaultTimeout(5200);
    p.on("pageerror",e=>errors.push(e.name));
    await p.route("**/*",route=>route.request().url().startsWith(url)&&route.request().method()==="GET"?route.continue():route.abort());
    await p.goto(url+"tests/fixtures/platform-dialog.html");
    await p.evaluate(async()=>{await (await import("/src/core/identity/accountService.ts")).accountService.initialize();});
    await register(p);
    await p.evaluate(async()=>{window.attempts=await (await import("/tests/fixtures/platform-outbox.tsx")).outbox();});
    const btn=(name,root=p)=>root.getByRole("button",{name,exact:true});
    const click=(name,root)=>btn(name,root).click();
    const text=p.getByLabel("Текст письма",{exact:true});
    await text.waitFor();
    assert.ok(await btn("Отправить").isDisabled());
    await click("Ящик удалён. Выбрать основной");
    assert.ok(await btn("Отправить").isEnabled());
    const picker=p.waitForEvent("filechooser");
    await click("Прикрепить");
    await (await picker).setFiles({name:"local.txt",mimeType:"text/plain",buffer:Buffer.from("test")});
    assert.ok(await btn("Запланировать отправку").isDisabled());
    await p.getByRole("button",{name:/^local.txt/}).click();
    for(const action of ["Отправить","Отправить и архивировать","Control+Enter"]){
      if(action==="Control+Enter")await text.press(action);
      else await click(action);
      assert.ok(await text.isDisabled());
      await click("Отменить отправку");
      assert.equal(await text.inputValue(),"Запись в очередь");
      assert.ok(await text.isEnabled());
    }
    await click("Запланировать отправку");
    assert.ok(await btn("Прикрепить").isDisabled());
    const at=p.locator('input[type="datetime-local"]');
    const future=await at.inputValue();
    await at.fill("2000-01-01T10:00");await click("Запланировать");
    await p.getByText(/в будущем/).waitFor();
    await at.fill(future);await click("Запланировать");
    await p.locator(".pm-mail").waitFor();
    if(await btn("Папки").isVisible())await click("Папки");
    await p.locator("[data-folder=plans]").click();
    const plan=p.locator(".im-setting").filter({hasText:"Отменяемое письмо"});
    await plan.waitFor();
    p.once("dialog",d=>d.dismiss());await click("Удалить",plan);
    assert.ok(await plan.isVisible());
    p.once("dialog",d=>d.accept());await click("Удалить",plan);
    await plan.waitFor({state:"detached"});
    await click("Вернуть в черновики");
    await p.locator(".im-entry .pm-item").filter({hasText:"Письмо из очереди"}).click();
    assert.equal(await text.inputValue(),"Запись в очередь");
    assert.equal(await p.evaluate(()=>window.attempts()),0);
    assert.deepEqual(errors,[]);
    console.log(engine.name(),"Отмена, вложения, время, возврат из очереди");
  }finally{await browser.close();}
}
