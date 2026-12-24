import assert from "node:assert/strict";
import {testPages} from "./qa-test-pages.mjs";
import {adapt} from "./qa-stage.mjs";
import {rig} from "./qa-workbench.mjs";
await testPages(async({p,url,btn,click})=>{
  await adapt(p,"core/nativeWorkspaceRecords","workspaceRecords=()=>window.altNetRecords;");
  await adapt(p,"core/identity/fileTransfer",`let held=[];
    fileTransfer=()=>({offers:async()=>[{id:"part-00001",size:1024,header:{}}],
      held:async()=>{if(window.down)throw Error();return held;},
      keep:async x=>{held=[{id:x.id,until:Date.now()/1000+120,complete:true}];},
      drop:async()=>{held=[];}});`);
  await rig(p,url,"platform-quotas");
  const quota=p.locator("[data-fast-quota]"),apply=btn("Применить квоту");
  await p.waitForFunction(()=>document.querySelector("[data-fast-quota]")?.value==="1");
  const reserve=p.locator("[data-fast-reserve]");
  for(const field of [quota,reserve]){
    for(const v of ["-1","1.5","8388609",""]){
      await field.fill(v);
      assert(await apply.isDisabled());
      await p.getByText(/Укажите целое неотрицательное/).waitFor();
    }
    await field.fill("0");assert(await apply.isEnabled());
    await field.fill("1");
  }
  assert.equal(await p.evaluate(()=>window.trace.filter(([,op])=>op==="configure").length),0);
  await quota.fill("3");await apply.click();await p.getByText("Квота сохранена.").waitFor();
  await quota.fill("0");await click("Обновить с диска");
  await p.waitForFunction(()=>document.querySelector("[data-fast-quota]").value==="3");
  const site=await p.evaluate(()=>window.site),root=p.getByLabel("Корневой CID",{exact:true});
  await root.fill(site.root);
  const car=p.getByLabel("Файл сайта CAR"),pin=btn("Закрепить для сети");
  const send=async data=>{await car.setInputFiles({name:"site.car",mimeType:"application/vnd.ipld.car",buffer:Buffer.from(data)});await click("Проверить сайт");};
  await send([0,1]);await p.getByText(/Не удалось проверить CID/).waitFor();assert(await pin.isDisabled());
  await send(site.car);
  await p.waitForFunction(()=>[...document.querySelectorAll("button")].some(b=>b.textContent.includes("Закрепить для сети")&&!b.disabled));
  await root.fill("wrong");assert(await pin.isDisabled());
  await root.fill(site.root);await click("Проверить сайт");await pin.click();
  await p.getByText(/Копий на диске · 1/).waitFor();
  const tor=p.locator("[data-copy-refresh]");
  await p.evaluate(()=>window.trace.length=0);
  await tor.click();
  assert(await p.evaluate(()=>window.trace.some(([k,op])=>k==="tor-replica-settings"&&op==="status")));
  await p.locator("[data-custody] summary").click();
  await btn("Сохранить копию").waitFor();
  await p.evaluate(()=>window.down=true);
  await click("Проверить поручения");await p.getByText(/Не удалось завершить/).waitFor();
  assert.equal(await btn("Сохранить копию").count(),0);
  await p.evaluate(()=>window.down=false);
  await click("Проверить поручения");await click("Сохранить копию");
  await p.locator("[data-held-file=true]").waitFor();await click("Удалить копию");
  await p.locator("[data-held-file]").waitFor({state:"detached"});
});
