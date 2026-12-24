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
      p.setDefaultTimeout(5800);
      p.setDefaultNavigationTimeout(16000);
      await p.addInitScript(()=>window===window.top&&localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]'));
      const btn=(name,root=p)=>root.getByRole("button",{name,exact:true});
      const click=(name,root)=>btn(name,root).click();
      await p.route("**/*",route=>route.request().url().startsWith(url)&&route.request().method()==="GET"?route.continue():route.abort());
      await p.goto(url+"admin#section/builder");
      const side=p.locator(".builder-sidebar");
      const menu=btn("Открыть панель виджетов");
      if(width===390)await menu.click();
      const addWidget=async type=>{
        if(await btn("Все виджеты",side).isVisible())await click("Все виджеты",side);
        else await click("Виджеты",side);
        const idx=await p.evaluate(async type=>{
          const {groupsWithItems}=await import("/src/screens/SiteBuilder/palette/blocksMeta.ts");
          return groupsWithItems().flatMap(g=>g.items).filter(m=>m.type!=="unsupported").findIndex(m=>m.type===type);
        },type);
        assert.ok(idx>=0,type);
        await side.locator('.studio-widgets button[draggable="true"]').nth(idx).click();
        await side.locator("#inspector-panel").waitFor();
      };
      const panel=side.locator("#inspector-panel");
      const widget=async (type,configure)=>{
        if(await menu.isVisible())await menu.click();
        await addWidget(type);
        await side.locator("#inspector-tab-content").click();
        const id=await side.locator(".builder-inspector div[title]").first().getAttribute("title");
        if(configure)await configure();
        if(width===390)await click("Свернуть инструменты");
        const block=p.locator('[data-styled-block="'+id+'"]').first();
        await block.waitFor();
        return block;
      };
      const accordion=await widget("accordion");
      const panels=accordion.locator("button[aria-expanded]");
      await panels.nth(1).click();
      assert.ok(!await btn("Свернуть инструменты").isVisible());
      assert.equal(await panels.nth(1).getAttribute("aria-expanded"),"true");
      assert.equal(await panels.first().getAttribute("aria-expanded"),"false");
      await panels.nth(1).click();
      assert.equal(await panels.nth(1).getAttribute("aria-expanded"),"false");
      const tabs=await widget("tabs");
      const choices=tabs.getByRole("tab");
      await choices.nth(1).click();
      assert.match(await tabs.getByRole("tabpanel").innerText(),/вкладки 2/);
      await choices.first().click();
      assert.match(await tabs.getByRole("tabpanel").innerText(),/вкладки 1/);
      for(const type of ["carousel","mediacarousel","slides"]){
        const block=await widget(type,async()=>{
          if(type!=="slides"){
            for(const title of ["Слайд 1","Слайд 2"]){
              await click("Добавить слайд",panel);
              await panel.getByText("Подпись",{exact:true}).last().locator("..").locator("input").fill(title);
            }
          }
        });
        const suffix=type==="mediacarousel"?" слайд":"";
        await block.getByText("Слайд 1",{exact:true}).first().waitFor();
        await click("Следующий"+suffix,block);
        await block.getByText("Слайд 2",{exact:true}).first().waitFor();
        await click("Предыдущий"+suffix,block);
        await block.getByText("Слайд 1",{exact:true}).first().waitFor();
      }
      const rating=await widget("rating",async()=>{await panel.getByLabel("Только просмотр").uncheck();});
      const slider=rating.getByRole("slider");
      await click("2 из 5",rating);
      assert.equal(await slider.getAttribute("aria-valuenow"),"2");
      await slider.press("ArrowRight");
      assert.equal(await slider.getAttribute("aria-valuenow"),"3");
      const list=await widget("videoplaylist",async()=>{
        for(const n of [1,2]){
          await click("Добавить видео",panel);
          await panel.getByText("Название",{exact:true}).last().locator("..").locator("input").fill("Серия "+n);
          await panel.getByText("Адрес видео",{exact:true}).last().locator("..").locator("input").fill("altfs://local/"+n);
        }
      });
      for(const n of [2,1]){
        await click("Серия "+n,list);
        assert.equal(await list.locator("button[aria-pressed=true]").innerText(),"Серия "+n);
      }
      const search=await widget("search");
      const field=search.getByRole("searchbox");
      const found=search.getByRole("status");
      const origin=p.url();
      assert.equal(await search.getByRole("search").getAttribute("action"),null);
      await field.fill("СЕРИЯ 2");await click("Искать",search);
      assert.match(await found.innerText(),/блок 1 из 1/);
      await field.fill("пустой-запрос-717");await field.press("Enter");
      assert.match(await found.innerText(),/ничего не найдено/);
      assert.equal(p.url(),origin);
      if(width===1440){
        await p.setViewportSize({width:820,height:900});
        const testimonials=await widget("testimonials");
        const strip=testimonials.locator("figure").first().locator("..");
        assert.ok(await strip.evaluate(el=>el.scrollWidth>el.clientWidth));
        await click("›",testimonials);
        const settled=async forward=>p.waitForFunction(({el,forward})=>forward?el.scrollLeft>100:el.scrollLeft<2,
          {el:await strip.elementHandle(),forward});
        await settled(true);await click("‹",testimonials);await settled(false);
      }
      assert.deepEqual(errors,[]);
      await p.close();console.log(engine.name(),width,"OK");
    }
  }finally{await browser.close();}
}
