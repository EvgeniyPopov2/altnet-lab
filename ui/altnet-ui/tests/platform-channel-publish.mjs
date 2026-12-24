import assert from "node:assert/strict";
import {testPages} from "./qa-test-pages.mjs";
import {register} from "./qa-accounts.mjs";
import {execFileSync} from "node:child_process";

const sample=Buffer.from(JSON.parse(execFileSync(process.execPath,["tests/movie-fixture.mjs","--short-clip"],{windowsHide:true}))[0],"base64");

await testPages(async ({p,url,click})=>{
  await p.route("**/src/**",async route=>{
    const path=new URL(route.request().url()).pathname;
    if(!["/src/screens/VideoHub.tsx","/src/core/sites/movieLibrary.ts","/src/core/sites/ipfsSiteCache.ts"].includes(path))return route.continue();
    const response=await route.fetch();
    return route.fulfill({response,body:(await response.text()).replaceAll("workspaceRecords()","window.records")});
  });
  await p.goto(url+"admin#section/profile");
  await p.locator("[data-identity-state=absent]").waitFor();
  await register(p);
  await p.evaluate(async()=>{
    (await import("/tests/fixtures/platform-publication.tsx")).mount(true);
    window.noSpaceReport=true;
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    window.profile=()=>a.getSnapshot().profiles.anon;
    window.other=a.getSnapshot().profiles.fast.revision;
    window.fastRevision=()=>a.getSnapshot().profiles.fast.revision;
  });
  await p.locator('.an-rail-link[aria-label="Видео"]').click();
  await click("Добавить медиа");
  await p.getByText("Хранилище недоступно.",{exact:false}).first().waitFor();
  await p.evaluate(()=>{window.noSpaceReport=false;});
  await click("Повторить",p.locator(".tor-copies"));
  await p.locator("[data-film-title]").fill("Северное сияние");
  await p.locator("[data-film-files]").setInputFiles({name:"clip.webm",mimeType:"video/webm",buffer:sample});
  await p.locator("[data-film-encoding]").selectOption("source");
  await click("Подготовить видео");await click("Закрепить и раздавать");
  const cid=(await p.locator("[data-film-root]").innerText()).slice(7);
  await p.evaluate(()=>{window.waitForIndex=true;});
  await click("Открыть в «Видео»");
  await p.waitForFunction(()=>!!window.release);
  await click("Отменить",p.locator(".vh-page"));
  await p.waitForFunction(()=>!window.release);
  await p.evaluate(()=>{window.waitForIndex=false;});
  await click("Открыть в «Видео»");
  const share=p.locator("details").filter({has:p.locator("summary",{hasText:"Мой канал"})});
  await share.locator("summary").click();
  await click("Добавить в открытую карточку",share);
  await p.waitForFunction(id=>window.profile().showcase?.items.some(i=>i.cid===id),cid);
  await click("Убрать из карточки",share);
  await p.waitForFunction(()=>window.profile().showcase?.items.length===0);
  assert.ok(await p.evaluate(()=>window.other===window.fastRevision()));
},{desktop:true});
