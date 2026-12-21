import {chromium} from "playwright";
import {CID} from "multiformats/cid";
import {sha256} from "multiformats/hashes/sha2";
import assert from "node:assert/strict";
import {join} from "node:path";

const base=process.env.ALTNET_TEST_URL || "http://127.0.0.1:5174";
const shots=process.env.ALTNET_SHOTS;
const client=await chromium.launch(process.env.DESIGN_BROWSER?{executablePath:process.env.DESIGN_BROWSER}:{});
const errors=[];
const profiles=[];
const clips=await Promise.all(["Звук северного ветра","Свет на орбите","Дневник экспедиции","Архитектура звука","Письма с Луны","Карта далёких миров"].map(async(title,i)=>({
  title,kind:i%3===0?"music":i%3===1?"short":"film",cid:CID.createV1(0x71,await sha256.digest(new TextEncoder().encode("alt-test-"+i))).toString()
})));
try {
  for(const [i,name] of ["Маяк","Север","Орбита"].entries()){
    const page=await client.newPage({viewport:{width:1380,height:940},reducedMotion:"reduce",locale:"ru-RU"});
    page.setDefaultTimeout(12000);
    page.on("pageerror",e=>errors.push(e.message));
    // С начала загрузки запрещаем выход за пределы стенда. Отдельно проверяем
    // попытки запросов от раздела после завершения запуска оболочки.
    let testingVideo=false;
    await page.route(/^https?:/,route=>{
      const origin=new URL(route.request().url()).origin;
      if(origin===base)return route.continue();
      if(testingVideo)errors.push("Запрос вне клиента "+origin);
      return route.abort();
    });
    await page.addInitScript(()=>{
      localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');
      localStorage.setItem("altnet.appearance.v1","pulse");
    });
    await page.goto(base+"/admin#section/profile");
    await page.locator('[data-identity-state=absent]').waitFor();
    const card=await page.evaluate(async({i,name,clips})=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      const {videoSelection}=await import("/src/core/sites/movieShelf.ts");
      await a.register({name,callsign:"Сигнал-"+i,fastName:name,fastCallsign:"Станция-"+i,deviceName:"Стенд",password:"Fixture only test 2026"});
      if(i){
        const items=clips.slice(3*i-3,3*i).map((clip,k)=>videoSelection(clip,k===1?"altdev":""));
        await a.rename("anon",{name,callsign:"Сигнал-"+i,showcase:{glyph:i===1?"comet":"wave",palette:i===1?"frost":"amber",bio:"Тестовый канал",items}});
      }
      return {id:a.getSnapshot().profiles.anon.id,token:await a.exportCard("anon")};
    },{i,name,clips});
    testingVideo=true;
    profiles.push({page,card});
  }
  const [{page:p},b,c]=profiles;
  await p.evaluate(async cards=>{
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    for(const card of cards)await a.trustContact("anon",card.token,card.id);
  },[b.card,c.card]);
  const tab=t=>p.locator('[data-video-tab="'+t+'"]').click();
  const count=async n=>assert.equal(await p.locator("[data-video-open]").count(),n);
  await p.locator('.an-rail-link[aria-label="Видео"]').click();
  await p.locator("[data-video-open]").first().waitFor();
  await count(6);
  await p.locator("[data-video-save]").first().click();
  await p.locator("[data-video-save][aria-pressed=true]").waitFor();
  await tab("Сохранённые");await count(1);
  await tab("Каналы");
  await p.locator('[data-video-follow="'+c.card.id+'"]').click();
  await p.locator('[data-video-follow][aria-pressed=true]').waitFor();
  await tab("Подписки");await count(3);
  await tab("Музыка");
  assert.equal(await p.locator(".ms-item").count(),2);
  await p.getByRole("button",{name:"Мои подписки",exact:true}).click();
  assert.equal(await p.locator(".ms-item").count(),1);
  await p.locator(".ms-add summary").first().click();
  await p.getByLabel("Название нового плейлиста").first().fill("Север ночью");
  await p.getByRole("button",{name:"Создать и добавить"}).first().click();
  await p.locator(".ms-add [aria-pressed=true]").first().waitFor();
  await tab("Клипы");
  assert.equal(await p.locator(".ms-reels .ms-item").count(),2);
  await p.locator(".ms-add summary").first().click();
  await p.locator(".ms-add button").first().click();
  await p.locator(".ms-add [aria-pressed=true]").first().waitFor();
  await tab("Плейлисты");
  await p.getByText("Север ночью · 2").waitFor();
  await p.getByRole("button",{name:"Выше"}).nth(1).click();
  await p.locator(".ms-item").first().getByText("Письма с Луны").waitFor();
  await p.getByText("Ссылки из других сервисов",{exact:false}).click();
  await p.getByLabel("Ссылка на медиа").fill("https://youtu.be/AbC1234_uYX?si=private");
  await p.getByLabel("Название ссылки").fill("Избранное с YouTube");
  await p.locator(".ms-add form button").last().click();
  await p.getByText("Избранное с YouTube",{exact:false}).first().waitFor();
  assert(!await p.evaluate(()=>Object.values(localStorage).some(x=>typeof x==="string"&&/Север ночью|AbC1234_uYX|Избранное с YouTube/.test(x))));
  await p.locator('.an-rail-link[aria-label="Путешествия"]').click();
  await p.locator(".ms-doors button").last().click();
  await p.getByText("Север ночью · 2").waitFor();
  await p.locator(".ms-item").first().getByText("Письма с Луны").waitFor();
  await tab("Музыка");
  for(const [width,height] of [[1380,900],[390,844],[320,680]]){
    await p.setViewportSize({width,height});
    await p.locator(".ms-feature").waitFor();
    await p.evaluate(()=>document.fonts.ready);
    await p.waitForTimeout(220);
    assert(await p.locator(".vh-page").evaluate(el=>el.scrollWidth<=el.clientWidth+1&&el.getBoundingClientRect().right<=innerWidth+1),"Музыка "+width);
    if(shots)await p.screenshot({path:join(shots,"music-"+width+".png"),animations:"disabled"});
  }
  await p.setViewportSize({width:1380,height:940});
  await p.locator('.an-rail-link[aria-label="Браузер .alt"]').click();
  await p.locator(".ms-launch button").first().waitFor();
  if(shots)await p.screenshot({path:join(shots,"browser-media.png")});
  await p.locator(".ms-launch button").first().click();
  await p.getByText("Открыть во вкладке Tor").waitFor();
  await p.evaluate(()=>{location.hash="#section/video";});
  await p.locator("[data-video-open]").first().waitFor();
  await tab("Для вас");
  assert.equal(await p.locator("[data-video-open]").first().getAttribute("data-video-open"),clips[3].cid);
  await p.getByRole("searchbox").fill("Луны");await count(1);
  await p.getByRole("searchbox").fill("");
  await p.evaluate(()=>{location.hash="#section/servers/altdev/gen";});
  await p.locator("[data-server-video]").click();
  await p.locator("[data-video-open]").first().waitFor();
  await count(2);
  assert.ok(await p.getByText("Видео с меткой",{exact:false}).isVisible());
  await p.evaluate(()=>{location.hash="#section/video";});
  await p.locator("[data-video-open]").nth(5).waitFor();
  await p.getByRole("button",{name:"По ссылке",exact:true}).click();
  await p.locator("[data-video-address]").fill("https://example.invalid/test");
  await p.locator("[data-video-address]").press("Enter");
  await p.locator(".vh-page [role=alert]").waitFor();
  await p.locator("[data-video-link]").click();
  for(const [width,height,theme] of [[1380,940,"pulse"],[834,1130,"folio"],[390,844,"pulse"],[320,640,"folio"]]){
    await p.setViewportSize({width,height});
    await p.evaluate(async theme=>{
      document.documentElement.dataset.appearance=theme;
      document.querySelector(".altnet-client-layout").dataset.appearance=theme;
      await document.fonts.ready;
      await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
    },theme);
    assert.ok(await p.locator(".vh-page").evaluate(el=>el.scrollWidth<=el.clientWidth+1&&el.getBoundingClientRect().right<=innerWidth+1),"Ширина "+width);
    if(shots)await p.screenshot({path:join(shots,"video-"+width+".png"),animations:"disabled"});
  }
  await p.getByRole("button",{name:"Ещё",exact:true}).click();
  await p.locator('.an-rail-link[aria-label="Видео"]').click();
  await tab("Каналы");
  await p.locator('[data-video-follow][aria-pressed=true]').click();
  await p.locator('[data-video-follow][aria-pressed=true]').waitFor({state:"detached"});
  await tab("Подписки");await count(0);
  assert.deepEqual(errors,[]);
  console.log("Проверены подписанные карточки, подписки, сохранение, метка сервера, поиск и 4 размера окна.");
} finally {await client.close();}
