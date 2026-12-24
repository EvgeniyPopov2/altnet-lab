import {strict as assert} from "node:assert";
import {parseArgs} from "node:util";
import {chromium,firefox} from "playwright";
import {readFile} from "node:fs/promises";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);

export async function testPages(scenario,{desktop=false}={}){
  for(const engine of [chromium,firefox]){
    const browser=await engine.launch();
    try{
      const width=desktop||engine===chromium?1440:390;
      const context=await browser.newContext({viewport:{width,height:900},reducedMotion:"reduce"});
      const p=await context.newPage();
      const errors=[];
      context.on("weberror",e=>errors.push(e.error().message));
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
      const edit=url+"admin#section/builder";
      const download=async button=>{
        const [file]=await Promise.all([p.waitForEvent("download"),button.click()]);
        const bytes=await readFile(await file.path());await file.delete();
        return bytes;
      };
      const side=p.locator(".builder-sidebar");
      const project=async()=>{
        const menu=btn("Открыть панель виджетов");
        if(width===390)await menu.click();
        await click("Проект",side);
      };
      const title=side.getByLabel("Название текущей страницы");
      const revisions=side.locator('[aria-label="Сохранённые версии"]');
      const key="altnet.sitebuilder.v1";
      const seed=async doc=>{
        await p.goto(url+"tests/fixtures/platform-dialog.html");
        await p.evaluate(([k,d])=>localStorage.setItem(k,JSON.stringify({title:"Маяк",...d})),[key,doc]);
        await p.goto(edit);
        await p.locator(".altnet-builder").waitFor();
      };
      const block=id=>p.locator('[data-styled-block="'+id+'"]');
      const select=async id=>{await block(id).click({position:{x:86,y:5}});await side.locator("#inspector-panel").waitFor();};
      const current=()=>p.evaluate(k=>JSON.parse(localStorage.getItem(k)),key);
      await scenario({p,context,width,url,key,edit,btn,click,confirm,download,project,side,title,revisions,seed,block,select,current});
      assert.deepEqual(errors,[]);
      await context.close();
      console.log(engine.name(),width,"OK");
    }finally{await browser.close();}
  }
}
