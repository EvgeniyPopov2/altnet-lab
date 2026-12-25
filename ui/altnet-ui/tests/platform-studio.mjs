// Проверка без публикации и без сетевых обращений за пределы тестового клиента.
import {chromium} from "playwright";
import {createServer} from "vite";
import {strict as assert} from "node:assert";
import {mkdirSync,writeFileSync} from "node:fs";
import {join,resolve} from "node:path";
const out=resolve(process.argv[2]||process.env.ALT_QA_OUT);
mkdirSync(out,{recursive:true});
const server=await createServer({cacheDir:join(out,".vite-studio"),
  server:{host:"127.0.0.1",port:0,open:false,hmr:false,watch:null},logLevel:"error"});
const failures=[],reports=[],gallery=[];
let browser,p;
try{
  await server.listen();
  const url="http://127.0.0.1:"+server.httpServer.address().port+"/";
  browser=await chromium.launch();
  p=await browser.newPage({locale:"ru-RU",reducedMotion:"reduce",viewport:{width:1440,height:910}});
  await p.route("**/*",route=>{
    const href=route.request().url();
    if(/^https?:/.test(href)&&!href.startsWith(url)){
      if(!new URL(href).hostname.endsWith(".kaspersky-labs.com"))failures.push("external");
      return route.abort();
    }
    return route.continue();
  });
  p.setDefaultTimeout(7500);
  p.on("pageerror",e=>failures.push(e.message.slice(0,120)));
  await p.goto(url+"admin#section/builder");
  const tools=p.locator(".studio-group [data-widget]");
  await tools.first().waitFor();
  if(!process.env.SKIP_GALLERY){
    await p.getByText(/^Готовые сайты ·/).first().click();
    const cards=p.locator(".sg-card-copy .sg-title");
    await cards.first().waitFor();
    assert.equal(await cards.count(),24);
    for(const card of await cards.all()){
      const title=await card.textContent();
      await card.click();
      const f=p.frameLocator('iframe[title="Предпросмотр: '+title+'"]');
      for(const size of ["Десктоп","Телефон"]){
        await p.locator('[aria-label="Размер предпросмотра"]').getByText(size,{exact:true}).click();
        await f.locator("body h1").first().waitFor();
        const result=await f.locator("body").evaluate(async body=>{
          const doc=body.ownerDocument;
          await doc.fonts.ready;
          return {width:doc.documentElement.clientWidth,scroll:doc.documentElement.scrollWidth,
            title:doc.querySelector("h1").textContent,broken:[...doc.images].filter(el=>el.complete&&!el.naturalWidth).length};
        });
        gallery.push({title,size,...result});
        if(result.width+2<result.scroll||result.broken)failures.push([title,size,result.width,result.scroll,result.broken]);
        if(size==="Десктоп"&&gallery.length<=13)await p.locator("iframe[title^='Предпросмотр:']").screenshot({path:join(out,"template-"+gallery.length+".png")});
      }
    }
    console.log("gallery",gallery.length,failures);
    await p.locator(".sg-header").getByText("Закрыть",{exact:true}).click();
  }
  const names=await tools.evaluateAll(els=>els.map(el=>el.dataset.widget));
  assert.equal(names.length,54);
  for(const [i,label] of names.entries()){
    const item=tools.nth(i),slot=p.locator("[data-insert-slot]").first();
    await item.dragTo(slot);
    await p.waitForFunction(n=>document.querySelectorAll("[data-canvas-block]").length===n,i+1);
    const tabs=[];
    for(const id of ["content","style","advanced"]){
      const tab=p.locator("#inspector-tab-"+id);
      await tab.click();
      await p.locator("#inspector-tab-"+id+"[aria-selected=true]").waitFor();
      const panel=p.locator("#inspector-panel");
      await panel.waitFor();
      const count=await panel.locator("input,textarea,select,button,summary").count();
      if(!count||/будет добавлен|не реализован/.test(await panel.innerText()))failures.push([label,id,"empty"]);
      tabs.push(count);
    }
    reports.push({label,tabs});
    await p.getByText("Все виджеты",{exact:true}).click();
    if(i%10===0)console.log("tools",reports.length,label);
  }
  assert.deepEqual(failures,[]);
  console.log("PASS",reports.length,"tools",gallery.length,"previews");
}catch(error){
  if(p)await p.screenshot({path:join(out,"studio-error.png")});
  console.error("After",reports.at(-1),gallery.at(-1));
  throw error;
}finally{
  await browser?.close();await server.close();
  writeFileSync(join(out,"studio.json"),JSON.stringify({failures,reports,gallery},null,2));
}