import {build} from "vite";
import {chromium,firefox} from "playwright";
import {strict as assert} from "node:assert";
import {readFile} from "node:fs/promises";
import path from "node:path";

const {output}=await build({logLevel:"error",publicDir:false,build:{write:false,rollupOptions:{input:"tests/dialog-panel.jsx"}}});
const js=output.find(x=>x.isEntry).fileName;
const css=output.filter(x=>x.fileName.endsWith(".css")).map(x=>'<link rel="stylesheet" href="/'+x.fileName+'">').join("");
const doc='<!doctype html><meta charset="utf-8">'+css+'<style>body{background:#171c20;padding:8px;--an-accent:#bbf075;--an-line:#3b444a;--an-panel:#1d242a;--an-ink:#f7f8fa}main{max-width:760px;margin:auto}</style><main></main><script type=module src="/'+js+'"></script>';
for(const engine of [chromium,firefox]){
  const browser=await engine.launch(engine===chromium?{args:["--use-fake-device-for-media-stream","--use-fake-ui-for-media-stream"]}:{firefoxUserPrefs:{"media.navigator.streams.fake":true,"media.navigator.permission.disabled":true}});
  try{
    const page=await browser.newPage({locale:"ru-RU",viewport:{width:1120,height:840}});
    const errors=[];
    page.on("console",m=>{if(m.type()==="error")console.log(m.text().slice(0,100));});
    page.on("requestfailed",r=>console.log("failed",r.url().slice(0,85)));
    page.on("pageerror",e=>{errors.push(e.name);console.log(e.message.slice(0,120),e.stack?.slice(0,220));});
    await page.route("**/*",route=>{
      const url=new URL(route.request().url()),name=url.pathname.slice(1);
      assert.equal(url.host,"dialog.test");
      if(!name)return route.fulfill({contentType:"text/html",body:doc});
      if(name==="fonts/manrope/Manrope-Regular.ttf")return route.fulfill({path:path.resolve("public",name)});
      const item=output.find(x=>x.fileName===name);
      if(!item)return route.abort();
      return route.fulfill({body:item.code??Buffer.from(item.source),contentType:name.endsWith(".js")?"text/javascript":name.endsWith(".css")?"text/css":"image/webp"});
    });
    const check=async fn=>page.waitForFunction(fn,undefined,{timeout:10000});
    const click=label=>page.getByRole("button",{name:label,exact:true}).first().click({timeout:5000});
    await page.goto("https://dialog.test/");
    await check(()=>document.querySelectorAll("article").length===2).catch(async e=>{console.log((await page.locator("body").innerText()).slice(0,150));throw e;});
    assert.equal(await page.locator("blockquote").count(),1);
    await click("Подтвердить прочтение");
    await check(()=>!document.body.innerText.includes("Подтвердить прочтение"));
    await page.locator("[data-dm-text]").fill("В пути :)");
    await click("Отправить");
    await check(()=>document.body.innerText.includes("В пути 🙂"));
    await page.locator('button[title="Стикеры"]').click();
    assert.equal(await page.locator(".dm-stickers .dm-art").count(),49);
    await page.locator(".dm-stickers button").nth(33).click();
    await check(()=>document.querySelector("article img")?.naturalWidth>0);
    for(const width of [1120,390,320]){
      await page.setViewportSize({width,height:820});
      await page.locator(".dm-flow").evaluate(el=>el.scrollTop=el.scrollHeight);
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      if(process.env.ALTNET_DIALOG_QA&&engine===chromium&&width!==320)await page.locator("main").screenshot({path:path.join(process.env.ALTNET_DIALOG_QA,"dialog-"+width+".png")});
    }
    await page.getByLabel("Найти в переписке").fill("в пути");
    await check(()=>document.querySelectorAll("article").length===1);
    await click("Действия с сообщением");
    await click("Закрепить");
    await page.getByLabel("Найти в переписке").fill("");
    await check(()=>document.querySelector("button[title=Закреплённые]").innerText.trim()==="1");
    await page.locator("button[title=Закреплённые]").click();
    await check(()=>document.querySelectorAll("article").length===1);
    await click("Действия с сообщением");
    await click("Изменить");
    await page.locator("[data-dm-text]").fill("Почти у цели");
    await click("Отправить");
    await check(()=>document.body.innerText.includes("Почти у цели"));
    await page.locator('button[title="Статус и история"]').click();
    await page.getByLabel("Статус",{exact:true}).fill("Играю");
    await page.getByLabel("Текст истории").fill("Вечером в Эфире");
    for(const width of [320,390,1120]){
      await page.setViewportSize({width,height:820});
      await check(()=>document.documentElement.scrollWidth<=innerWidth);
      if(process.env.AN_SHOTS)await page.locator(".dm-maker").screenshot({path:process.env.AN_SHOTS+"/"+engine.name()+"-story-"+width+".png"});
    }
    await page.locator(".dm-maker input[type=file]").setInputFiles({name:"unsupported.html",mimeType:"text/html",buffer:Buffer.from("<div>not media</div>")});
    await check(()=>document.body.innerText.includes("Проверьте формат"));
    await page.locator(".dm-maker input[type=file]").setInputFiles({name:"private.png",mimeType:"image/png",buffer:Buffer.from("placeholder")});
    await check(()=>document.body.innerText.includes("Фото · 1 КиБ")&&!document.body.innerText.includes("private.png"));
    await click("Фото · 1 КиБ");
    await click("Поделиться");
    await check(()=>document.body.innerText.includes("Обновление в очереди"));
    await page.locator('button[title="Статус и история"]').click();
    assert.equal(await page.getByLabel("Текст истории").inputValue(),"Вечером в Эфире");
    await click("Очистить");
    await check(()=>document.body.innerText.includes("Очистка в очереди"));
    await page.locator("summary").click();
    const art=await readFile("src/components/identity/stickers/bitty-1.webp");
    await page.locator('input[type="file"]').setInputFiles({name:"test.webp",mimeType:"image/webp",buffer:art});
    await check(()=>document.querySelector(".dm-custom img")?.naturalWidth>0);
    await click("Любимый стикер");
    await check(()=>document.querySelector('.dm-mini button[aria-pressed=true]'));
    await click("Переименовать");
    await page.getByLabel("Новое название набора").fill("Космическая смена");
    await click("Сохранить");
    await check(()=>document.querySelector(".dm-pack strong")?.textContent==="Космическая смена");
    for(const width of [320,390,1120]){
      await page.setViewportSize({width,height:820});
      await check(()=>document.documentElement.scrollWidth<=innerWidth);
      if(process.env.AN_SHOTS)await page.locator(".dm-custom").screenshot({path:process.env.AN_SHOTS+"/"+engine.name()+"-packs-"+width+".png"});
    }
    await page.locator('.dm-custom button[title="Прикрепить стикер"]').first().click();
    await check(()=>document.querySelector("output").textContent==="sticker.png");
    await click("GIF и анимации");
    await check(()=>[...document.querySelectorAll(".dm-shelf img")].filter(x=>x.naturalWidth>0).length===3);
    const shelf=page.locator(".dm-library");
    async function movement(){
      const clips=shelf.locator(".dm-shelf");
      const first=await clips.screenshot();
      await page.waitForTimeout(330);
      assert.ok(!first.equals(await clips.screenshot()),"Ожидалась смена кадров");
    }
    await movement();
    for(const width of [320,390,1120]){
      await page.setViewportSize({width,height:820});
      await check(()=>document.documentElement.scrollWidth<=innerWidth);
      if(process.env.AN_SHOTS)await shelf.screenshot({path:process.env.AN_SHOTS+"/"+engine.name()+"-"+width+".png"});
    }
    await shelf.getByRole("button",{name:"Стикеры",exact:true}).click();
    await check(()=>[...document.querySelectorAll(".dm-shelf img")].filter(x=>x.naturalWidth>0).length===3);
    await movement();
    if(process.env.AN_SHOTS)await shelf.screenshot({path:process.env.AN_SHOTS+"/"+engine.name()+"-animated.png"});
    await shelf.locator("input[type=checkbox]").uncheck();
    await check(()=>document.querySelectorAll(".dm-shelf canvas[data-ready=true]").length===3);
    await page.mouse.move(1,1);
    await shelf.evaluate(el=>Promise.all(el.getAnimations({subtree:true}).map(a=>a.finished.catch(()=>{}))));
    const frozen=await shelf.locator(".dm-shelf").screenshot();
    await page.waitForTimeout(330);
    assert.ok(frozen.equals(await shelf.locator(".dm-shelf").screenshot()));
    await shelf.locator("input[type=search]").fill("кот");
    await shelf.locator(".dm-shelf button").click();
    await check(()=>document.querySelector("output").textContent==="motion.gif");
    await click("GIF и анимации");
    for(const kind of ["Голосовое","Кружок"]){
      await page.locator("output").evaluate(el=>el.textContent="");
      await click(kind);
      await check(()=>document.body.innerText.includes("Стоп"));
      await page.waitForTimeout(1400);
      await click("Стоп");
      await check(()=>document.querySelector(".dm-record :is(video,audio)")?.readyState>0);
      await click("Воспроизвести");
      await check(()=>document.querySelector(".dm-record :is(video,audio)")?.currentTime>0);
      if(kind==="Голосовое"){
        await click("В текст · RU");
        await check(()=>document.querySelector(".dm-words [role=alert]"));
        assert.ok(!await page.locator(".dm-words p").count());
      }
      await click("Прикрепить запись");
      await check(()=>/^(voice\.(ogg|webm)|circle\.webm)$/.test(document.querySelector("output").textContent));
    }
    await click("Кружок");
    await check(()=>document.querySelector(".dm-self")?.srcObject?.getTracks().length===2);
    const tracks=await page.evaluateHandle(()=>document.querySelector(".dm-self").srcObject.getTracks());
    await click("Отменить");
    assert.ok(await tracks.evaluate(list=>list.every(t=>t.readyState==="ended")));
    await tracks.dispose();
    assert.equal(await page.locator(".dm-player").count(),0);
    assert.deepEqual(errors,[]);
    console.log(engine.name(),"queue / quote / read / sticker / search / pin / edit / local pack / mic / camera / 3 widths OK");
  }finally{await browser.close();}
}
