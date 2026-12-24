// Exercise all built-in layouts through the real palette, including the 64-cell limit.
import {strict as assert} from "node:assert";
import {parseArgs} from "node:util";
import {chromium,firefox} from "playwright";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
for(const [engine,width] of [[chromium,1440],[firefox,390]]){
  const browser=await engine.launch();
  try{
    const p=await browser.newPage({viewport:{width,height:900},reducedMotion:"reduce"});
    const errors=[];
    p.on("pageerror",e=>errors.push(e.message));
    p.setDefaultTimeout(4500);
    await p.addInitScript(()=>window===window.top&&localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]'));
    await p.goto(url+"admin#section/builder");
    const button=(name,root=p)=>root.getByRole("button",{name,exact:true});
    const add=p.locator(".studio-chooser").getByTitle("Добавить секцию",{exact:true}).first();
    const chooser=p.locator(".studio-chooser").filter({hasText:/Какой макет|Колонки Flexbox|Сетка CSS Grid/});
    const choose=kind=>chooser.getByRole("button",{name:kind==="grid"?/CSS Grid/:/Flexbox/}).click();
    const cells=p.locator("[data-layout-cell]");
    const undo=async()=>{
      await button("Отменить изменение").click();
      await cells.first().waitFor({state:"detached"});
    };
    for(const kind of ["flex","grid"]){
      for(let n=1;n<=12;n++){
        await add.click();await choose(kind);
        const custom=chooser.locator(".sb-custom-layout");
        await custom.locator("summary").click();
        const cols=custom.locator("select").first();
        assert.equal(await cols.locator("option").count(),12);
        await cols.selectOption(String(n));
        const count=kind==="grid"?Math.floor(64/n):1;
        if(kind==="grid"){
          const rows=custom.locator("select").last();
          assert.equal(await rows.locator("option").count(),count);
          await rows.selectOption(String(count));
          // Increasing width must not allow the old row count to overflow the grid.
          if(n<12){
            await cols.selectOption(String(n+1));
            assert.equal(await rows.inputValue(),String(Math.floor(64/(n+1))));
            await cols.selectOption(String(n));await rows.selectOption(String(count));
          }
        }
        const weights=custom.locator("input");
        assert.equal(await weights.count(),n);
        for(const [request,expected] of [["0","1"],["17","16"],["3","3"]]){
          await weights.last().fill(request);
          await weights.last().blur();
          assert.equal(await weights.last().inputValue(),expected);
        }
        assert.equal(await custom.locator("[data-custom-layout-preview] span").count(),n*count);
        await button("Вставить свой макет",custom).click();
        await cells.first().waitFor();
        assert.equal(await cells.count(),n*count,kind+" "+n);
        await undo();
      }
      console.log(engine.name(),width,kind,"12 custom layouts");
    }
    await add.click();await choose("flex");
    await chooser.locator('[data-layout-preview="1-1"]').click();
    await cells.first().waitFor();
    await p.getByTitle("Добавить секцию ниже",{exact:true}).click();
    assert.equal(await cells.count(),3);
    await p.getByTitle("Удалить секцию",{exact:true}).last().click();
    assert.equal(await cells.count(),2);
    await button("Выбрать макет секции").first().click();
    await choose("grid");
    await chooser.locator('[data-layout-preview="1-1-1"]').click();
    assert.equal(await cells.count(),5);
    assert.deepEqual(errors,[]);
  }finally{await browser.close();}
}
