import {strict as assert} from "node:assert";
import {parseArgs} from "node:util";
import {chromium,firefox} from "playwright";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
for(const engine of [chromium,firefox]){
  const browser=await engine.launch();
  try{
    for(const width of [1440,390]){
      const p=await browser.newPage({viewport:{width,height:900},reducedMotion:"reduce"});
      const errors=[];
      p.on("pageerror",e=>errors.push(e.message));
      p.setDefaultTimeout(5000);
      await p.addInitScript(()=>{
        if(window!==window.top)return;
        localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');
        localStorage.setItem("altnet.sites.published.index.v1",JSON.stringify(["alpha","beta"].map(slug=>({slug,title:"Сайт "+slug,createdAt:1,updatedAt:2}))));
        for(const slug of ["alpha","beta"])localStorage.setItem("altnet.sites.published.site.v1:"+slug,"<h1>"+slug+"</h1>");
        Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{window.qaCopy=text;}}});
      });
      const button=(name,root=p)=>root.getByRole("button",{name,exact:true});
      const click=(...args)=>button(...args).click();
      const menu=async name=>{await click("Меню браузера");await click(name,p.locator("dialog[open]"));};
      await p.goto(url+"admin#section/browser");
      const home=p.locator(".bd-grid");
      await click("Загрузки",home);
      await click("Закрыть список загрузок");
      await p.getByLabel("Поиск на стартовой странице").fill(width===1440?"alpha":"  ALPHA  ");
      await click("Открыть со стартовой страницы");
      const frame=p.frameLocator(".browser-page-frame");
      await frame.getByText("alpha",{exact:true}).waitFor();
      await click("Добавить страницу в закладки");
      await menu("Копировать адрес");
      await p.waitForFunction(()=>window.qaCopy?.includes("alpha"));
      await click("Закрыть",p.getByRole("status"));
      await click("Новая вкладка");
      if(width===390)await click("Закладки",home);
      else await click("Закладки 1");
      await click("Изменить закладку Сайт alpha");
      await p.getByLabel("Название закладки").fill("Правка");
      await click("Отмена",p.locator("#browser-bookmarks"));
      await click("В новой вкладке Сайт alpha");
      await frame.getByText("alpha",{exact:true}).waitFor();
      const tabs=p.getByRole("tab");
      assert.equal(await tabs.count(),3);
      await menu("Сдвинуть влево");
      await click("Закрыть меню браузера");
      assert.equal(await tabs.nth(1).getAttribute("aria-selected"),"true");
      await tabs.nth(2).click();
      await p.locator(".bd-quick button").first().click();
      await frame.getByText("alpha",{exact:true}).waitFor();
      await click("Перевод сайтов");
      await click("Перевод сайтов Tor");
      await click("Закрыть настройки");
      await click("Закрыть настройки перевода");
      await click("Закладки 1");
      await click("Удалить закладку Сайт alpha");
      await p.getByText("Закладок пока нет.",{exact:true}).waitFor();
      await click("Закрыть закладки");
      let confirms=0;
      p.on("dialog",async d=>{
        if(d.type()!=="confirm"||!d.message().includes("локальную публикацию")){errors.push("unexpected dialog");await d.dismiss();}
        else if(++confirms===2)await d.accept();
        else await d.dismiss();
      });
      await menu("Удалить локальную публикацию");
      await frame.getByText("alpha",{exact:true}).waitFor();
      await menu("Удалить локальную публикацию");
      await p.waitForFunction(()=>!localStorage.getItem("altnet.sites.published.site.v1:alpha"));
      assert.equal(await p.evaluate(()=>localStorage.getItem("altnet.sites.published.site.v1:beta")),"<h1>beta</h1>");
      assert.equal(confirms,2);
      assert.deepEqual(errors,[]);
      console.log(engine.name(),width,"закладки, перенос вкладки и удаление копии");
      await p.close();
    }
  }finally{await browser.close();}
}
