import assert from "node:assert/strict";
import {testPages} from "./qa-test-pages.mjs";

await testPages(async ({p,btn,click,side,seed,block,select,current})=>{
  const grid=id=>({id,type:"grid",cols:2,items:[]});
  await seed({blocks:[grid("old"),{id:"panel",type:"offcanvas",title:"Скрытое меню",body:"Новости"},
    grid("next"),{id:"badges",type:"iconbox",items:[{id:"first",title:"Альфа"},{id:"second",title:"Бета"}]}]});
  await p.getByTitle("Структура",{exact:true}).click();
  const fold=btn("Свернуть").first(),unfold=btn("Развернуть").first();
  await fold.click();await unfold.click();await unfold.waitFor({state:"detached"});
  await p.getByTitle("Структура",{exact:true}).click();
  await click("Открыть Скрытое меню",block("panel"));
  const dialog=p.getByRole("dialog",{name:"Скрытое меню"});
  assert.match(await dialog.innerText(),/Новости/);await click("Закрыть",dialog);
  await dialog.waitFor({state:"hidden"});
  await click("Добавить вложенные виджеты в панель",block("panel"));
  await block("panel").locator("[data-layout-cell]").waitFor();
  await click("Сделать ячейки редактируемыми",block("old"));
  await block("old").locator("[data-layout-cell]").first().waitFor();
  await select("next");await click("Редактировать колонки и содержимое",side);
  await block("next").locator("[data-layout-cell]").first().waitFor();
  await select("badges");
  const cards=async()=> (await current()).blocks.at(-1).items.map(i=>i.title);
  await click("Добавить карточку",side);
  assert.equal((await cards()).length,3);
  await btn("↓",side).first().click();assert.deepEqual((await cards()).slice(0,2),["Бета","Альфа"]);
  await btn("↑",side).nth(1).click();assert.deepEqual((await cards()).slice(0,2),["Альфа","Бета"]);
  await btn("Удалить",side.locator("fieldset")).last().click();assert.deepEqual(await cards(),["Альфа","Бета"]);
},{desktop:true});
