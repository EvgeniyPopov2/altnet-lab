// Enumerate what the actual palette offers. One test per widget, not one per JSX loop.
import {strict as assert} from "node:assert";
import {chromium} from "playwright";
import {parseArgs} from "node:util";
import {writeFileSync} from "node:fs";
import {join} from "node:path";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
const browser=await chromium.launch();
const results=[];
// Change each distinct, reversible field on a disposable draft. Do not select
// files, follow links, enable network access or run project-level actions.
const exercised=new Set(),moved=new Set();
// Изменения коллекций проверяем на настоящих экземплярах, включая крайние позиции.
async function collections(panel,tap,result){
  const button=name=>panel.getByRole("button",{name,exact:true});
  const snapshot=()=>panel.locator("input,textarea,select").evaluateAll(nodes=>JSON.stringify(nodes.map(n=>[n.value,n.checked])));
  const moves=async section=>{
    const candidates=panel.locator("button:enabled").filter({hasText:/^↑$/});
    const names=await candidates.evaluateAll(nodes=>[...new Set(nodes.map(x=>x.getAttribute("data-alt-qa")))]);
    for(const key of names){
      if(!key||moved.has(key))continue;
      const up=panel.locator('button[data-alt-qa="'+key+'"]:enabled').last();
      const neighbor=await up.evaluate(n=>n.parentElement.querySelector("button:nth-of-type(2)")?.getAttribute("data-alt-qa"));
      if(!neighbor)continue;
      const before=await snapshot();
      await tap(up);
      const middle=await snapshot();
      const down=panel.locator('button[data-alt-qa="'+neighbor+'"]:enabled').last();
      await tap(down);
      assert.equal(await snapshot(),before,section+" reorder");
      if(middle!==before)result.reordered=(result.reordered||0)+1;
      moved.add(key);
    }
  };
  for(const [caption,del] of [["раздел"],["слайд"],["вкладку"],["карточку"],["шаг"],["пункт"],["изображение"],["позицию"],["отзыв"],["видео"],["пункт меню"],["маркер","маркер"],["возможность","возможность"],["тариф","тариф"]]){
    const add=button("Добавить "+caption).last();
    if(!await add.isVisible()||!await add.isEnabled())continue;
    const remove=button("Удалить"+(del?" "+del:""));
    const count=await remove.count();
    await tap(add);
    assert.equal(await remove.count(),count+1,result.type+" add "+caption);
    if(!count){
      await tap(add);assert.equal(await remove.count(),2);
    }
    await moves(caption);
    if(caption==="пункт меню"){
      await tap(button("+ Подпункт").last());
      assert.equal(await remove.count(),Math.max(count+1,2)+1);
      await tap(remove.last());
    }
    if(!count)await tap(remove.last());
    await tap(remove.last());
    assert.equal(await remove.count(),count,result.type+" remove "+caption);
    (result.collections??=[]).push(caption);
  }
  const add=button("Добавить колонку");
  if(await add.isVisible()&&await add.isEnabled()){
    const columns=panel.locator('[aria-label^="Пропорция колонки"]');
    const before=await columns.count();
    await tap(add);
    const grid=await button("Удалить последнюю колонку").isVisible();
    if(before)assert.equal(await columns.count(),before+1);
    await tap(button(grid?"Удалить последнюю колонку":"Удалить последнюю пустую колонку"));
    assert.equal(await columns.count(),before);
    if(grid){
      await tap(button("Добавить строку"));
      await tap(button("Удалить последнюю строку"));
      if(await button("Объединить").isEnabled()){
        await tap(button("Объединить"));
        await tap(button("Разделить"));
      }
    }
  }
}
async function exercise(panel,result){
  const fields=panel.locator("select:enabled:visible,textarea:enabled:visible,input:enabled:visible");
  const controls=await fields.evaluateAll(nodes=>nodes.filter(n=>!n.readOnly).map(n=>n.getAttribute("data-alt-qa")));
  for(const key of new Set(controls)){
    if(!key||exercised.has(key))continue;
    const field=panel.locator('[data-alt-qa="'+key+'"]:enabled:visible').first();
    if(!await field.count())continue;
    const {type,value,checked,alternate,min,max,step,limit}=await field.evaluate(n=>({
      type:n.type,value:n.value,checked:n.checked,
      alternate:n.options&&Array.from(n.options).find(v=>v.value!==n.value&&v.value&&!v.disabled)?.value,
      min:n.min,max:n.max,step:n.step,limit:n.maxLength
    }));
    if(type==="checkbox"){
      await field.click();
      assert.equal(await field.isChecked(),!checked,key);
      await field.click();
      assert.equal(await field.isChecked(),checked,key);
    }else{
      let next;
      if(type==="select-one"&&alternate!==undefined)next=alternate;
      if(["textarea","text","search"].includes(type)&&(limit<0||limit>value.length))next=value+"7";
      if(type==="color")next=value==="#cf7181"?"#0055ee":"#cf7181";
      if(["range","number"].includes(type)&&value!==""&&step!=="any"){
        const num=Number(value),delta=Number(step||1);
        const change=max!==""&&num+delta>Number(max)?-delta:delta;
        const candidate=Number((num+change).toFixed(6));
        if((min===""||candidate>=Number(min))&&(max===""||candidate<=Number(max)))next=String(candidate);
      }
      if(next===undefined||next===value)continue;
      const write=v=>type==="select-one"?field.selectOption(v):field.fill(v);
      await write(next);
      // Some inputs deliberately normalise or reject nonconforming text.
      const changed=await field.inputValue()!==value;
      if(!changed)continue;
      await write(value);
      assert.equal(await field.inputValue(),value,key);
    }
    exercised.add(key);
    result.fields.push(key);
  }
}
const flush=()=>writeFileSync(join(process.env.ALT_QA_OUT,"widgets.json"),JSON.stringify(results));
try{
  for(const width of [1440,390]){
    const p=await browser.newPage({viewport:{width,height:900},locale:"ru-RU",reducedMotion:"reduce",hasTouch:width<600});
    p.setDefaultTimeout(7500);
    const errors=[];
    p.on("pageerror",e=>errors.push(e.message));
    await p.addInitScript(()=>window===window.top&&localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]'));
    await p.goto(url+"admin#section/builder");
    const sidebar=p.locator(".builder-sidebar"),active=sidebar.locator("#inspector-panel");
    const items=sidebar.locator('.studio-widgets button[draggable="true"]');
    const btn=(name,root=sidebar)=>root.getByRole("button",{name,exact:true});
    const tap=target=>width===390?target.tap():target.click();
    const menu=btn("Открыть панель виджетов",p);
    if(width===390)await tap(menu);
    await items.first().waitFor();
    const catalog=await p.evaluate(async()=>{
      const {groupsWithItems,widgetTitle}=await import("/src/screens/SiteBuilder/palette/blocksMeta.ts");
      return groupsWithItems().flatMap(g=>g.items).filter(m=>m.type!=="unsupported").map(m=>({type:m.type,title:widgetTitle(m)}));
    });
    assert.equal(await items.count(),catalog.length);
    assert(catalog.length>20);
    const search=sidebar.getByPlaceholder("Найти: заголовок, кнопка, сетка…");
    await search.fill("неттакоговиджета");
    await sidebar.getByText("Виджеты не найдены.").waitFor();
    await search.clear();
    const ids=new Set();
    for(const [index,entry] of catalog.entries()){
      const result={width,...entry,tabs:[],fields:[],state:"started"};
      results.push(result);flush();
      assert.equal((await items.nth(index).innerText()).trim(),entry.title);
      await tap(items.nth(index));
      await active.waitFor();
      const id=await sidebar.locator(".builder-inspector div[title]").first().getAttribute("title");
      assert(id&&!ids.has(id),"New widget needs a distinct ID");
      ids.add(id);
      for(const tab of ["content","style","advanced"]){
        const selector="inspector-tab-"+tab;
        await tap(sidebar.locator("#"+selector));
        assert.equal(await active.getAttribute("aria-labelledby"),selector);
        assert.equal(await sidebar.locator("#"+selector).getAttribute("aria-selected"),"true");
        assert.ok((await active.innerText()).trim()||await active.locator("input,button,select").count());
        result.tabs.push(tab);
        if(tab==="content")await collections(active,tap,result);
        await exercise(active,result);
        if(tab==="content"){
          const field=active.locator('input[type="number"]:visible:enabled:not([readonly])').first();
          if(await field.count()){
            const previous=await field.inputValue();
            if(previous!==""&&Number(previous)<Number((await field.getAttribute("max"))??Number.MAX_SAFE_INTEGER)){
              await field.press("ArrowUp");
              if(await field.inputValue()!==previous){
                await field.press("ArrowDown");
                assert.equal(Number(await field.inputValue()),Number(previous));
                result.adjusted=true;
              }
            }
          }
        }
      }
      assert(await sidebar.evaluate(e=>e.scrollWidth<=e.clientWidth+1),entry.title+" sidebar overflow");
      if(entry.type==="html"){
        const frame=p.locator('iframe[title="Безопасный предпросмотр HTML"]').last();
        assert.equal(await frame.getAttribute("sandbox"),"");
        assert.equal(await frame.getAttribute("referrerpolicy"),"no-referrer");
      }
      assert.deepEqual(errors,[]);
      await tap(btn("Все виджеты"));
      await items.first().waitFor();
      result.state="pass";flush();
    }
    console.log("Widgets",width,ids.size,"distinct restored fields",exercised.size);
    await p.close();
  }
}finally{await browser.close();}
