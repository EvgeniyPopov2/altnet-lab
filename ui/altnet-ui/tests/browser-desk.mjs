import {chromium,firefox} from "playwright";
import assert from "node:assert/strict";
import {join} from "node:path";
const origin=process.env.BROWSER_ORIGIN||"http://127.0.0.1:5179";
if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin))throw Error("Нужен изолированный тестовый клиент");
const work=process.env.BROWSER_EVIDENCE;
for(const engine of [chromium,firefox]){
 const browser=await engine.launch();
 try{
  for(const width of [1380,390,320,834]){
    const ctx=await browser.newContext({viewport:{width,height:width<600?844:920}});
    const page=await ctx.newPage(),out=[],errors=[];
    page.setDefaultTimeout(9000);
    page.on("pageerror",e=>errors.push(e.message));
    page.on("console",msg=>{if(msg.type()==="error")console.error(msg.text().slice(0,180));});
    await ctx.route("**/*",route=>{
      const url=route.request().url();
      if(/^https?:/.test(url)&&new URL(url).origin!==origin){if(!["ff.kis.v2.scr.kaspersky-labs.com","gc.kis.v2.scr.kaspersky-labs.com"].includes(new URL(url).hostname))out.push(new URL(url).hostname);return route.abort();}
      return route.continue();
    });
    const button=name=>page.getByRole("button",{name,exact:true});
    const addr=page.getByRole("textbox",{name:"Адрес сайта",exact:true});
    const go=async value=>{await addr.fill(value);await addr.press("Enter");};
    const shot=async label=>{if(work&&engine===chromium)await page.screenshot({path:join(work,label+"-"+width+".png"),animations:"disabled"});};
    const menu=async name=>{await button("Меню браузера").click();await button(name).click();};
    try{
      await page.goto(origin+"/#section/browser");
      await page.locator(".bd-grid").waitFor();
      await page.evaluate(()=>document.fonts.ready);
      await shot("home");
      for(const selector of [".browser-tab-strip",".browser-home",".browser-viewport",".browser-workspace"]){
        assert(await page.locator(selector).evaluate(el=>el.scrollWidth<=el.clientWidth+1),selector+" "+width);
      }
      const root=await page.evaluate(async()=>{
        const {createSitePackage}=await import("/src/core/sites/ipfsSitePackage.ts");
        const {cacheVerifiedSite,readCachedSite}=await import("/src/core/sites/ipfsSiteCache.ts");
        const {root,car}=await createSitePackage("Арктика",[{path:"index.html",title:"Polar station",
          html:'<style>body{background:#fcf8ec;color:#193e41;font:21px Georgia;margin:9% auto;width:80%}h1{font-size:2em}</style><h1>Welcome to our website</h1><p>The weather is beautiful today.</p><code>Hello world</code><script>window.alert("unsafe")</script><img src="https://invalid.example/pixel">'}]);
        await cacheVerifiedSite(car,root,"anon");
        if(await readCachedSite(root,"fast"))throw Error("Чужая копия");
        return root;
      });
      await button("Загрузки браузера").click();
      await page.locator(".bd-downloads .bd-item button").click();
      const frame=page.frameLocator(".browser-page-frame");
      await frame.getByText("Welcome to our website").waitFor();
      assert.equal(await addr.inputValue(),"ipfs://"+root);
      await button("Добавить страницу в закладки").click();
      await button("Закладки 1").click();
      await button("Изменить закладку Polar station").click();
      await page.getByLabel("Название закладки").fill("Полярная станция");
      await page.getByLabel("Папка закладки").fill("Экспедиции");
      await button("Сохранить").click();
      await page.getByLabel("Папки закладок").selectOption("Экспедиции");
      await page.getByLabel("Поиск закладок").fill("Станц");
      await button("Изменить закладку Полярная станция").waitFor();
      await shot("bookmarks");
      await button("Закрыть закладки").click();
      await menu("Закрепить вкладку");
      assert.equal(await page.locator(".browser-tab--active .browser-tab-close").count(),0);
      await menu("Дублировать");
      await page.locator(".browser-tab--active .browser-tab-close").click();
      await menu("Вернуть закрытую вкладку");
      assert.equal(await page.getByRole("tab").count(),3);
      await menu("История и приватность");
      const privacy=page.getByRole("dialog",{name:"История и приватность"});
      await privacy.waitFor();
      assert(await privacy.evaluate(d=>d.scrollWidth<=d.clientWidth+1));
      await shot("privacy");
      await button("Очистить историю вкладок").click();
      await button("История вкладок очищена").waitFor();
      await button("Закрыть настройки").click();
      if(width===1380||width===390){
        await button("Перевод сайтов").click();
        await page.getByLabel("Автоперевод сайтов Alt и IPFS").check();
        await page.getByText("Переведено · Русский",{exact:true}).waitFor({timeout:30000});
        const text=await frame.locator("h1").innerText();
        assert.match(text,/Добро пожаловать/i);
        assert.equal(await frame.locator("code").innerText(),"Hello world");
        assert.equal(await frame.locator("img").getAttribute("src"),null);
        assert.equal(await frame.locator("script").count(),1);
        await shot("translated");
        const [separate]=await Promise.all([ctx.waitForEvent("page"),page.getByRole("link",{name:"Открыть во вкладке браузера"}).click()]);
        const viewer=separate.frameLocator("iframe");
        await viewer.getByText("Welcome to our website").waitFor();
        await separate.getByLabel("Перевод в этой вкладке").selectOption("ru");
        await viewer.getByText(/Добро пожаловать/i).waitFor({timeout:30000});
        await separate.close();
        await button("Показать оригинал").click();
        await frame.getByText("Welcome to our website").waitFor();
        if(width===1380){
          await page.route("**/translation/enru-vocab.bin",r=>r.fulfill({body:"bad"}));
          await button("Перевести").click();
          await page.getByText(/Показан оригинал/).waitFor();
          await frame.getByText("Welcome to our website").waitFor();
          await page.unroute("**/translation/enru-vocab.bin");
        }
        await button("Новая вкладка").click();
        await go("ipld://"+root);
        await frame.getByText(/Добро пожаловать/i).waitFor({timeout:30000});
        await page.getByLabel("Язык перевода").selectOption("en");
        await page.evaluate(()=>{
          localStorage.setItem("altnet.sites.published.index.v1",JSON.stringify([{slug:"hello",title:"Привет",createdAt:1,updatedAt:2}]));
          localStorage.setItem("altnet.sites.published.site.v1:hello","<h1>Сегодня хорошая погода.</h1>");
        });
        await go("hello");
        await frame.getByText(/weather/i).waitFor({timeout:30000});
        await page.reload();
        await button("Перевод сайтов").click();
        assert.equal(await page.getByLabel("Язык перевода").inputValue(),"en");
        assert(await page.getByLabel("Автоперевод сайтов Alt и IPFS").isChecked());
        await button("Закладки 1").waitFor();
        await page.evaluate(async()=>{await (await import("/src/core/settings/profile.ts")).setPrivacyProfile("fast");});
        await button("Закладки 0").waitFor();
        await button("Перевод сайтов").click();
        assert(!await page.getByLabel("Автоперевод сайтов Alt и IPFS").isChecked());
        await button("Загрузки браузера").click();
        await page.getByText("Здесь появятся сохранённые пакеты сайтов.").waitFor();
      }
    if(width===1380){
      await page.goto(origin+"/#section/profile");
      await page.locator('[data-identity-state=absent]').waitFor();
      await page.locator('[data-identity-open="register"]:visible').click();
      const password=crypto.randomUUID();
      const registration={name:"Ветер",callsign:"Ветер-1",fastName:"Лёд",fastCallsign:"Станция-5",deviceName:"Стенд",password,confirmPassword:password};
      for(const [key,value] of Object.entries(registration)){
        await page.locator('[data-identity-field="'+key+'"]:visible').fill(value);
      }
      await page.locator('[data-identity-action="register"]:visible').click();
      await page.locator('[data-identity-state="unlocked"]').waitFor({timeout:30000});
      await page.getByText("Показать код восстановления",{exact:true}).click();
      await page.getByRole("checkbox",{name:"Я сохранил копию и код отдельно"}).check();
      await page.locator('[data-identity-action="backup-done"]:visible').click();
      const sections=await page.locator("[data-platform-browser]").click().then(async()=>{
        await page.locator(".bd-grid").waitFor();
        return page.locator("[data-bd-route]").evaluateAll(els=>els.map(e=>e.dataset.bdRoute));
      });
      assert.equal(sections.length,13);
      for(const section of sections){
        await page.locator('[data-bd-route="'+section+'"]').click();
        const media={music:"Музыка",clips:"Клипы",playlists:"Плейлисты"}[section];
        if(section==="builder"){await page.getByTitle("Закрыть конструктор").click();continue;}
        await page.locator(".browser-workspace").waitFor({state:"detached"});
        await page.locator('[data-section="'+(media&&section!=="music"?"video":section)+'"]').first().waitFor();
        if(media)await page.locator('[data-video-tab="'+media+'"][aria-current="page"]').waitFor();
        if(section==="messages"||section==="servers")await page.getByTitle("Назад к разделам").click();
        await page.locator("[data-platform-browser]").click();
      }
      await page.locator(".browser-new-tab").click();
      await go("example.org");
      await page.getByText("example.org",{exact:true}).waitFor();
      assert.equal(await page.locator("[data-tor-open]").count(),0);
      await button("Отмена").click();
      await go("https://example.invalid/");
      await page.getByText("Сетевой запрос не выполнялся.",{exact:false}).waitFor();
      await button("Отмена").click();
      await page.locator('[data-bd-route="profile"]').click();
      await page.locator('[data-identity-action="lock"]:visible').click();
      await page.locator('[data-identity-state="locked"]').waitFor();
      await page.locator(".browser-workspace").waitFor({state:"detached"});
      await page.locator("[data-platform-browser]").click();
      await page.getByText("Для доступа к браузеру откройте профиль.").waitFor();
      assert.equal(await page.locator(".browser-tab").count(),0);
      console.log(engine.name(),"13 разделов, блокировка и отсутствие прямого запроса OK");
    }
      assert.deepEqual(errors,[]);assert.deepEqual(out,[]);
      console.log(engine.name(),width,"OK");
    }catch(error){
      console.error(engine.name(),width,(await page.locator("body").innerText()).slice(-620),errors);
      await shot("error");throw error;
    }finally{await ctx.close();}
  }
 }finally{await browser.close();}
}
