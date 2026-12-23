import {chromium,firefox} from "playwright";
import {preview} from "vite";
import {randomUUID} from "node:crypto";
import {resolve} from "node:path";
import {access} from "node:fs/promises";
import assert from "node:assert/strict";

// Запускается после сборки. Только одноразовые сеансы, без импорта исходного
// кода клиента, нативных хранилищ или доступа к рабочему приложению.
const outDir=resolve(process.argv[2]||"dist");
await access(resolve(outDir,"index.html"));
const server=await preview({configFile:false,build:{outDir},preview:{host:"127.0.0.1",port:5848,strictPort:true}});
const origin="http://127.0.0.1:5848";
try{
  for(const engine of [chromium,firefox]){
    const browser=await engine.launch();
    try{
      const p=await browser.newPage({locale:"ru-RU",viewport:{width:390,height:900},reducedMotion:"reduce"});
      const errors=[];
      p.on("pageerror",()=>errors.push("Ошибка страницы"));
      await p.route(/^https?:/,r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
      await p.addInitScript(()=>localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]'));
      p.setDefaultTimeout(15000);
      const button=name=>p.getByRole("button",{name,exact:true});
      const field=name=>p.locator('[data-identity-field="'+name+'"]');
      const action=name=>p.locator('[data-identity-action="'+name+'"]').click();
      const password=randomUUID();
      await p.goto(origin+"/admin#section/profile");
      await p.locator("[data-identity-open=register]").click();
      for(const [name,value] of Object.entries({name:"Океан",callsign:"Комета",fastName:"Лес",fastCallsign:"Дуб",
        deviceName:"Стенд",password,confirmPassword:password}))await field(name).fill(value);
      await action("register");
      await p.getByRole("checkbox",{name:"Я сохранил копию и код отдельно",exact:true}).check();await action("backup-done");
      await p.evaluate(()=>{location.hash="#section/messages";});
      await button("Чаты").first().click();
      await button("Создать группу").click();
      await p.getByLabel("Название",{exact:true}).fill("Тестовая станция");
      await button("Создать закрытую группу").click();
      await p.locator("[data-room-access=owner]").waitFor();
      await p.locator("[data-gc-council] summary").click();
      await p.getByText("Назначьте преемника и совет").waitFor();
      assert.equal(await button("Включить резерв").count(),0);
      await p.locator("[data-room-text]").fill("Сигнал сохранён на устройстве");
      await p.locator("[data-room-post-add]").click();
      await p.locator("[data-room-post]").waitFor();
      assert(await p.evaluate(()=>!JSON.stringify(localStorage).includes("Сигнал сохранён на устройстве")));
      // Отдельный сервер в подписанной карточке, данные сохраняются после блокировки.
      await p.evaluate(()=>{location.hash="#section/explore";});
      await p.locator("[data-community-create]").click();
      await p.locator("[data-community-name]").fill("Станция наблюдения");
      await p.locator("[data-community-cid]").fill("ipfs://bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq");
      await p.locator("[data-community-publish]").click();
      await p.locator("[data-sv-tab=roles]").click();
      await p.locator(".sv-panel [name=name]").fill("Исследователь");
      await button("Добавить роль").click();
      await p.locator("[data-sv-role]").waitFor();
      const safety=p.locator("[data-sv-tab=safety]");
      const level=p.locator("[data-sv-defense] [name=spam]");
      const duty=p.locator("[data-sv-defense] [name=autonomous]");
      const watch=p.locator(".gc-watch");
      const reminder=watch.getByLabel("Напомнить об участии");
      await safety.click();
      assert.equal(await duty.isChecked(),false);
      await level.selectOption("strict");
      await duty.check();
      await button("Применить защиту").click();
      await p.locator(".sv-audit",{hasText:"Защита сервера"}).waitFor();
      await watch.getByText("Уведомления",{exact:true}).click();
      await reminder.selectOption("60");
      await button("Сохранить уведомления").click();
      await watch.getByText("Настройки сохранены").waitFor();
      await p.locator("[data-sv-tab=agenda]").click();
      await p.locator("[data-sv-new]").click();
      await p.locator("[data-sv-compose] [name=title]").fill("Закрытая встреча");
      await button("Добавить на афишу").click();
      await p.locator("[data-sv-event]").waitFor();
      assert(await p.evaluate(()=>!JSON.stringify(localStorage).includes("Закрытая встреча")));
      await p.goto(origin+"/admin#section/profile");
      await p.reload();
      await field("password").fill(password);
      await action("unlock");
      await p.locator("[data-identity-action=unlock]").waitFor({state:"detached"});
      await p.evaluate(()=>{location.hash="#section/messages";});
      await button("Чаты").first().click();
      await p.locator("[data-group-row]").filter({hasText:"Тестовая станция"}).click();
      await p.locator("[data-room-post]").filter({hasText:"Сигнал сохранён на устройстве"}).waitFor();
      await p.evaluate(()=>{location.hash="#section/explore";});
      await p.locator("[data-community-open]").first().click();
      await p.locator("[data-sv-tab=roles]").click();
      await p.locator("[data-sv-role]",{hasText:"Исследователь"}).waitFor();
      await safety.click();
      assert.equal(await level.inputValue(),"strict");
      assert.ok(await duty.isChecked());
      await watch.getByText("Уведомления",{exact:true}).click();
      assert.equal(await reminder.inputValue(),"60");
      await p.locator("[data-sv-tab=agenda]").click();
      await p.locator("[data-sv-event]",{hasText:"Закрытая встреча"}).waitFor();
      await p.locator("[data-sv-going]").click();
      const notice=p.locator(".gc-notice",{hasText:"Скоро начнётся мероприятие"});
      await notice.waitFor();
      assert.ok(!(await notice.innerText()).includes("Закрытая встреча"));
      await button("Отменить встречу").click();
      await notice.waitFor({state:"detached",timeout:2500});
      await button("Убрать с афиши").click();
      await p.locator("[data-sv-event]").waitFor({state:"detached"});
      console.log(engine.name(),"сервер, роль, защита, напоминания и афиша после перезапуска, отмена и удаление OK");
      assert.deepEqual(errors,[]);
      console.log(engine.name(),"сборка, регистрация, совет без модераторов, перезапуск, защищённая история OK");
    }finally{await browser.close();}
  }
}finally{await server.close();}
