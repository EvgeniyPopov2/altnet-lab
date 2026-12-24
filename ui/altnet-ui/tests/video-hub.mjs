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
let communityTag;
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
      if(window.top!==window)return;
      localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');
      localStorage.setItem("altnet.appearance.v1","pulse");
    });
    await page.goto(base+"/admin#section/profile");
    await page.locator('[data-identity-state=absent]').waitFor();
    const card=await page.evaluate(async({i,name,clips,communityTag})=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      const {videoSelection}=await import("/src/core/sites/movieShelf.ts");
      await a.register({name,callsign:"Сигнал-"+i,fastName:name,fastCallsign:"Станция-"+i,deviceName:"Стенд",password:"Fixture only test 2026"});
      if(i){
        const items=clips.slice(3*i-3,3*i).map((clip,k)=>videoSelection(clip,k===1?communityTag:""));
        await a.rename("anon",{name,callsign:"Сигнал-"+i,showcase:{glyph:i===1?"comet":"wave",palette:i===1?"frost":"amber",bio:"Тестовый канал",items}});
      }
      return {id:a.getSnapshot().profiles.anon.id,token:await a.exportCard("anon")};
    },{i,name,clips,communityTag});
    if(!i){
      communityTag=await page.evaluate(async()=>(await import("/src/core/communities/directory.ts")).newTag());
    }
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
  const explore=p.locator("[data-communities=anon]");
  const section=key=>p.locator("[data-tr-tab="+key+"]").click();
  const hero=p.locator("[data-tr-feature]");
  await hero.waitFor();
  assert.ok((await hero.innerText()).includes("Вы подписаны"));
  for(const [w,h,t] of [[1380,930,"pulse"],[834,1130,"folio"],[390,844,"pulse"],[320,700,"folio"]]){
    await p.setViewportSize({width:w,height:h});
    await p.evaluate(async tone=>{
      document.documentElement.dataset.appearance=tone;
      document.querySelector(".altnet-client-layout").dataset.appearance=tone;
      await document.fonts.ready;
    },t);
    await p.waitForTimeout(210);
    assert.ok(await explore.evaluate(el=>el.scrollWidth<=el.clientWidth+1&&el.getBoundingClientRect().right<=innerWidth+1),"Подборка "+w);
    if(shots)await p.screenshot({path:join(shots,"travel-"+w+".png"),animations:"disabled"});
    for(const key of ["news","network","servers","short","music","film","live","mix"]){
      await section(key);
      assert.ok(await explore.evaluate(el=>el.scrollWidth<=el.clientWidth+1),key+" "+w);
      if(shots&&(key==="network"||key==="short"||key==="news"))await p.screenshot({path:join(shots,key+"-"+w+".png"),animations:"disabled"});
      if(shots&&key==="music"&&(w===320||w===390||w===1380))await p.screenshot({path:join(shots,"travel-music-"+w+".png"),animations:"disabled"});
    }
  }
  await p.setViewportSize({width:1380,height:940});
  await section("network");
  await section("news");
  assert.equal(await p.locator(".so-arrivals article").count(),3);
  await p.getByRole("button",{name:"Отметить просмотренными"}).click();
  await p.locator(".so-arrivals article").first().getByText(/Просмотрено/).waitFor();
  await p.getByRole("button",{name:"Непросмотренные"}).click();
  assert.equal(await p.locator(".so-arrivals article").count(),0);
  await section("network");
  const results=p.locator("[data-ds-result]");
  const authorButton=results.first().locator(".so-author");
  await authorButton.click();
  await p.locator('.so-author[aria-pressed=true]').first().waitFor();
  assert.equal(await authorButton.getAttribute("aria-pressed"),"true");
  await authorButton.click();
  await p.locator('.so-author[aria-pressed=false]').first().waitFor();
  assert.equal(await results.count(),6);
  await p.getByRole("button",{name:"По рейтингу"}).click();
  await p.getByText("Для этих публикаций пока нет подтверждённых оценок.").waitFor();
  await p.getByRole("button",{name:"По рейтингу"}).click();
  await explore.getByRole("searchbox").fill("Луны");
  assert.equal(await results.count(),1);
  const rating=results.first().locator(".ds-rating");
  await rating.getByRole("button",{name:/^Рейтинг/}).click();
  await rating.getByText("От проверенных контактов оценок пока нет.").waitFor();
  const trust=rating.getByRole("button",{name:"Доверяю",exact:true});
  await trust.click();
  await rating.locator("[aria-pressed=true]").waitFor();
  await trust.click();
  await rating.locator("[aria-pressed=true]").waitFor({state:"detached"});
  await explore.getByRole("searchbox").fill("");
  await p.getByRole("button",{name:"Обмен каталогом"}).click();
  await p.getByLabel("Устройство для каталога").selectOption({index:1});
  await p.getByRole("button",{name:"Настроить обмен"}).click();
  await p.getByRole("button",{name:"Разрешить обмен"}).waitFor();
  if(shots)await p.screenshot({path:join(shots,"directory.png"),animations:"disabled"});
  await p.getByRole("button",{name:"Обмен каталогом"}).click();
  await b.page.locator('.an-rail-link[aria-label="Путешествия"]').click();
  await b.page.locator("[data-tr-tab=network]").click();
  await b.page.getByRole("button",{name:"Обмен каталогом"}).click();
  await b.page.getByLabel("Имя в открытом каталоге").fill("Лунная станция");
  await b.page.locator("[data-network-settings] input[type=checkbox]").first().check();
  await b.page.getByLabel("Продлевать на этом устройстве",{exact:false}).check();
  await b.page.getByRole("button",{name:"Опубликовать выбранное"}).click();
  await b.page.getByText("Продление включено до",{exact:false}).waitFor();
  await b.page.getByLabel("Разрешить обмен комментариями").click();
  await b.page.locator(".so-consent small").waitFor();
  const thread=b.page.locator(".so-thread").first();
  await thread.locator(".so-control").click();
  await thread.getByLabel("Подпись комментария").fill("Северное море");
  await thread.getByLabel("Открытый комментарий").fill("Звук воды");
  await thread.getByRole("button",{name:"Опубликовать комментарий"}).click();
  await thread.getByText("Звук воды",{exact:true}).waitFor();
  await thread.getByRole("button",{name:"Изменить"}).click();
  await thread.getByLabel("Открытый комментарий").fill("Шум волн");
  await thread.getByRole("button",{name:"Сохранить правку"}).click();
  await thread.getByText("Шум волн",{exact:true}).waitFor();
  await thread.getByRole("button",{name:"Ответить"}).click();
  await thread.getByLabel("Открытый комментарий").fill("Дальний прибой");
  await thread.getByRole("button",{name:"Опубликовать комментарий"}).click();
  await thread.locator("blockquote").waitFor();
  if(shots)await thread.screenshot({path:join(shots,"thread.png"),animations:"disabled"});
  assert(await b.page.evaluate(()=>Object.values(localStorage).every(v=>!/Шум волн|Дальний прибой|Северное море/.test(v))));
  await thread.getByRole("button",{name:"Отозвать"}).first().click();
  await thread.getByRole("button",{name:"Подтвердить отзыв"}).click();
  await thread.getByText("Ответ на недоступный комментарий").waitFor();
  await b.page.getByRole("button",{name:"Снять с публикации"}).waitFor();
  assert(await b.page.evaluate(()=>Object.keys(localStorage).some(k=>k.startsWith("altnet.discovery."))&&
    Object.values(localStorage).every(v=>!v.includes("Лунная станция"))));
  await b.page.getByRole("button",{name:"Снять с публикации"}).click();
  await b.page.getByText("Снятие подготовлено.",{exact:false}).waitFor();
  const testRoot=await b.page.evaluate(async()=>{
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    const {createSitePackage}=await import("/src/core/sites/ipfsSitePackage.ts");
    const {cacheVerifiedSite,readCachedSite}=await import("/src/core/sites/ipfsSiteCache.ts");
    const {root,car}=await createSitePackage("Антарктика",[{path:"index.html",title:"Станция на льду",html:"<h1>Полевой дневник</h1><p>Здесь начинается экспедиция.</p><script>document.title=\u0027Автор\u0027</script>"}]);
    await cacheVerifiedSite(car,root,"anon");
    if(await readCachedSite(root,"fast","index.html"))throw Error("Чужая копия");
    await a.rename("anon",{name:"Север",callsign:"Сигнал-1",showcase:{glyph:"wave",palette:"frost",bio:"",items:[{cid:root,title:"Станция на льду"}]}});
    return root;
  });
  const localSearch=b.page.getByLabel("Поиск сообществ и медиа");
  await localSearch.fill("льду");
  const readSite=b.page.getByRole("button",{name:"Открыть в AltNet"});
  await readSite.click();
  const frame=b.page.frameLocator(".browser-page-frame");
  await frame.getByText("Полевой дневник").waitFor();
  const sandbox=await b.page.locator(".browser-page-frame").getAttribute("sandbox");
  assert(sandbox!==null&&sandbox.split(/\s+/).every(t=>!t||t==="allow-scripts"));
  const csp=await frame.locator('meta[http-equiv="Content-Security-Policy" i]').getAttribute("content");
  assert(csp.includes("default-src 'none'")&&csp.includes("connect-src 'none'")&&csp.includes("script-src-attr 'none'"));
  assert.match(csp,/script-src( 'sha256-[a-zA-Z0-9+/=]+')+;/);
  // В документе остаётся только штатная навигация AltNet, сверяем всё содержимое.
  const navigation=await b.page.evaluate(async()=>{
    const {LOCAL_NAV_RUNTIME,LOCAL_NAV_HASH}=await import("/src/core/sites/localPreview.ts");
    return {src:"data:text/javascript;base64,"+btoa(LOCAL_NAV_RUNTIME),integrity:"sha256-"+LOCAL_NAV_HASH,text:""};
  });
  assert.deepEqual(await frame.locator("script").evaluateAll(nodes=>nodes.map(n=>({src:n.src,integrity:n.integrity,text:n.textContent}))),[navigation]);
  assert.notEqual(await frame.locator("html").evaluate(el=>el.ownerDocument.title),"Автор");
  assert(await frame.locator("html").evaluate(()=>{
    try{void window.localStorage;return false;}catch(e){return e.name==="SecurityError";}
  }));
  if(shots)await b.page.screenshot({path:join(shots,"travel-browser.png"),animations:"disabled"});
  await b.page.locator(".browser-return").click();
  assert.equal(await localSearch.inputValue(),"льду");
  await readSite.click();
  await frame.getByText("Полевой дневник").waitFor();
  await b.page.getByRole("button",{name:"Меню браузера",exact:true}).click();
  await b.page.getByRole("button",{name:"Найти публикацию в «Путешествиях»"}).click();
  await b.page.waitForFunction(cid=>document.querySelector(".tr-page input[type=search]")?.value===cid,testRoot);
  assert.equal(await b.page.locator("[data-ds-result]").count(),1);
  console.log("Новинки, подписки, публичные комментарии, продление и переход из браузера проверены");
  await section("mix");
  await hero.getByLabel("Вперёд в подборке").click();
  await hero.getByLabel("Назад в подборке").click();
  await section("film");
  assert.equal(await p.locator("[data-tr-item=film]").count(),2);
  const local=explore.getByRole("searchbox");
  await local.fill("миров далеких");
  assert.equal(await p.locator("[data-tr-play]").count(),1);
  await local.fill("");
  await section("short");
  assert.equal(await p.locator("[data-tr-play]").count(),2);
  await p.locator("[data-tr-hide]").first().click();
  await p.locator("[data-tr-play]").nth(1).waitFor({state:"detached"});
  await p.getByRole("button",{name:"Настроить подборку",exact:true}).click();
  await p.getByText("Вернуть последнее скрытое",{exact:false}).click();
  await p.locator("[data-tr-play]").nth(1).waitFor();
  await p.getByLabel("Персональные рекомендации").uncheck();
  await p.waitForFunction(()=>!document.querySelector(".tr-preferences input").checked);
  await p.getByLabel("Персональные рекомендации").check();
  await p.locator(".tr-preferences").getByRole("button",{name:"Музыка",exact:true}).click();
  await p.locator(".tr-preferences [aria-pressed=true]").waitFor();
  await p.getByRole("button",{name:"Настроить подборку",exact:true}).click();
  await section("live");
  await p.getByText("В анонимном профиле доступны",{exact:false}).waitFor();
  await section("music");
  await p.locator("[data-tr-all]").waitFor();
  const follow= p.locator("[data-tr-follow][aria-pressed=false]").first();
  const author=await follow.getAttribute("aria-label");
  await follow.click();
  const undoFollow=p.getByRole("button",{name:author.replace("Подписаться на канал ","Отписаться от канала ")});
  await undoFollow.click();
  await follow.waitFor();
  const track=p.locator("[data-tr-save][aria-pressed=false]").first();
  const trackName=await track.getAttribute("aria-label");
  await track.click();
  await p.getByRole("button",{name:trackName.replace("Сохранить ","Убрать из сохранённых ")}).click();
  await p.getByRole("button",{name:trackName}).waitFor();
  assert.equal(await p.locator("[data-tr-play]").count(),2);
  assert(!await p.evaluate(()=>Object.values(localStorage).some(x=>/Архитектура звука|миров далеких|"topics":\["m"\]/.test(String(x)))));
  console.log("Путешествия · поиск, три категории медиа, интересы, скрытие и 4 ширины OK");
  await section("music");
  await p.locator(".ds-mix").first().getByRole("button",{name:"В плейлист"}).click();
  await p.locator(".ds-mix").first().getByText("Сохранено").waitFor();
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
  await p.locator(".tw-visit").getByText(/Сетевой запрос не выполнялся/).waitFor();
  assert.equal(await p.locator("[data-tor-open]").count(),0);
  await p.locator(".tw-visit").getByRole("button",{name:"Отмена"}).click();
  await p.locator(".tw-visit").waitFor({state:"detached"});
  await p.locator(".ms-launch").waitFor();
  assert.equal(await p.getByRole("textbox",{name:"Адрес сайта"}).inputValue(),"alt://home");
  assert.equal(await p.locator(".browser-tab--active").getByText(/https?:/i).count(),0);
  await p.evaluate(()=>{location.hash="#section/video";});
  await p.locator("[data-video-open]").first().waitFor();
  await tab("Для вас");
  assert.equal(await p.locator("[data-video-open]").first().getAttribute("data-video-open"),clips[3].cid);
  await p.getByRole("searchbox").fill("Луны");await count(1);
  await p.getByRole("searchbox").fill("");
  await p.evaluate(async({tag,cid})=>{
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    const {announcement}=await import("/src/core/communities/directory.ts");
    const item=announcement({tag,cid,name:"Студия полярников",topic:"a",movie:false});
    await a.rename("anon",{name:"Маяк",callsign:"Сигнал-0",showcase:{glyph:"wave",palette:"amber",bio:"Студия",items:[item]}});
    location.hash="#section/servers";
  },{tag:communityTag,cid:clips[0].cid});
  await p.locator(".altnet-sidebar").getByRole("button",{name:/Студия полярников/}).click();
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
