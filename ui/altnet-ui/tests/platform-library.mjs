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
      const dlg=p.getByRole("dialog",{name:"Медиатека проекта"});
      const upload=dlg.getByLabel("Добавить файлы в медиатеку");
      const assets=dlg.locator("[aria-pressed]");
      const alt=dlg.getByLabel("Альтернативный текст");
      const search=dlg.getByLabel("Поиск изображений");
      const image=async color=>({
        name:"личное-имя.png",mimeType:"image/png",
        buffer:Buffer.from(await p.evaluate(color=>{
          const c=document.createElement("canvas");c.width=32;c.height=23;
          const ctx=c.getContext("2d");ctx.fillStyle=color;ctx.fillRect(0,0,c.width,c.height);
          return c.toDataURL().split(",")[1];
        },color),"base64")
      });
      const green=await image("#246848");
      await click("Медиатека проекта",side);
      await upload.setInputFiles([{...green,buffer:Buffer.from("not an image")},green,green,await image("#802931")]);
      await dlg.getByRole("alert").waitFor();
      assert.equal(await assets.count(),2);
      assert.ok(!(await assets.allInnerTexts()).some(name=>name.includes("личное-имя")));
      await assets.first().click();
      await dlg.getByLabel("Имя файла").fill("Кедр.png");
      await alt.fill("Лес на севере");
      await dlg.getByLabel("Подпись в медиатеке").fill("Летний день");
      await search.fill("несуществующий");await dlg.getByText("Совпадений нет").waitFor();
      await search.fill("ЛЕТНИЙ");assert.equal(await assets.count(),1);
      await click("Закрыть медиатеку",dlg);await dlg.waitFor({state:"detached"});
      await addWidget("img");await click("Выбрать из медиатеки",side);
      await search.fill("Кедр");await assets.first().click();
      assert.equal(await alt.inputValue(),"Лес на севере");
      await click("Вставить изображение",dlg);
      await dlg.waitFor({state:"detached"});
      await project();await click("Медиатека проекта",side);
      await search.fill("Кедр");
      const del=btn("Удалить из медиатеки",dlg);
      await confirm(del,false,/Удалить изображение/);assert.equal(await assets.count(),1);
      await confirm(del,true,/Удалить изображение/);await dlg.getByText("Совпадений нет").waitFor();
      await click("Закрыть медиатеку",dlg);
      const [file]=await Promise.all([p.waitForEvent("download"),click("Скачать JSON",side)]);
      const d=JSON.parse(await readFile(await file.path())).document;
      assert.equal(d.mediaLibrary.length,1);
      const copy=d.blocks.find(b=>b.type==="img"&&b.alt==="Лес на севере");
      assert.ok(copy?.src.startsWith("data:image/png;base64,"));
      assert.equal(copy.mediaCaption,"Летний день");
      const preview=async target=>{
        const [live]=await Promise.all([p.context().waitForEvent("page"),target.click()]);
        await live.waitForLoadState("domcontentloaded");
        const stage=live.locator("#stage");
        assert.equal(await stage.getAttribute("sandbox"),"allow-scripts");
        await live.frameLocator("#stage").locator('img[alt="Лес на севере"]').waitFor({timeout:8000});
        assert.ok(await live.evaluate(()=>!window.opener));
        await live.close();
      };
      await preview(btn("Live-предпросмотр",side));
      if(width===390)await click("Свернуть инструменты",side);
      await p.locator('summary[aria-label="Экспорт и настройки"]').click();
      await preview(btn("Открыть предпросмотр"));
      if(width===1440){
        await p.locator('button[title="Структура"]').click();
        await click("✕");
        await btn("✕").waitFor({state:"detached"});
      }
      assert.deepEqual(errors,[]);
      await p.close();console.log(engine.name(),width,"OK");
    }
  }finally{await browser.close();}
}
