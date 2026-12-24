import assert from "node:assert/strict";
import {testPages} from "./qa-test-pages.mjs";

await testPages(async ({p,context,width,key,edit,btn,click,confirm,project,side,title,revisions})=>{
  await p.addInitScript(()=>{
    const read=File.prototype.text;
    File.prototype.text=async function(){
      if(this.name==="delay.json")await new Promise(r=>window.finishFile=r);
      return read.call(this);
    };
    const open=IDBFactory.prototype.open;
    IDBFactory.prototype.open=function(name,...args){
      if(name==="altnet-sitebuilder-drafts"&&window.fault==="offline")throw Error("Storage offline");
      const req=open.call(this,name,...args);
      if(name==="altnet-sitebuilder-drafts"&&window.fault==="delay"){
        // Hold the real database open callback until the user finishes editing.
        const success=Object.getOwnPropertyDescriptor(IDBRequest.prototype,"onsuccess");
        Object.defineProperty(req,"onsuccess",{set(handler){
          success.set.call(req,event=>{window.finishRead=()=>handler.call(req,event);});
        }});
      }
      return req;
    };
  });
  await p.goto(edit);await project();
  await title.fill("Сохранённый проект");
  await revisions.getByLabel(/Название версии/).fill("Первая");
  await click("Сохранить версию",revisions);
  await revisions.getByText("Первая",{exact:true}).waitFor();
  await p.evaluate(()=>{window.fault="offline";});
  await confirm(btn("Восстановить",revisions),true,/Восстановить/);
  await btn("Повторить",revisions).waitFor();
  await p.evaluate(()=>{window.fault="";});await click("Повторить",revisions);
  await btn("Повторить",revisions).waitFor({state:"detached"});
  await p.evaluate(()=>{window.fault="delay";});
  await confirm(btn("Восстановить",revisions),true,/Восстановить/);
  await p.waitForFunction(()=>!!window.finishRead);
  await title.fill("Свежая правка");await p.evaluate(()=>{window.fault="";window.finishRead();});
  const conflict=p.getByRole("alert").filter({hasText:"Страница изменилась во время чтения версии"});
  await click("Закрыть",conflict);
  assert.equal(await title.inputValue(),"Свежая правка");
  const [picker]=await Promise.all([p.waitForEvent("filechooser"),click("Импорт JSON",side)]);
  await picker.setFiles({name:"delay.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify({title:"Старый",blocks:[]}))});
  await p.waitForFunction(()=>!!window.finishFile);
  await title.fill("Защита импорта");await p.evaluate(()=>window.finishFile());
  await click("Закрыть",p.getByRole("alert").filter({hasText:"Документ изменился во время чтения файла"}));
  assert.equal(await title.inputValue(),"Защита импорта");
  const other=await context.newPage();other.setDefaultTimeout(7500);other.setDefaultNavigationTimeout(16000);
  await other.goto(edit);
  const busy=other.getByRole("alert").filter({hasText:"уже открыт в другой вкладке"});
  await click("Закрыть",busy);await busy.waitFor({state:"hidden"});
  await other.goto(edit);await other.reload();await busy.waitFor();
  await click("Попробовать снова",busy);await busy.waitFor();
  assert.ok(await p.evaluate(k=>localStorage.getItem(k)?.includes("Защита импорта"),key));
  await p.close();await click("Попробовать снова",busy);
  await other.locator(".altnet-builder").waitFor();
  if(width===390)await click("Открыть панель виджетов",other);
  await click("Проект",other.locator(".builder-sidebar"));
  assert.equal(await other.getByLabel("Название текущей страницы").inputValue(),"Защита импорта");
});
