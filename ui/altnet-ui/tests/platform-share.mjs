import assert from "node:assert/strict";
import {testPages} from "./qa-test-pages.mjs";

await testPages(async ({p,edit,btn,click})=>{
  await p.route("**/src/core/nativeWorkspaceRecords.ts*",r=>r.fulfill({contentType:"text/javascript",body:"export function workspaceRecords(){return window.localPublisher}"}));
  await p.addInitScript(()=>{
    if(window!==window.top)return;
    Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{window.copied=text;}}});
    let state={active:false,reason:"inactive"};
    window.modes=[];
    window.localPublisher={linuxSites:true,async batch(bucket,[{op,key,value}]){
      if(bucket==="altnet-published-sites"){
        if(op==="metadata")return [[]];
        throw Error("Нет места для публикации");
      }
      if(bucket!=="site-publication")throw Error("Unexpected bucket "+bucket);
      if(op==="start"){
        if(state.active||!value.car.byteLength)throw Error("Invalid CAR");
        window.modes.push(value.mode);
        state={active:true,reachability:"unverified",onion:"a".repeat(56)+".onion",cid:key,mesh:value.mode==="both"};
      }else if(op==="stop")state={active:false,reason:"inactive"};
      else if(op!=="status")throw Error("Unknown request");
      return [state];
    }};
  });
  await p.goto(edit);
  await p.locator('summary[aria-label="Экспорт и настройки"]').click();
  await click("Раздача через Tor");
  const panel=p.getByRole("region",{name:"Временная раздача через Tor"});
  for(const [index,name] of ["Начать открытую раздачу","Опубликовать через Yggdrasil и Tor"].entries()){
    await click(name,panel);
    await click("Копировать ссылку Alt",panel);
    const link=await p.evaluate(()=>window.copied);
    assert.match(link,/^alt:\/\/onion\/a{56}\.onion\/b[a-z2-7]+$/);
    await click("Копировать адрес и CID",panel);
    assert.equal(await p.evaluate(()=>window.copied),link.split("/").slice(-2).join("\n"));
    assert.equal(await panel.getByText(/^Yggdrasil/).count(),index);
    await click("Остановить раздачу",panel);
    await btn("Начать открытую раздачу",panel).waitFor();
  }
  assert.deepEqual(await p.evaluate(()=>window.modes),["tor","both"]);
  await click("Скрыть",panel);
  await p.getByTitle("Сохранить на этом устройстве и открыть в .alt-браузере").click();
  await p.getByRole("alert").filter({hasText:"Нет места для публикации"}).waitFor();
  // Отдельно проверяем локальную публикацию в IndexedDB и читаем сохранённый результат.
  await p.evaluate(()=>{window.localPublisher=undefined;});
  await p.getByTitle("Сохранить на этом устройстве и открыть в .alt-браузере").click();
  await p.locator(".altnet-builder").waitFor({state:"detached"});
  const address=await p.getByRole("textbox",{name:"Адрес сайта"}).inputValue();
  assert.match(address,/^alt:\/\/site\//);
  assert.ok(await p.evaluate(async href=>{
    const {readIndexedSite}=await import("/src/core/sites/publishedDb.ts");
    const site=await readIndexedSite(href.split("/").at(-1));
    return !!site?.html.includes("<html") && !!site.title;
  },address));
});
