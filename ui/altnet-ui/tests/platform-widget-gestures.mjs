import assert from "node:assert/strict";
import {testPages} from "./qa-test-pages.mjs";

await testPages(async ({p,btn,click,side,seed,block,select,current})=>{
  await seed({blocks:[
    {id:"layout",type:"grid",cols:2,items:[],layoutPreset:[1,1],layoutCells:[[{id:"word",type:"p",text:"Парус"}],[]]},
    {id:"mark",type:"hotspot",markers:[{id:"north",label:"Порт",x:40,y:40}]},
    {id:"clip",type:"lottie",animationJson:JSON.stringify({w:100,h:100,v:"5.7.4",fr:10,ip:0,op:30,layers:[]})}
  ]});
  const cells=block("layout").locator("[data-layout-cell]");
  const drag=btn("Перетащить в другую ячейку",cells.first());
  await drag.click();
  await drag.dragTo(cells.nth(1));
  await cells.nth(1).locator('[data-layout-block="word"]').waitFor();
  await select("layout");
  await p.getByTitle("Мобильный (≤767)").click();
  const mode=side.getByLabel("Расположение на выбранном экране");
  const initial=await mode.inputValue();
  await mode.selectOption(initial==="columns"?"stack":"columns");
  await click("Сбросить настройки сетки для этого экрана",side);
  assert.equal(await mode.inputValue(),initial);
  await select("mark");
  const marker=btn("Переместить маркер Порт",side);
  await marker.click();
  const left=(await current()).blocks[1].markers[0].x;
  await marker.press("Shift+ArrowRight");
  assert.equal((await current()).blocks[1].markers[0].x,left+10);
  await select("clip");
  await click("Убрать анимацию",side);
  assert.ok(!(await current()).blocks[2].animationJson);
  await side.getByRole("tab",{name:"Стиль",exact:true}).click();
  const slider=side.locator('input[type="range"][aria-label*="ползунок"]:visible').first();
  await slider.press("ArrowRight");
  const reset=btn("Сбросить: "+(await slider.getAttribute("aria-label")).split(" — ")[0],side);
  await reset.click();assert.ok(await reset.isDisabled());
},{desktop:true});
