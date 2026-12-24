import assert from "node:assert/strict";
import {testPages} from "./qa-test-pages.mjs";
import {stage,pick} from "./qa-stage.mjs";
import {mediaStage,clip} from "./qa-clips.mjs";

await testPages(async({p,url,btn,click})=>{
  await mediaStage(p);
  await stage(p,url,"platform-stories");
  const sheet=p.getByRole("dialog",{name:"Истории"});
  for(const [entry,tab,content] of [
    [p.getByRole("button",{name:/^Истории \d+$/}),"Лента",".story-offline"],
    [btn("Создать историю"),"Создать",".story-members"]
  ]){
    await entry.click();
    await sheet.locator(content).waitFor();
    assert.equal(await btn(tab,sheet).getAttribute("aria-pressed"),"true");
    await click("Закрыть истории",sheet);
    await sheet.waitFor({state:"detached"});
  }
  await p.locator(".story-track button").first().click();
  const text=t=>p.getByText(t,{exact:true}).first().waitFor();
  await text("Лента 0");
  assert(await btn("Предыдущая история").isDisabled());
  await click("Следующая история");await text("Лента 1");
  assert(await btn("Следующая история").isDisabled());
  await click("Предыдущая история");
  const save="Сохранить для просмотра офлайн";
  await p.evaluate(()=>window.down=true);
  await click(save);await p.getByText(/Не удалось сохранить/).waitFor();
  await p.evaluate(()=>window.down=false);
  await click(save);await text("Доступно офлайн");
  await p.evaluate(()=>window.down=true);
  await click("Открыть фото");
  await p.waitForFunction(()=>document.querySelector(".dm-story-media img")?.naturalWidth===180);
  await click("Закрыть",p.locator(".dm-story-media"));
  assert.equal(await p.locator(".dm-story-media img").count(),0);
  await click("Музыка");
  const song={name:"tone.ogg",mimeType:"audio/ogg",buffer:clip};
  assert(await btn("Импорт").isDisabled());
  await p.getByLabel("Название трека").fill("Тон");
  await p.getByLabel("Импорт музыки").evaluate(input=>input.dispatchEvent(new Event("cancel",{bubbles:true})));
  assert.equal(await p.getByLabel("Название трека").inputValue(),"Тон");
  await pick(p,btn("Импорт"),song);
  await click("Сохранить фрагмент");
  const library=p.locator(".story-music");
  await click("В избранное",library);
  await library.locator('[aria-label="В избранное"][aria-pressed=true]').waitFor();
  await click("Только избранные");
  assert.equal(await library.locator(".music-item").count(),1);
  await click("Удалить трек");await click("Удалить окончательно");
  await text("Треков нет. Измените поиск или добавьте свой.");
  await click("Создать");await click("Серия · текст, музыка и стикеры");
  const buffer=Buffer.from((await p.evaluate(()=>window.image)).split(",")[1],"base64");
  await pick(p,btn("Фото или видео"),{name:"square.png",mimeType:"image/png",buffer});
  await click("Выделить объект");
  await click("Вернуть фон");
  await p.getByRole("button",{name:/^Фото ·/}).click();
  assert.equal(await btn("Выделить объект").count(),0);
  await pick(p,btn("Вырезать из файла · до 10 МиБ"),song);
  await click("5 с");await click("По серии");
  await text("6.0 с");
  await click("Применить фрагмент");
  await p.locator(".story-cut").waitFor({state:"detached"});
  assert.equal(await p.getByLabel("Музыка серии").inputValue(),"-1");
  await p.getByLabel("Музыка серии").selectOption("1");
  await p.getByLabel("Текст истории").fill("Один");
  await click("Добавить кадр");
  await p.getByLabel("Текст истории").fill("Два");
  await click("Предпросмотр серии");
  await click("Кадр 2");await text("Два");
  await click("Звук серии");
  assert.equal(await btn("Звук серии").getAttribute("aria-pressed"),"false");
  await click("Кадр 1");await text("Один");
  await click("Звук серии");
  assert.equal(await btn("Звук серии").getAttribute("aria-pressed"),"true");
});
