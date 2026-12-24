// Exercise all built-in layouts through the real palette, including the 64-cell limit.
import {strict as assert} from "node:assert";
import {parseArgs} from "node:util";
import {chromium,firefox} from "playwright";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
const presets={
  flex:["1","1-1","2-1","1-2","1-1-1","2-1-1","1-2-1","1-1-2","3-1","1-3","1-1-1-1-1","1-1-1-1-1-1","1-1-1-1"],
  grid:["1-1","1-1-1","2-1-1","1-2","1-1-2","1-1-1-1"],
};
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
    await add.click();
    await button("Закрыть",chooser).click();
    await add.click();await choose("flex");
    await button("←",chooser).click();await choose("grid");
    await button("Закрыть",chooser).click();
    let tested=0;
    for(const kind of ["flex","grid"]){
      for(let rows=1;rows<=(kind==="grid"?16:1);rows++){
        for(const layout of presets[kind]){
          await add.click();await choose(kind);
          if(kind==="grid")await chooser.locator(".sb-preset-rows select").selectOption(String(rows));
          const preview=chooser.locator('[data-layout-preview="'+layout+'"]');
          const count=rows*layout.split("-").length;
          const geometry=await preview.locator("span").evaluateAll(nodes=>nodes.map(n=>{
            const {width,height}=n.getBoundingClientRect();
            return [width,height];
          }));
          assert.equal(geometry.length,count,layout);
          assert.ok(geometry.every(([w,h])=>w>0&&h>0),JSON.stringify({kind,layout,rows,geometry}));
          await preview.locator("..").click();
          await cells.first().waitFor();
          assert.equal(await cells.count(),count,kind+" "+layout+" "+rows);
          assert.equal(await cells.evaluateAll(all=>new Set(all.map(c=>c.dataset.layoutCell)).size),count);
          await undo();
          tested++;
        }
        console.log(engine.name(),width,kind,rows,tested);
      }
    }
    assert.equal(tested,109);
    await add.click();await choose("grid");
    await chooser.locator('[data-layout-preview="1-1"]').click();
    await button("Добавить вложенный контейнер с двумя колонками",cells.first()).click();
    assert.equal(await cells.count(),4);
    await p.locator("[data-layout-block]").getByTitle("Удалить блок",{exact:true}).click();
    assert.equal(await cells.count(),2);
    await button("Добавить виджет в ячейку",cells.first()).click();
    await p.locator('.studio-widgets button[draggable="true"]').first().click();
    await p.locator("[data-layout-block]").first().waitFor({state:"attached"});
    assert.equal(await cells.first().locator("[data-layout-block]").count(),1);
    assert.deepEqual(errors,[]);
  }finally{await browser.close();}
}
