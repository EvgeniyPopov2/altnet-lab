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
      const tab=name=>side.locator("#inspector-tab-"+name).click();
      const expand=async name=>{
        const summary=panel.locator("summary").filter({hasText:name}).first();
        const details=summary.locator("..");
        if(!await details.evaluate(e=>e.open))await summary.click();
        return details;
      };
      await addWidget("p");await tab("content");
      const paragraph=panel.locator("textarea").first();
      await paragraph.fill("Выделенный фрагмент");
      await paragraph.press("Control+a");
      await click("Полужирный",panel);
      const canvas=p.locator("[data-styled-block]").filter({hasText:"Выделенный фрагмент"}).last();
      await canvas.waitFor({state:"attached"});
      const links=await expand("Ссылка для выделенного текста");
      await links.locator("input").fill("#part");
      await click("Установить ссылку",links);
      await canvas.locator('a[href="#part"]').waitFor({state:"attached"});
      await click("Убрать ссылку",links);
      assert.equal(await canvas.locator("a").count(),0);
      assert.equal(await paragraph.inputValue(),"Выделенный фрагмент");
      const four=async(link,reset,root=panel)=>{
        const toggle=btn(link,root);
        const fields=toggle.locator("xpath=ancestor::fieldset[1]").locator("input[type=number]");
        assert.equal(await fields.count(),4,link);
        if(await toggle.getAttribute("aria-pressed")!=="true")await toggle.click();
        await fields.first().fill("17");
        const values=()=>fields.evaluateAll(inputs=>inputs.map(i=>i.value));
        assert.deepEqual(await values(),Array(4).fill("17"));
        await toggle.click();await fields.last().fill("26");
        assert.deepEqual(await values(),["17","17","17","26"]);
        await click(reset,root);
        assert.deepEqual(await values(),Array(4).fill(""));
      };
      await tab("advanced");
      for(const name of ["Внутренний отступ","Внешний отступ"])
        await four(name+" — связать стороны",name+" — сбросить");
      const transform=await expand("Трансформация");
      await click("При наведении",transform);
      const mode=transform.locator("select").first();
      await mode.selectOption("on");
      const first=transform.locator("input[type=number]").first();
      await first.fill("9");
      await click("Обычное",transform);assert.equal(await mode.inputValue(),"");
      await click("При наведении",transform);assert.equal(await first.inputValue(),"9");
      await click("Сбросить трансформацию",transform);assert.equal(await mode.inputValue(),"");
      const enter=await expand("Появление при прокрутке");
      const effect=enter.getByLabel("Анимация появления");
      const active=await effect.locator("option").evaluateAll(options=>options.find(o=>o.value&&o.value!=="none").value);
      await effect.selectOption(active);
      await click("Показать анимацию",enter);
      await enter.getByText(/уменьшение движения/).waitFor();
      await tab("style");
      await four("Стороны рамки — связать","Стороны рамки — сбросить");
      await four("Углы блока — связать","Углы блока — сбросить");
      const classes=await expand("Общие классы сайта");
      const create=btn("Перенести оформление блока в класс",classes);
      const newName=classes.getByPlaceholder("article-title");
      const editor=classes.locator(".sb-class-editor");
      for(const name of ["primary","secondary"]){
        await newName.fill(name);await create.click();
        await editor.locator("legend").first().filter({hasText:name}).waitFor();
        await newName.fill(name);assert.ok(await create.isDisabled());
      }
      const change=editor.getByLabel("Название класса");
      await change.fill("primary");assert.ok(await btn("Переименовать",editor).isDisabled());
      await change.fill("headline");await click("Переименовать",editor);
      const order=()=>classes.locator("select").first().locator("option").allTextContents();
      assert.deepEqual((await order()).slice(1),["primary","headline"]);
      await click("Ниже приоритет",editor);
      assert.deepEqual((await order()).slice(1),["headline","primary"]);
      await click("Выше приоритет",editor);
      assert.deepEqual((await order()).slice(1),["primary","headline"]);
      const remove=btn("Удалить класс со всего сайта",editor);
      await confirm(remove,false,/headline/);
      assert.ok(await editor.isVisible());
      await confirm(remove,true,/headline/);
      assert.deepEqual((await order()).slice(1),["primary"]);
      for(const widget of ["btn","img"]){
        await addWidget(widget);await tab("style");
        const states=panel.getByRole("group",{name:/^Состояние (кнопки|изображения)$/});
        await states.locator("button").nth(1).click();
        assert.equal(await states.locator("button").nth(1).getAttribute("aria-pressed"),"true");
        await four("Связать углы","Сбросить радиусы углов");
        await states.locator("button").first().click();
        assert.equal(await states.locator("button").first().getAttribute("aria-pressed"),"true");
      }
      assert.deepEqual(errors,[]);
      await p.close();console.log(engine.name(),width,"OK");
    }
  }finally{await browser.close();}
}
