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
      p.setDefaultTimeout(4800);
      await p.goto(url+"tests/fixtures/platform-dialog.html");
      await p.evaluate(()=>{
        localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');
        const text=id=>({id,type:"p",text:id});
        localStorage.setItem("altnet.sitebuilder.v1",JSON.stringify({title:"Карта",blocks:[
          {id:"outer",type:"grid",cols:2,items:[],layoutPreset:[2,1],layoutCells:[[text("north"),text("south")],[]]},
          text("footer")
        ]}));
      });
      await p.goto(url+"admin#section/builder");
      const by=(root,name)=>root.getByRole("button",{name,exact:true});
      const nav=p.locator(".studio-layers");
      if(width<600)await by(p,"Открыть панель виджетов").click();
      await by(p.locator(".builder-sidebar"),"Слои").click();
      const cell=i=>nav.locator('[data-navigator-cell="outer:'+i+'"]');
      const child=id=>nav.locator('[data-navigator-block="'+id+'"]');
      const ids=i=>cell(i).locator("[data-navigator-block]").evaluateAll(a=>a.map(b=>b.dataset.navigatorBlock));
      const grid=cell(0).locator("..").locator(":scope > div.group");
      const first=child("north"),second=child("south");
      await first.waitFor();
      assert.deepEqual(await ids(0),["north","south"]);
      assert.ok(await by(first,"Вверх").isDisabled(),"first child cannot move up");
      assert.ok(await by(second,"Вниз").isDisabled(),"last child cannot move down");
      assert.ok(await by(grid,"Вверх").isDisabled(),"first block cannot move up");
      await by(grid,"Дублировать").click();
      const top=nav.locator("div.group").filter({has:p.locator('[aria-label="Заблокировать"]')});
      assert.equal(await top.count(),3);
      const childIds=await nav.locator("[data-navigator-block]").evaluateAll(nodes=>nodes.map(n=>n.dataset.navigatorBlock));
      assert.equal(childIds.length,4);
      assert.equal(new Set(childIds).size,4,"copied grid needs independent children");
      await by(top.nth(1),"Удалить").click();
      assert.equal(await top.count(),2);
      assert.deepEqual(await ids(0),["north","south"]);
      await grid.locator("button").first().click();
      await p.locator("#inspector-panel").waitFor();
      await by(p.locator(".builder-sidebar"),"Слои").click();
      await by(grid,"Заблокировать").click();
      for(const name of ["Вниз","Удалить"])assert.ok(await by(grid,name).isDisabled(),"locked grid "+name);
      for(const name of ["Вниз","В следующую колонку","В конец страницы","Удалить","Дублировать"])
        assert.ok(await first.getByTitle(name,{exact:true}).isDisabled(),"locked child "+name);
      await by(grid,"Разблокировать").click();
      await by(grid,"Вниз").click();assert.ok(await by(grid,"Вниз").isDisabled());
      await by(grid,"Вверх").click();assert.ok(await by(grid,"Вверх").isDisabled());
      await by(grid,"Скрыть").click();await by(grid,"Показать").click();
      await by(first,"Вниз").click();
      assert.deepEqual(await ids(0),["south","north"]);
      await by(first,"Вверх").click();
      assert.deepEqual(await ids(0),["north","south"]);
      await by(second,"В следующую колонку").click();
      assert.deepEqual(await ids(1),["south"]);
      await by(second,"В предыдущую колонку").click();
      assert.deepEqual(await ids(0),["north","south"]);
      await first.getByTitle("Скрыть").click();await first.getByTitle("Показать").click();
      await first.getByTitle("Дублировать").click();
      const [a,b,c]=await ids(0);
      assert.equal(a,"north");assert.equal(c,"south");assert.ok(b&&b!==a&&b!==c);
      await child(b).getByTitle("Удалить").click();
      assert.deepEqual(await ids(0),["north","south"]);
      await by(second,"В конец страницы").click();
      assert.deepEqual(await ids(0),["north"]);
      await first.locator("button").first().click();
      await p.locator("#inspector-panel").waitFor();
      assert.deepEqual(errors,[]);
      console.log(engine.name(),width,"порядок, ограничения и перенос по колонкам");
      await p.close();
    }
  }finally{await browser.close();}
}
