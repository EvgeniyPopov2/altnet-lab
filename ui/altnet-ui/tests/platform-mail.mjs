// Cross-setting lifecycle on a blank mailbox with a single disposable contact.
import assert from "node:assert/strict";
import {chromium} from "playwright";
import {parseArgs} from "node:util";
import {register} from "./qa-accounts.mjs";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
const browser=await chromium.launch();
try{
  for(const width of [1440,360]){
    const p=await browser.newPage({viewport:{width,height:845},locale:"ru-RU",reducedMotion:"reduce"});
    p.setDefaultTimeout(7500);
    const errors=[];
    p.on("pageerror",e=>errors.push(e.message));
    await p.addInitScript(()=>{
      if(window===window.top){
        localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');
        Object.defineProperty(window,"Notification",{value:{permission:"denied",requestPermission:async()=>"denied"}});
      }
    });
    await p.goto(url+"admin#section/profile");
    await p.locator("[data-identity-state=absent]").waitFor();
    await register(p);
    await p.evaluate(()=>{location.hash="#section/mail";});
    const mail=p.getByRole("region",{name:"Почта AltNet",exact:true});
    const prefs=p.locator(".im-prefs"),pane=prefs.locator(".im-options");
    const btn=name=>prefs.getByRole("button",{name,exact:true});
    const pick=name=>pane.getByLabel(name,{exact:true}).or(pane.getByRole("combobox",{name,exact:true}));
    const enter=()=>mail.getByRole("button",{name:"Настройки почты",exact:true}).click();
    const tab=async index=>{
      const select=prefs.getByLabel("Раздел настроек");
      if(await select.isVisible())await select.selectOption(String(index));
      else await prefs.locator("nav button").nth(index).click();
      assert.equal(await prefs.locator("nav button").nth(index).getAttribute("aria-current"),"true");
    };
    await enter();
    for(const index of [0,1,8,9,10]){
      await tab(index);
      for(const select of await pane.locator("select:enabled").all()){
        const old=await select.inputValue();
        for(const v of await select.locator("option").evaluateAll(items=>items.filter(x=>!x.disabled).map(x=>x.value))){
          await select.selectOption(v);
          assert.equal(await select.inputValue(),v);
        }
        await select.selectOption(old);
      }
      for(const opt of await pane.locator('input[type="checkbox"]:enabled').all()){
        const first=await opt.isChecked();
        await opt.click();assert.equal(await opt.isChecked(),!first);
        await opt.click();assert.equal(await opt.isChecked(),first);
      }
    }
    await tab(2);
    const box=pick("Имя ящика");
    await box.fill("1bad");await btn("Добавить ящик").click();
    await prefs.getByText(/Нужно свободное имя/).waitFor();
    await box.fill("TEAM");await btn("Добавить ящик").click();
    const primary=pick("Отправлять по умолчанию");
    await primary.selectOption("team");
    await box.fill("team");await btn("Добавить ящик").click();
    await prefs.getByText(/Нужно свободное имя/).waitFor();
    assert.equal(await btn("Убрать ящик").count(),1);
    await tab(3);
    await pick("Новый ярлык").fill("Кино");
    await btn("Создать ярлык").click();
    await pick("Название ярлыка").last().fill("Премьеры");
    await pick("Цвет ярлыка").last().fill("#a4c724");
    await tab(4);
    await pick("Отправитель").selectOption({index:1});
    await pick("Тема или текст содержит").fill("Афиша");
    await pick("Только с вложениями").check();
    await pick("Действие").selectOption("label");
    await pick("Ярлык").selectOption({label:"Премьеры"});
    await btn("Добавить фильтр").click();
    await pane.getByRole("button",{name:/Афиша/}).click();
    await pick("Тема или текст содержит").fill("Киносеанс");
    await btn("Изменить фильтр").click();
    await pick("Контакт для блокировки").selectOption({index:1});
    await btn("Заблокировать").click();
    await pane.getByRole("button",{name:/Разблокировать/}).click();
    await tab(3);await btn("Удалить ярлык").last().click();
    await prefs.getByText(/Сначала измените фильтр/).waitFor();
    for(const i of [5,6]){
      await tab(i);
      await btn(i===5?"Создать подпись":"Создать шаблон").click();
      await pick("Название").last().fill("Север");
      await pick("Содержимое").last().fill("Сигнал станции "+i);
      if(i===5)for(const item of ["Новые письма","Ответы и пересылка"])await pick(item).selectOption({label:"Север"});
    }
    await tab(7);
    await pick("Отвечать во время отсутствия").check();
    await pick("Первый день").fill("2035-05-01");
    await pick("Последний день (необязательно)").fill("2035-05-03");
    await pick("Тема").fill("В пути");await pick("Текст ответа").fill("Вернусь в понедельник.");
    await tab(9);await pick("Уведомления системы").selectOption("important");
    await btn("Сохранить").click();
    await prefs.getByText(/Нет разрешения на уведомления/).waitFor();
    await pick("Уведомления системы").selectOption("off");
    await btn("Сохранить").click();await prefs.waitFor({state:"hidden"});
    await enter();await tab(2);
    assert.equal(await primary.inputValue(),"team");
    await btn("Убрать ящик").click();assert.equal(await primary.inputValue(),"");
    await tab(7);assert.equal(await pick("Тема").inputValue(),"В пути");
    p.once("dialog",dlg=>dlg.accept());
    await btn("Сбросить").click();
    assert.equal(await pick("Отвечать во время отсутствия").isChecked(),false);
    for(const i of [5,6]){
      await tab(i);
      assert.equal(await pick("Содержимое").last().inputValue(),"Сигнал станции "+i);
      await btn("Удалить").last().click();
    }
    await tab(4);await pane.getByRole("button",{name:/Киносеанс/}).waitFor();
    await btn("Удалить фильтр").click();
    await tab(3);assert.equal(await pick("Цвет ярлыка").last().inputValue(),"#a4c724");
    await btn("Удалить ярлык").last().click();
    await btn("Отмена").click();
    await enter();await tab(2);assert.equal(await primary.inputValue(),"team");
    await tab(4);await pane.getByRole("button",{name:/Киносеанс/}).waitFor();
    await tab(7);assert.equal(await pick("Отвечать во время отсутствия").isChecked(),true);
    await btn("Вернуться в почту").click();
    assert(!await p.evaluate(()=>JSON.stringify(localStorage).includes("Сигнал станции")));
    assert.deepEqual(errors,[]);
    console.log("Settings lifecycle",width,"OK");
    await p.close();
  }
}finally{await browser.close();}
