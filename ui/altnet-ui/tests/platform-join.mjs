import assert from "node:assert/strict";
import {testPages} from "./qa-test-pages.mjs";
import {rig} from "./qa-workbench.mjs";
await testPages(async({p,url,btn,click})=>{
  await rig(p,url,"platform-join");
  await click("Включить точку входа");await p.locator("[data-entry-state=ready]").waitFor();
  await click("Выключить точку входа");await p.locator("[data-entry-state=off]").waitFor();
  await p.locator("[data-identity-open=enroll]").click();
  await click("Ответ основного устройства");await p.locator("[data-device-reader=response]").waitFor();
  await click("Запрос");assert.equal(await p.locator("[data-device-reader=response]").count(),0);
  const pass=await p.evaluate(()=>crypto.randomUUID());
  for(const [name,value] of Object.entries({password:pass,confirmPassword:pass,deviceName:"Север"})){
    await p.locator('[data-identity-field="'+name+'"]').fill(value);
  }
  await click("Создать запрос");await p.getByText("Показать QR запроса").click();
  const image=p.locator("[data-device-qr=request] img[data-part]");
  await image.waitFor();
  assert(Number(await image.getAttribute("data-count"))>1);
  await p.locator("[data-qr-next]").click();await p.locator("img[data-part='2']").waitFor();
  await click("Назад",p.locator("[data-device-qr=request]"));await p.locator("img[data-part='1']").waitFor();
  const reader=p.locator("[data-device-reader=request]");
  await image.evaluate(img=>{
    const f=Uint8Array.from(atob(img.src.split(",")[1]),s=>s.charCodeAt(0));
    const input=document.querySelector("[data-device-reader=request] input");
    const dt=new DataTransfer();dt.items.add(new File([f],"part.png",{type:"image/png"}));
    input.files=dt.files;input.dispatchEvent(new Event("change",{bubbles:true}));
  });
  await click("Начать заново");assert.equal(await reader.locator("[role=status]").count(),0);
  await click("Показывать по очереди");
  await p.waitForFunction(()=>Number(document.querySelector("img[data-part]")?.dataset.part)>1);
  await click("Приостановить");
  await p.getByText("Показать секретный код").click();
  await click("Показать отдельный QR для сверки");
  await p.getByAltText("Личная сверка").waitFor();
  await click("Скрыть",p.locator("details").filter({hasText:"Показать секретный код"}));
  assert.equal(await p.getByAltText("Личная сверка").count(),0);
  await click("Сканировать камерой",reader);await p.waitForFunction(()=>window.testTrack?.readyState==="live");
  await click("Выключить камеру",reader);await p.waitForFunction(()=>window.testTrack.readyState==="ended");
  assert(await btn("Сканировать камерой",reader).isEnabled());
});
