import {strict as assert} from "node:assert";
import {parseArgs} from "node:util";
import {chromium,firefox} from "playwright";
import {readFile} from "node:fs/promises";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
for(const engine of [chromium,firefox]){
  const browser=await engine.launch();
  try{
    for(const width of [1440,390]){
      const p=await browser.newPage({viewport:{width,height:900},reducedMotion:"reduce"});
      const errors=[];
      p.on("pageerror",e=>errors.push(e.message));
      p.setDefaultTimeout(5800);
      p.setDefaultNavigationTimeout(16000);
      await p.addInitScript(()=>window===window.top&&localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]'));
      const btn=(name,root=p)=>root.getByRole("button",{name,exact:true});
      const click=(name,root)=>btn(name,root).click();
      const confirm=async(target,accept,expected)=>{
        const answer=p.waitForEvent("dialog").then(async d=>{
          const message=d.message();
          await(accept?d.accept():d.dismiss());
          assert.match(message,expected);
        });
        await Promise.all([answer,target.click()]);
      };
      await p.goto(url+"admin#section/builder");
      const side=p.locator(".builder-sidebar");
      const menu=btn("Открыть панель виджетов");
      if(width===390)await menu.click();
      const pages=side.locator('[aria-label="Страницы сайта"]');
      const project=async()=>{
        if(await menu.isVisible())await menu.click();
        await click("Проект",side);
        await pages.waitFor();
      };
      const addWidget=async type=>{
        await click("Виджеты",side);
        const idx=await p.evaluate(async type=>{
          const {groupsWithItems}=await import("/src/screens/SiteBuilder/palette/blocksMeta.ts");
          return groupsWithItems().flatMap(g=>g.items).filter(m=>m.type!=="unsupported").findIndex(m=>m.type===type);
        },type);
        assert.ok(idx>=0,type);
        await side.locator('.studio-widgets button[draggable="true"]').nth(idx).click();
        await side.locator("#inspector-panel").waitFor();
      };
      await project();
      const title=pages.getByLabel("Название текущей страницы"),next=pages.getByLabel("Название новой страницы");
      const address=pages.getByLabel("Адрес текущей страницы");
      const current=pages.locator('[aria-current="page"]');
      const list=pages.locator("ul button");
      const revisions=side.locator('[aria-label="Сохранённые версии"]');
      const save=async name=>{
        await revisions.getByLabel(/Название версии/).fill(name);
        await click("Сохранить версию",revisions);
        await revisions.getByText(name,{exact:true}).waitFor();
      };
      assert.ok(await address.isDisabled());
      assert.ok(await btn("Удалить",pages).isDisabled());
      await title.fill("Север");
      await save("Исходная");
      await click("Добавить",pages);
      await pages.getByText("Введите название новой страницы.").waitFor();
      await next.fill("Карта");await click("Добавить",pages);
      assert.equal(await list.count(),2);
      assert.equal(await title.inputValue(),"Карта");
      const setPath=async value=>{await address.fill(value);await click("Изменить адрес",pages);};
      await setPath("../test.html");
      await pages.getByRole("alert").waitFor();
      await setPath("index.html");
      await pages.getByText(/уже используется/).waitFor();
      await setPath("map.html");
      assert.match(await current.textContent(),/map\.html/);
      await pages.getByText("Данные записи").click();
      await pages.getByLabel("Тип материала").selectOption("post");
      await pages.getByLabel("Автор",{exact:true}).fill("Борей");
      const key=pages.getByLabel("Ключ нового поля");
      await key.fill("плохой ключ");
      assert.ok(await btn("Добавить поле",pages).isDisabled());
      await key.fill("subtitle");await click("Добавить поле",pages);
      await pages.getByLabel("subtitle",{exact:true}).fill("В пути");
      await key.fill("subtitle");assert.ok(await btn("Добавить поле",pages).isDisabled());
      await next.fill("Копия");await click("Дублировать",pages);
      assert.equal(await list.count(),3);
      await pages.getByText("Данные записи").click();
      assert.equal(await pages.getByLabel("subtitle",{exact:true}).inputValue(),"В пути");
      await click("Удалить поле subtitle",pages);
      assert.equal(await pages.getByLabel("subtitle",{exact:true}).count(),0);
      await confirm(btn("Удалить",pages),false,/Удалить страницу/);
      assert.equal(await list.count(),3);
      await confirm(btn("Удалить",pages),true,/Удалить страницу/);
      assert.equal(await list.count(),2);
      await list.filter({hasText:"Карта"}).click();
      await pages.getByText("Данные записи").click();
      assert.equal(await pages.getByLabel("subtitle",{exact:true}).inputValue(),"В пути");
      const [download]=await Promise.all([p.waitForEvent("download"),click("Скачать JSON",side)]);
      const buffer=await readFile(await download.path());
      assert.equal(JSON.parse(buffer).format,"altnet.sitebuilder.document");
      const reset=btn("Сбросить",side);
      await confirm(reset,false,/Сбросить текущую/);
      assert.equal(await title.inputValue(),"Карта");
      await confirm(reset,true,/Сбросить текущую/);
      assert.equal(await list.count(),2);
      const restore=btn("Восстановить",revisions);
      await confirm(restore,false,/Восстановить все/);
      assert.equal(await list.count(),2);
      await confirm(restore,true,/Восстановить все/);
      await revisions.getByText("Версия восстановлена.").waitFor();
      assert.equal(await list.count(),1);
      assert.equal(await title.inputValue(),"Север");
      await confirm(btn("Удалить",revisions),false,/Удалить эту сохранённую/);
      await confirm(btn("Удалить",revisions),true,/Удалить эту сохранённую/);
      await revisions.getByText("Сохранённых версий пока нет.").waitFor();
      for(const yes of [false,true]){
        const [picker]=await Promise.all([p.waitForEvent("filechooser"),click("Импорт JSON",side)]);
        const answer=p.waitForEvent("dialog").then(async d=>{
          const message=d.message();await(yes?d.accept():d.dismiss());assert.match(message,/Импортировать JSON/);
        });
        await picker.setFiles({name:"copy.json",mimeType:"application/json",buffer});
        await answer;
        if(yes)await list.nth(1).waitFor();
        assert.equal(await list.count(),yes?2:1);
      }
      assert.equal(await title.inputValue(),"Карта");
      const check=side.getByText(/^Проверки \(/).locator("../..");
      const shown=await check.locator("ul").count();
      await check.getByRole("button").click();assert.notEqual(await check.locator("ul").count(),shown);
      await check.getByRole("button").click();assert.equal(await check.locator("ul").count(),shown);
      const template=side.locator("details").filter({has:side.page().getByText("Шаблоны сайта",{exact:true})});
      await template.locator("summary").first().click();
      await template.getByLabel("Тип нового шаблона").selectOption("section");
      await template.getByLabel("Имя нового шаблона").fill("Полюс");
      await click("Создать шаблон",template);
      await pages.getByLabel("Название шаблона").waitFor();
      await addWidget("heading");await project();
      await list.first().click();
      if(!await template.evaluate(n=>n.open))await template.locator("summary").first().click();
      const blocks=async()=>{
        const [file]=await Promise.all([p.waitForEvent("download"),click("Скачать JSON",side)]);
        return JSON.parse(await readFile(await file.path())).document.blocks;
      };
      const before=await blocks();
      await click("Вставить копию",template);
      const inserted=await blocks();
      assert.ok(inserted.length>before.length);
      assert.equal(new Set(inserted.map(b=>b.id)).size,inserted.length);
      assert.ok(inserted.slice(before.length).some(b=>b.type==="heading"));
      await click("Секция · Полюс",template);
      await confirm(btn("Удалить шаблон",template),false,/Удалить шаблон/);
      await confirm(btn("Удалить шаблон",template),true,/Удалить шаблон/);
      assert.equal(await btn("Секция · Полюс",template).count(),0);
      await list.first().click();
      assert.deepEqual(await blocks(),inserted);
      assert.equal(await list.count(),2);
      assert.deepEqual(errors,[]);
      await p.close();console.log(engine.name(),width,"OK");
    }
  }finally{await browser.close();}
}
