import assert from "node:assert/strict";
import {testPages} from "./qa-test-pages.mjs";
import {stage,pick} from "./qa-stage.mjs";
import {mediaStage} from "./qa-clips.mjs";
await testPages(async({p,url,btn,click})=>{
  await mediaStage(p);
  await stage(p,url,"platform-files");
  const trace=()=>p.evaluate(()=>window.trace);
  const text=t=>p.getByText(t).first().waitFor();
  await click("Открыть приглашение в AltNet");
  assert.deepEqual(await trace(),["alt://join/v1/"+"a".repeat(160)]);
  await p.locator(".dm-loop").click();
  await p.locator(".dm-loop img").waitFor();
  await p.locator(".dm-loop").click();
  await p.locator(".dm-loop canvas[data-ready]").waitFor();
  for(const speed of [1.5,2,1]){
    await p.getByTitle("Скорость воспроизведения").click();
    assert.equal(await p.locator(".dm-player audio").evaluate(x=>x.playbackRate),speed);
  }
  await click("GIF и анимации");
  const shelf=p.locator(".dm-library");
  await click("Стикеры",shelf);
  const pack=p.getByLabel("Название набора анимаций");
  await pack.fill("Маяк");await p.getByLabel("Название новой анимации").fill("Тест");
  await pick(p,btn("Из GIF"),"src/components/identity/motion/orbit.gif");
  await click("В избранное",shelf);
  await shelf.locator('[aria-label="В избранное"][aria-pressed=true]').waitFor();
  await pack.fill("Орбиты");await click("В «Орбиты»");
  await p.getByTitle("Перенести в «Орбиты»").waitFor({state:"detached"});
  await p.getByText("Обмен стикерпаками").click();
  await p.getByLabel("Набор для отправки").selectOption("aОрбиты");
  await click("Отправить набор");
  await text(/Набор доступен/);
  await click("Найти наборы");
  await p.evaluate(()=>window.corrupt=true);
  await click("Проверить и добавить");await text(/Проверьте доступность устройства/);
  await p.evaluate(()=>window.corrupt=false);
  await click("Проверить и добавить");await text(/уже сохранены/);
  await p.getByTitle("Прикрепить · Тест").click();
  const remove=p.getByRole("button",{name:/убрать/i});
  await remove.click();
  await click("GIF и анимации");await click("Стикеры",shelf);
  await click("Удалить из библиотеки",shelf);
  await click("Удалить из библиотеки",shelf);
  await p.getByTitle("Прикрепить · Тест").waitFor({state:"detached"});
  await pick(p,p.locator("[data-file-send]"),{name:"local.txt",mimeType:"text/plain",buffer:Buffer.from("123")});
  await p.getByLabel("Подпись к файлу").fill(" Тест ");
  await p.locator("[data-dm-send-file]").click();
  await click("Проверить копию");
  assert.deepEqual((await trace())[1],["local.txt","Тест"]);
  await p.locator("[data-file-proof=true]").waitFor();
  await p.evaluate(()=>window.down=true);
  await click("Проверить копию");
  await text(/Операция недоступна/);
  assert.equal(await p.locator("[data-file-proof=true]").count(),0,"Статус проверки устарел");
  await click("Обновить");await text(/Ожидание Yggdrasil/);
  await p.evaluate(()=>window.down=false);
  await click("Обновить");await p.locator('[data-file-state="idle"]').waitFor();
  await click("Продлить");await click("Отмена");
  assert(!(await trace()).includes("renew"));
  await click("Продлить");await click("Повторно отправить на 7 дней");
  await text(/Создана новая отправка/);
  await click("Остановить раздачу");
  await p.locator("[data-file-row=sent]").waitFor({state:"detached"});
  for(const mode of ["pause","block","pass"]){
    await p.evaluate(v=>window.mode=v,mode);
    await p.locator("[data-file-receive]").click();
    if(mode==="pause"){
      await p.locator("[data-file-pause]").click();
      await text(/Загрузка приостановлена/);
    }else if(mode==="block"){
      await text(/Проверка отклонила файл/);
      assert.equal(await p.locator("[data-stream-save]").count(),0);
    }else await click("Сохранить в загрузки");
  }
  await p.waitForFunction(()=>window.trace.includes("close"));
  assert.deepEqual((await trace()).slice(2),["renew","pause","pause","save","close"]);
});
