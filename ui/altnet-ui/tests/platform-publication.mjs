import assert from "node:assert/strict";
import {testPages} from "./qa-test-pages.mjs";
import {execFileSync} from "node:child_process";

const sample=Buffer.from(JSON.parse(execFileSync(process.execPath,["tests/movie-fixture.mjs","--song"],{windowsHide:true}))[0],"base64");

await testPages(async ({p,url,btn,click})=>{
  await p.route("**/src/core/nativeWorkspaceRecords.ts*",r=>r.fulfill({contentType:"text/javascript",body:"export function workspaceRecords(){return window.records}"}));
  await p.goto(url+"tests/fixtures/platform-dialog.html");
  await p.evaluate(async()=>{
    Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{window.copied=text;}}});
    (await import("/tests/fixtures/platform-publication.tsx")).mount();
  });
  await p.locator("[data-film-title]").fill("Северное сияние");
  await p.locator("[data-film-files]").setInputFiles({name:"music.webm",mimeType:"audio/webm",buffer:sample});
  await p.locator("[data-film-encoding]").selectOption("source");
  await click("Подготовить видео");
  const link=await p.locator("[data-film-root]").innerText();
  const cid=link.slice(7);assert.match(cid,/^b[a-z2-7]+$/);
  await p.evaluate(()=>{window.failStore=true;});
  await click("Закрепить и раздавать");await p.locator(".tc-film [role=alert]").filter({hasText:"Не удалось сохранить часть"}).waitFor();
  assert.equal(await p.evaluate(()=>window.store.size),0);
  await p.evaluate(()=>{window.failStore=false;});
  await click("Закрепить и раздавать");await click("Открыть в «Видео»");
  await click("Скопировать ссылку");
  assert.deepEqual(await p.evaluate(()=>[window.copied,window.opened,window.cached,window.parts.every(k=>window.store.has(k))]),
    [link,cid,"profile:anon:"+cid,true]);
  await click("Хранить по ссылке");
  await p.locator(".tc-film input:not([type=file])").first().fill(link);
  await p.evaluate(()=>{window.waitForIndex=true;});
  await click("Проверить ссылку");await p.waitForFunction(()=>!!window.release);
  await click("Остановить");
  await p.getByRole("alert").filter({hasText:"Проверка ссылки остановлена."}).waitFor();
  assert.equal(await p.locator("[data-film-root]").count(),0);
  await p.evaluate(()=>{window.waitForIndex=false;window.noRoom=true;});
  await click("Проверить ссылку");await click("В очередь и раздавать");
  await p.waitForFunction(()=>!!window.queue.snapshot().error);
  assert.equal(await p.evaluate(()=>window.queue.snapshot().items.length),0);
  await p.evaluate(()=>{window.noRoom=false;});
  await click("В очередь и раздавать");
  await p.waitForFunction(()=>window.queue.snapshot().items.length===1);
  assert.deepEqual(await p.evaluate(()=>window.queue.snapshot().items.map(i=>i.root)),[cid]);
  assert.equal(await btn("В очередь и раздавать").count(),0);
  await p.evaluate(async()=>{window.opened="";await window.resume();});
  await click("Открыть в «Видео»");
  assert.deepEqual(await p.evaluate(()=>[window.opened,window.dequeued,window.queue.snapshot().items.length]),[cid,cid,0]);
});
