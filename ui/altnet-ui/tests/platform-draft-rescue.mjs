import assert from "node:assert/strict";
import {testPages} from "./qa-test-pages.mjs";

await testPages(async ({p,key,edit,btn,download,project,title})=>{
  await p.addInitScript(k=>{
    if(window!==window.top)return;
    if(!sessionStorage.fresh)localStorage.setItem(k,"{broken");
    else if(sessionStorage.fresh==="missing")localStorage.setItem(k,JSON.stringify({format:"altnet.sitebuilder.indexeddb",version:1}));
    else localStorage.removeItem(k);
    const set=Storage.prototype.setItem;
    Storage.prototype.setItem=function(name,value){
      if(name===k&&window.full)throw new DOMException("Full","QuotaExceededError");
      return set.call(this,name,value);
    };
    const open=IDBFactory.prototype.open;
    IDBFactory.prototype.open=function(name,...args){
      if(window.full&&name==="altnet-sitebuilder-drafts"){
        const req=open.call(this,name,...args);
        const success=Object.getOwnPropertyDescriptor(IDBRequest.prototype,"onsuccess");
        Object.defineProperty(req,"onsuccess",{set(handler){
          success.set.call(req,event=>{window.finish=()=>handler.call(req,event);});
        }});
        return req;
      }
      return open.call(this,name,...args);
    };
  },key);
  await p.goto(edit);
  assert.equal((await download(btn("Скачать сохранённые данные"))).toString(),"{broken");
  await p.evaluate(()=>{sessionStorage.fresh="missing";});
  await p.reload();
  await btn("Скачать сохранённые данные").click();
  await p.getByRole("alert").filter({hasText:"Не удалось прочитать исходный черновик"}).waitFor();
  assert.equal(await p.evaluate(k=>JSON.parse(localStorage.getItem(k)).version,key),1);
  await p.evaluate(()=>{sessionStorage.fresh="yes";});
  await p.reload();await project();
  await p.evaluate(()=>{window.full=true;});
  await title.fill("Спасённый проект");
  await p.waitForFunction(()=>!!window.finish);
  const backup=async role=>JSON.parse(await download(btn("Скачать текущий JSON",p.getByRole(role)))).document.title;
  assert.equal(await backup("status"),"Спасённый проект");
  await p.evaluate(()=>window.finish());
  assert.equal(await backup("alert"),"Спасённый проект");
});
