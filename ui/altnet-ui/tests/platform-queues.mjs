import assert from "node:assert/strict";
import {testPages} from "./qa-test-pages.mjs";
import {adapt} from "./qa-stage.mjs";
import {rig,last} from "./qa-workbench.mjs";
await testPages(async({p,url,btn,click})=>{
  await adapt(p,"core/sites/movieLibrary",`fetchMovie=async(root,profile,signal)=>{
    if(!window.tried){window.tried=true;await new Promise(r=>signal.addEventListener("abort",r));}
    return {root,tracks:[{size:42}],title:"План"};
  };`);
  await rig(p,url,"platform-queues");
  const cid=await p.evaluate(()=>window.cid);
  const retry=p.getByTitle("Повторить сейчас");
  await click("Проверить");
  for(const key of ["paused","call","outside"]){
    await p.evaluate(k=>window.update({[k]:true}),key);
    assert(await retry.isDisabled());
    await p.evaluate(k=>window.update({[k]:false}),key);
  }
  await p.evaluate(()=>{window.blockBudget(true);window.update({call:true});window.resource("hold");});
  await p.evaluate(()=>window.update({call:false}));
  assert(await retry.isDisabled());
  await p.evaluate(()=>window.blockBudget(false));
  assert(await retry.isDisabled());
  await p.evaluate(()=>window.resource("full"));
  assert(await retry.isDisabled());
  await p.evaluate(()=>{window.update({resources:null});window.blockBudget(true);});
  assert(await retry.isDisabled());
  await p.evaluate(()=>{window.blockBudget(false);window.changeJob({damaged:true});});
  await retry.waitFor({state:"detached"});
  await p.evaluate(()=>window.changeJob({damaged:false}));
  await retry.click();assert.deepEqual(await last(p),["run",cid]);
  await p.locator("[data-month-budget] summary").click();
  await click("5 ГиБ");await p.locator("[data-month-send]").fill("-1");
  assert(await btn("Сохранить лимит").isDisabled());
  await p.locator("[data-month-send]").fill("1024");await click("Сохранить лимит");
  await p.locator('[data-month-budget="5120"]').waitFor();
  await p.getByText(/Завершено за сеанс/).click();
  await p.getByTitle("Скопировать адрес").click();assert.equal(await last(p),"ipfs://"+cid);
  await p.evaluate(()=>window.trace.length=0);
  await click("Открыть в браузере");assert.equal(await last(p),"ipfs://"+cid);
  await p.getByText("Добавить по ссылке").click();await p.locator("[data-queue-address]").fill(cid);
  await click("Проверить видео");await click("Остановить поиск");
  await btn("Проверить видео").waitFor();
  await click("Проверить видео");await click("Закрепить и раздавать");
  assert.equal(await last(p),"План");
});
