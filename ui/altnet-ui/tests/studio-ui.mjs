import assert from "node:assert/strict";
import {join} from "node:path";
import {chromium,firefox} from "playwright";

const url=process.env.ALTNET_STUDIO_URL||"http://127.0.0.1:5187/";
for(const engine of [chromium,firefox]){
  const browser=await engine.launch(engine===chromium?{executablePath:process.env.DESIGN_BROWSER}:{});
  try {
    for(const width of [1366,390,320,768,1024]){
      const mobile=width<768;
      const page=await browser.newPage({viewport:{width,height:mobile?844:840},locale:"ru-RU",hasTouch:mobile,reducedMotion:"reduce"});
      const errors=[];
      page.setDefaultTimeout(13000);
      page.on("pageerror",e=>errors.push(e.message));
      page.on("console",e=>{if(e.type()==="error")console.error(e.text().slice(0,200))});
      try{
        await page.route("**/src/main.tsx*",async route=>{
          const main=await (await route.fetch()).text();
          const dep=name=>main.match(new RegExp('["\'](/[^"\']*/'+name+'\\.js[^"\']*)["\']'))[1];
          await route.fulfill({contentType:"text/javascript",body:`
            import React from "${dep("react")}";
            import dom from "${dep("react-dom_client")}";
            import "/src/index.css";
            import "/src/workspaceAppearance.css";
            import Studio from "/src/screens/SiteBuilder.tsx";
            document.documentElement.dataset.appearance="${mobile?"folio":"pulse"}";
            document.documentElement.dataset.accent="${mobile?"violet":"mint"}";
            localStorage.setItem("altnet.sitebuilder.v1",JSON.stringify({title:"Острова Севера",blocks:[]}));
            dom.createRoot(document.getElementById("root")).render(React.createElement(Studio,{onClose:()=>{}}));
          `});
        });
        await page.goto(url);
        const root=page.locator(".altnet-builder");
        await root.waitFor();
        await page.getByTitle("Добавить секцию",{exact:true}).first().waitFor();
        assert.equal(await root.getAttribute("data-editor-theme"),mobile?"light":"dark");
        const click=loc=>mobile?loc.tap():loc.click();
        const button=name=>page.getByRole("button",{name,exact:true});
        const shot=async label=>{
          if(process.env.ALTNET_SHOTS)await page.screenshot({path:join(process.env.ALTNET_SHOTS,label+"-"+engine.name()+"-"+width+".png")});
        };
        await click(page.getByTitle("Добавить секцию",{exact:true}).first());
        await click(page.getByRole("button",{name:/^CSS Grid/}));
        await page.locator('[data-layout-preview="2-1-1"]').first().waitFor();
        await page.evaluate(()=>document.fonts.ready);
        await page.locator(".sb-preset-rows select").selectOption("2");
        const cells=await page.locator('[data-layout-preview="2-1-1"] span').evaluateAll(nodes=>nodes.map(el=>[el.clientWidth,el.clientHeight,getComputedStyle(el).backgroundColor]));
        assert.equal(cells.length,6);
        assert.ok(cells[0][0]>cells[1][0] && cells.every(c=>c[1]>0 && c[2]!=="rgba(0, 0, 0, 0)"));
        await shot("layouts");
        if(mobile)await click(button("Открыть панель виджетов"));
        await shot("studio");
        for(const box of [".builder-topbar",".builder-sidebar",".studio-stage"]){
          const [view,total]=await page.locator(box).evaluate(el=>[el.clientWidth,el.scrollWidth]);
          assert.ok(view>0 && total<=view+1,[box,view,total].join(" "));
        }
        await click(button("Проект"));
        await click(button("Слои"));
        await click(button("Виджеты"));
        await click(page.locator(".studio-group [draggable=true]").first());
        await button("Все виджеты").waitFor();
        await page.locator(".builder-inspector").first().waitFor();
        assert.equal(await page.locator("[data-layout-preview]").count(),0);
        const device=mobile?"Телефон":width<=1024?"Планшет":"ПК";
        assert.equal(await page.locator(".builder-inspector").getByRole("button",{name:device,exact:true}).getAttribute("aria-pressed"),"true");
        await shot("inspector");
        if(mobile)await click(button("Свернуть инструменты"));
        await click(page.locator(".builder-theme-toggle"));
        assert.equal(await root.getAttribute("data-editor-theme"),mobile?"dark":"light");
        await click(page.locator(".studio-more summary"));
        await button("Экспорт HTML").waitFor();
        await click(button("Тема приложения"));
        assert.equal(await root.getAttribute("data-editor-theme"),mobile?"light":"dark");
        await click(button("Отменить изменение"));
        await click(button("Вернуть изменение"));
        if([1366,390].includes(width)){
          if(mobile)await click(button("Открыть панель виджетов"));
          await click(button("Все виджеты"));
          await click(page.getByRole("button",{name:/^Готовые сайты · 24(?:\s*↗)?$/}));
          const dialog=page.getByRole("dialog",{name:"Галерея готовых сайтов"});
          await click(dialog.getByRole("button",{name:/^Тихий север/}));
          const preview=page.frameLocator('iframe[title="Предпросмотр: Тихий север"]');
          await preview.locator("h1").first().waitFor();
          await click(dialog.getByRole("button",{name:"Создать проект из шаблона"}));
          await dialog.waitFor({state:"hidden"});
          if(mobile)await click(button("Свернуть инструменты"));
          await page.locator(".studio-sheet [data-canvas-block]").first().waitFor();
          await page.evaluate(()=>document.fonts.ready);
          await shot("north");
          const contact=page.locator(".studio-sheet .sb-btn").filter({hasText:"Контакты"}).first();
          assert.equal(await contact.evaluate(el=>{
            const range=document.createRange();
            range.selectNodeContents(el);
            return new Set(Array.from(range.getClientRects(),r=>Math.round(r.top))).size;
          }),1);
          await click(page.locator(".studio-more summary"));
          const [download]=await Promise.all([page.waitForEvent("download"),click(button("Экспорт HTML"))]);
          assert.ok(download.suggestedFilename().endsWith(".html"));
          assert.equal(await download.failure(),null);
          if(mobile)await click(button("Открыть панель виджетов"));
          await click(button("Проект"));
          await page.getByRole("region",{name:"Проекты сайтов"}).waitFor();
        }
        assert.deepEqual(errors,[]);
        console.log(engine.name(),width,"ok");
      }catch(err){
        console.error(engine.name(),width,errors);
        if(process.env.ALTNET_SHOTS)await page.screenshot({path:join(process.env.ALTNET_SHOTS,"failure.png")});
        throw err;
      }finally{await page.close();}
    }
  }finally{await browser.close();}
}
