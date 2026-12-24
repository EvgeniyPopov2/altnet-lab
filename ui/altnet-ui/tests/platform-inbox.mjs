import {chromium,firefox} from "playwright";
import {register} from "./qa-accounts.mjs";
import {strict as assert} from "node:assert";
import {parseArgs} from "node:util";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
for(const engine of [chromium,firefox]){
  const browser=await engine.launch();
  try{
    const p=await browser.newPage({viewport:{width:1450,height:940},reducedMotion:"reduce"});
    const errors=[];
    p.setDefaultTimeout(5000);
    p.on("pageerror",e=>errors.push(e.message));
    await p.goto(url+"tests/fixtures/platform-dialog.html");
    await p.evaluate(async()=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      await a.initialize();
      Object.defineProperty(navigator,"clipboard",{value:{writeText:async s=>{window.qaAddress=s.endsWith("@mail.alt");}}});
    });
    await register(p);
    await p.evaluate(async()=>{await (await import("/tests/fixtures/platform-inbox.tsx")).mount();});
    const box=p.locator(".pm-mail");
    const btn=(name,root=box)=>root.getByRole("button",{name,exact:true});
    const click=(name,root)=>btn(name,root).click();
    const folder=key=>box.locator("[data-folder="+key+"]").click();
    const rows=box.locator(".im-entry");
    const open=async n=>{await rows.filter({hasText:"Сигнал "+n}).locator(".pm-item").click();await box.locator(".im-body h2",{hasText:"Сигнал "+n}).waitFor();};
    const count=n=>p.waitForFunction(n=>document.querySelectorAll(".im-entry").length===n,n);
    await count(10);await click("Следующая страница");await count(4);
    await click("Предыдущая страница");await count(10);
    await click("Копировать адрес");await p.waitForFunction(()=>window.qaAddress===true);
    await click("Скрыть");
    await click("Фильтры поиска");
    for(const [i,name] of ["Непрочитанные","С файлом","Со звездой","От кого","Кому","Тема"].entries()){
      await click(name,box.locator(".im-tools"));
      assert((await box.getByLabel("Поиск в папке").inputValue()).length);
      if(i<3)await count(i===0?10:0);
      await click("Очистить поиск");await count(10);
    }
    await click("Фильтры поиска");
    await box.getByLabel("Выбрать страницу").check();
    await click("Отметить");
    await p.waitForFunction(()=>document.querySelectorAll('button[aria-label="Звезда"][aria-pressed=true]').length===10);
    await folder("star");await count(10);
    await folder("inbox");await open(100);
    await click("Следующее письмо");
    await box.locator(".im-body h2",{hasText:"Сигнал 101"}).waitFor();
    await click("Предыдущее письмо");
    await box.locator(".im-body h2",{hasText:"Сигнал 100"}).waitFor();
    await box.locator(".im-body summary").first().click();
    await click("Важное");
    await box.locator('[aria-label="Важное"][aria-pressed=true]').waitFor();
    await box.getByLabel("Назначить ярлык").selectOption({label:"Тест"});
    await box.locator(".im-body .im-tag").waitFor();
    await click("Переключить прочтение");
    await box.locator(".im-body").waitFor({state:"detached"});
    await open(100);await click("К списку");
    await folder("important");await count(1);await open(100);
    await click("Отложить");await click("Готово");await box.locator(".im-body").waitFor({state:"detached"});
    await folder("snoozed");await count(1);await open(100);await click("Восстановить");await count(0);
    await folder("inbox");await open(100);await click("В спам");
    await folder("spam");await count(1);await open(100);await click("Восстановить");await count(0);
    await folder("inbox");await open(100);await click("В архив");
    await folder("archive");await count(1);await open(100);await click("В корзину");
    await folder("trash");await count(1);await open(100);
    p.once("dialog",d=>d.dismiss());await click("Удалить навсегда");
    await count(1);p.once("dialog",d=>d.accept());await click("Удалить навсегда");await count(0);
    await folder("inbox");await count(10);
    await rows.first().hover();await click("Звезда",rows.first());
    await rows.first().hover();await click("Быстро архивировать",rows.first());
    await folder("archive");await count(1);
    await rows.first().hover();await click("Быстро удалить",rows.first());
    await folder("trash");await count(1);
    for(const action of ["Ответить","Переслать","Спасибо!"]){
      await folder("inbox");await open(102);await click(action);
      const text=box.getByLabel("Текст письма");
      await text.waitFor();
      if(action==="Спасибо!")assert.match(await text.inputValue(),/Спасибо!/);
      assert(await btn("Отправить").isDisabled());
      for(const name of ["Полужирный","Курсив","Цитата"]){
        await text.fill("Проверка");await text.selectText();await click(name);
        assert.notEqual(await text.inputValue(),"Проверка");
      }
      await click("Предпросмотр");assert(await btn("Цитата").isDisabled());await click("Предпросмотр");
      await click("Запланировать отправку");assert(await btn("Запланировать").isDisabled());
      await click("Запланировать отправку");await click("Сохранить");
      await p.getByText("Черновик зашифрован и сохранён.").waitFor();
      if(action==="Ответить"){p.once("dialog",d=>d.accept());await click("Удалить черновик");}
      else await click("Закрыть письмо");
      await btn("Написать").waitFor();
    }
    await folder("drafts");await count(2);
    p.once("dialog",d=>d.accept());await click("Удалить черновик",rows.first());await count(1);
    assert.deepEqual(errors,[]);
    console.log(engine.name(),"14 писем, фильтры, папки, перенос, подтверждения и редактор");
  }finally{await browser.close();}
}
