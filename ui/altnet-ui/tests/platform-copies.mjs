import assert from "node:assert/strict";
import {testPages} from "./qa-test-pages.mjs";
import {adapt} from "./qa-stage.mjs";
import {rig,last} from "./qa-workbench.mjs";
await testPages(async({p,url,btn,click,download})=>{
  await adapt(p,"core/identity/fileTransfer",`fileTransfer=(profile,contact,device,signal)=>({
    saveLinked:async()=>{if(!window.again)await new Promise(r=>signal.addEventListener("abort",r));return "test.webm";}
  });`);
  await rig(p,url,"platform-copies");
  await click("Закрыть",p.locator('[role="alert"]').filter({hasText:"Нет записи"}));
  await p.evaluate(()=>window.signIn());
  await click("Проверить",p.locator("[data-login-alert]"));
  assert.equal(await last(p),"review");
  await p.locator("[data-login-alert]").waitFor({state:"detached"});
  await p.locator("[data-exchange-options]").click();
  assert(await p.locator(".id-device-sync").evaluate(el=>el.open));
  const box=p.locator("[data-own-exchange]").last();
  await click("Проверить снова",box);
  assert.equal(await box.locator("[data-tor-own]").count(),1);
  await click("Включить",box);await box.locator("[data-sync-state=synced]").waitFor();
  await click("Отключить",box);await box.locator("[data-sync-state=off]").waitFor();
  await click("Проверить и сохранить");await p.getByText(/Не удалось проверить файл/).waitFor();
  await p.evaluate(()=>window.scanned=true);
  const bytes=await download(btn("Проверить и сохранить"));
  assert.equal(bytes.toString(),"sample");
  const linked=p.locator("[data-linked-file]");
  await click("Смотреть",linked);await linked.locator("iframe").waitFor({state:"attached"});
  await click("Закрыть просмотр",linked);assert.equal(await linked.locator("iframe").count(),0);
  await click("Сохранить",linked);await click("Отмена",linked);
  assert.doesNotMatch(await linked.innerText(),/Сохранено/);
  await p.evaluate(()=>window.again=true);
  await click("Сохранить",linked);await linked.getByText(/Сохранено в загрузках/).waitFor();
});
