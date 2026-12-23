import {chromium} from "playwright";
import {CID} from "multiformats/cid";
import {sha256} from "multiformats/hashes/sha2";
import assert from "node:assert/strict";
import {join} from "node:path";

const base=process.env.ALTNET_TEST_URL || "http://127.0.0.1:5174";
const shots=process.env.ALTNET_SHOTS;
const client=await chromium.launch(process.env.DESIGN_BROWSER?{executablePath:process.env.DESIGN_BROWSER}:{});
const errors=[],pages=[];
const roots=await Promise.all([0,1,2].map(async n=>CID.createV1(0x71,
  await sha256.digest(new TextEncoder().encode("alt-community-"+n))).toString()));
const button=(p,name)=>p.getByRole("button",{name,exact:true});
const card=p=>p.evaluate(async()=>{
  const {accountService:a}=await import("/src/core/identity/accountService.ts");
  return {id:a.getSnapshot().profiles.anon.id,token:await a.exportCard("anon")};
});
async function view(p,part,width,height,theme){
  await p.setViewportSize({width,height});
  await p.evaluate(async theme=>{
    document.documentElement.dataset.appearance=theme;
    document.querySelector(".altnet-client-layout").dataset.appearance=theme;
    await document.fonts.ready;
    await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
  },theme);
  assert.ok(await p.locator(part==="travel-agenda"?".tr-page":".cm-"+part).evaluate(el=>el.scrollWidth<=el.clientWidth+1&&el.getBoundingClientRect().right<=innerWidth+1),"Ширина "+width);
  if(shots)await p.screenshot({path:join(shots,part+"-"+width+".png"),animations:"disabled"});
}
try{
  for(const [i,name] of ["Маяк","Север","Орбита"].entries()){
    const p=await client.newPage({viewport:{width:1380,height:900},reducedMotion:"reduce",locale:"ru-RU"});
    pages.push(p);p.setDefaultTimeout(12000);
    p.on("pageerror",e=>errors.push(e.message));
    let live=false;
    await p.route(/^https?:/,route=>{
      const origin=new URL(route.request().url()).origin;
      if(origin===base)return route.continue();
      if(live)errors.push("Запрос вне клиента "+origin);
      return route.abort();
    });
    await p.addInitScript(()=>{
      localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');
      localStorage.setItem("altnet.appearance.v1","pulse");
    });
    await p.goto(base+"/admin#section/profile");
    await p.locator('[data-identity-state=absent]').waitFor();
    await p.evaluate(async({i,name,roots})=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      await a.register({name,callsign:"Сигнал-"+i,fastName:name,fastCallsign:"Станция-"+i,deviceName:"Стенд",password:"Fixture only test 2026"});
      if(i){
        const items=i===1?[{title:"▶ Полярный свет",cid:roots[0]}]:[{title:"Мастерская звука",cid:roots[1]}];
        await a.rename("anon",{name,callsign:"Сигнал-"+i,showcase:{glyph:i===1?"comet":"wave",palette:i===1?"frost":"amber",bio:"Открытая студия",items}});
      }
      location.hash="#section/explore";
    },{i,name,roots});
    live=true;
    await p.locator("[data-communities=anon]").waitFor().catch(async e=>{
      console.error("Этап",i,errors,await p.evaluate(()=>[location.hash,document.querySelector("main")?.className,
        document.querySelector("[data-identity-state]")?.dataset.identityState,document.querySelector("h1")?.textContent]));
      throw e;
    });
    if(!i)continue;
    await p.locator("[data-community-create]").click();
    await p.locator("[data-community-source]").selectOption(roots[i-1]);
    await p.locator("[data-community-topic]").selectOption(i===1?"a":"m");
    await p.locator("[data-community-publish]").click();
    await p.locator("[data-community-room]").waitFor();
  }
  const [p,b,c]=pages;
  await c.locator(".cm-room .an-text-action").first().click();
  await c.locator("[data-community-create]").click();
  await c.locator("[data-community-cid]").fill("https://example.invalid");
  await c.locator("[data-community-name]").fill("Атлас маршрутов");
  await c.locator("[data-community-publish]").click();
  await c.locator(".cm-form [role=alert]").waitFor();
  await c.locator("[data-community-cid]").fill("ipfs://"+roots[2]);
  await c.locator("[data-community-publish]").click();
  await c.locator("[data-community-room]").waitFor();
  await c.locator("[data-community-site]").click();
  const address=c.getByRole("textbox",{name:"Адрес сайта"});
  await address.waitFor();
  assert.ok((await address.inputValue()).includes(roots[2]));
  await c.locator(".browser-return").click();
  await c.locator('[data-community-room="'+roots[2]+'"]').waitFor();
  const bc=await card(b),cc=await card(c);
  await p.evaluate(async list=>{
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    for(const entry of list)await a.trustContact("anon",entry.token,entry.id);
  },[bc,cc]);
  await b.evaluate(async entry=>{
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    await a.trustContact("anon",entry.token,entry.id);
  },await card(p));
  await b.locator("[data-room-create]").click();
  await b.locator("[data-room-name]").fill("Редакция");
  await b.locator("[data-room-min]").selectOption("moderator");
  await b.locator("[data-room-create-add]").click();
  await b.locator('[data-room-channel][aria-pressed=true]',{hasText:"Редакция"}).waitFor();
  await b.locator("[data-room-text]").fill("Только для модераторов");
  await b.locator("[data-room-post-add]").click();
  await b.locator("[data-room-post]").waitFor();
  await b.locator('[data-room-channel="1"]').click();
  await b.locator("[data-room-text]").fill("Увидимся в субботу на съёмке.");
  await b.locator("[data-room-post-add]").click();
  await b.locator("[data-room-post]",{hasText:"субботу"}).waitFor();
  await b.locator("[data-room-role]").selectOption("writer");
  await b.locator(".gc-admin summary",{hasText:"Персональная ссылка"}).click();
  await button(b,"Создать ссылку").click();
  const link=await b.getByLabel("Ссылка сервера").inputValue();
  assert.ok(link.startsWith("alt://server/v1/"));
  await button(p,"На сервер по ссылке").click();
  const entry=p.locator(".gc-join");
  const source=entry.getByLabel("Устройство владельца");
  await source.selectOption(await source.locator('option[value^="'+bc.id+'"]').getAttribute("value"));
  await entry.getByLabel("Вставьте ссылку").fill(link);
  await button(entry,"Проверить ссылку").click();
  await button(entry,"Запросить вход").waitFor();
  await button(entry,"Закрыть").click();
  const links=b.locator(".gc-admin summary",{hasText:"Действующие ссылки"});
  await links.click();
  await button(b,"Отозвать ссылку").click();
  await links.waitFor({state:"detached"});
  await b.locator("[data-room-grant]").click();
  await b.locator('[data-room-granted="writer"]').waitFor();
  const tab=name=>b.locator("[data-sv-tab="+name+"]").click();
  const panel=b.locator(".sv-panel");
  await tab("style");
  await button(panel,"Вершины").click();
  await button(panel,"Оттенок 3").click();
  await panel.locator("[name=about]").fill("Снимаем северное сияние и делимся находками.");
  await panel.locator("[name=rules]").fill("Публикуйте свои работы и уважайте авторов.");
  await button(panel,"Сохранить оформление").click();
  await b.locator("[data-sv-about]").waitFor();
  await tab("roles");
  await panel.locator("[name=name]").fill("Фотограф");
  await panel.locator("[value=events]").check();
  await button(panel,"Добавить роль").click();
  await panel.locator("[data-sv-role]").waitFor();
  await tab("people");
  await panel.locator("details[data-sv-member] summary").click();
  await panel.locator("[name=role]").check();
  await button(panel,"Применить роли").click();
  await panel.locator("summary .sv-chip").waitFor();
  await tab("channels");
  await panel.locator("[name=title]").fill("Экспедиции");
  await button(panel,"Создать категорию").click();
  await button(panel,"Экспедиции").waitFor();
  await panel.locator("select[name=category]").selectOption({label:"Экспедиции"});
  await button(panel,"Сохранить канал").click();
  await b.locator(".sv-category small",{hasText:"Экспедиции"}).waitFor();
  await tab("safety");
  await panel.locator(".sv-audit",{hasText:"Права канала"}).waitFor();
  await panel.locator("[name=spam]").selectOption("strict");
  await panel.locator("[name=autonomous]").check();
  await button(panel,"Применить защиту").click();
  await panel.locator(".sv-audit",{hasText:"Защита сервера"}).waitFor();
  await tab("roles");await tab("safety");
  assert.equal(await panel.locator("[name=spam]").inputValue(),"strict");
  assert.ok(await panel.locator("[name=autonomous]").isChecked());
  for(const [w,h,t] of [[1380,900,"pulse"],[834,1130,"folio"],[390,844,"pulse"],[320,700,"folio"]]){
    await view(b,"room",w,h,t);
    assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1),"Защита "+w);
    await panel.locator("[data-sv-defense]").evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
    if(shots)await b.screenshot({path:join(shots,"duty-"+w+".png"),animations:"disabled"});
  }
  await b.setViewportSize({width:1380,height:900});
  await tab("agenda");
  await panel.locator("[data-sv-new]").click();
  await panel.locator("[name=title]").fill("Охота за сиянием");
  await panel.locator("[name=detail]").fill("Обсуждаем маршрут и выбираем место для съёмки.");
  await panel.locator("[name=start]").fill(new Date(Date.now()+(10-new Date().getTimezoneOffset())*60000).toISOString().slice(0,16));
  await button(panel,"Добавить на афишу").click();
  await panel.locator("[data-sv-going]").click();
  await panel.locator("[data-sv-count]",{hasText:"1"}).waitFor();
  const reminder=b.locator(".gc-notice",{hasText:"Скоро начнётся мероприятие"});
  await reminder.waitFor();
  assert.ok(!(await reminder.innerText()).includes("Охота за сиянием"));
  const watch=b.locator(".gc-watch");
  await button(watch,"Уведомления").click();
  await watch.getByLabel("Напомнить об участии").selectOption("5");
  await button(watch,"Сохранить уведомления").click();
  await watch.getByText("Настройки сохранены").waitFor();
  await reminder.waitFor({state:"detached"});
  await button(watch,"Уведомления").click();
  assert.equal(await watch.getByLabel("Напомнить об участии").inputValue(),"5");
  await button(watch,"Уведомления").click();
  for(const [w,h,t] of [[1380,900,"pulse"],[834,1130,"folio"],[390,844,"pulse"],[320,700,"folio"]]){
    await view(b,"room",w,h,t);
    assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1),"Афиша "+w);
    if(shots){
      await panel.evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
      await b.screenshot({path:join(shots,"server-"+w+".png"),animations:"disabled"});
    }
    await tab("roles");
    assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1),"Роли "+w);
    if(shots){
      await panel.evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
      await b.screenshot({path:join(shots,"roles-"+w+".png"),animations:"disabled"});
    }
    await tab("agenda");
  }
  await tab("agenda");
  await tab("style");
  for(const [w,h,t] of [[1380,900,"pulse"],[390,844,"folio"]]){
    await view(b,"room",w,h,t);
    await panel.locator(".sv-art").evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
    if(shots)await b.screenshot({path:join(shots,"cover-"+w+".png"),animations:"disabled"});
  }
  await tab("style");
  assert.ok(await b.evaluate(()=>!JSON.stringify(localStorage).includes("Охота за сиянием")));
  await b.locator("[data-room-prepare]").click();
  await b.locator("[data-room-send]").waitFor();
  assert.ok(await b.evaluate(()=>Object.keys(localStorage).some(k=>k.startsWith("altnet.channels."))&&
    !JSON.stringify(localStorage).includes("Только для модераторов")));
  for(const [width,height,theme] of [[1380,900,"pulse"],[390,844,"folio"],[320,700,"pulse"]]){
    await b.locator(".cr-panel").evaluate(el=>el.scrollIntoView({block:"start"}));
    await view(b,"room",width,height,theme);
    if(shots){
      await b.locator(".cr-panel").evaluate(el=>el.scrollIntoView({block:"start",behavior:"instant"}));
      await b.screenshot({path:join(shots,"channels-"+width+".png"),animations:"disabled"});
      await b.locator("[data-room-send]").evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
      await b.screenshot({path:join(shots,"send-"+width+".png"),animations:"disabled"});
    }
  }
  await b.setViewportSize({width:1380,height:900});
  // В изолированных профилях Playwright переносим только настоящий
  // зашифрованный конверт. Доставку через сеть проверяют сценарии трёх ВМ.
  const relay=async(from,to)=>{
    const envelope=await from.evaluate(async()=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      const own=a.getSnapshot().profiles.anon;
      const mailbox=a.mailbox;
      try{
        const packet=new Promise(resolve=>{
          a.mailbox=async action=>{resolve(action.packet);return "unchanged";};
        });
        document.querySelector("[data-room-send]").click();
        const token=await Promise.race([packet,new Promise((_,reject)=>setTimeout(()=>reject(Error("Нет конверта")),3000))]);
        return {id:own.id,device:own.deviceId,token};
      }finally{a.mailbox=mailbox;}
    });
    assert.match(envelope.token,/^alt:\/\/community\/v1\//);
    await to.evaluate(async delivery=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      await a.rooms("anon",a.getSnapshot().profiles.anon.id,{op:"incoming",...delivery});
    },envelope);
  };
  await relay(b,p);
  await p.locator("[data-room-invite]").waitFor();
  const cards=p.locator("[data-community]");
  assert.equal(await cards.count(),3);
  await button(p.getByRole("group",{name:"Категория"}),"Музыка").click();
  assert.equal(await cards.count(),1);
  await button(p,"Все").click();
  await p.getByRole("searchbox").fill("СИГНАЛ-2");
  assert.equal(await cards.count(),2);
  await p.getByRole("searchbox").fill("");
  for(const dims of [[1380,900,"pulse"],[834,1130,"folio"],[390,844,"pulse"],[320,640,"folio"]]){
    await view(p,"page",...dims);
  }
  await p.setViewportSize({width:1380,height:900});
  const first=p.locator('[data-community="'+roots[0]+'"]');
  await first.locator("summary").click();
  assert.equal(await p.locator("[data-community-open]").count(),0);
  assert.equal(await p.locator("iframe").count(),0);
  await first.locator("[data-community-join]").click();
  await p.locator("[data-community-room]").waitFor();
  await p.locator('[data-room-access="writer"]').waitFor();
  assert.equal(await p.locator("[data-room-channel]").count(),1);
  assert.ok(!(await p.locator(".cr-panel").textContent()).includes("Редакция"));
  assert.equal(await p.locator("[data-room-grant]").count(),0);
  await p.locator(".sv-panel .sv-chip",{hasText:"Фотограф"}).waitFor();
  await p.locator(".cm-horizon .sv-art").waitFor();
  await p.locator(".sv-category small",{hasText:"Экспедиции"}).waitFor();
  assert.equal(await p.locator("[data-sv-tab]").count(),1);
  await p.locator("[data-sv-tab=agenda]").click();
  await p.locator("[data-sv-event]",{hasText:"Охота за сиянием"}).waitFor();
  await p.locator("[data-sv-tab=agenda]").click();
  await view(p,"room",1380,900,"pulse");
  await p.locator("[data-server-discover]").click();
  await p.locator("[data-tr-tab=live]").click();
  const event=p.locator("[data-tr-show=event]",{hasText:"Охота за сиянием"});
  await event.waitFor();
  await view(p,"travel-agenda",1380,900,"pulse");
  await event.getByRole("button",{name:"К мероприятию"}).click();
  await p.locator("[data-sv-event]",{hasText:"Охота за сиянием"}).waitFor();
  await p.locator("[data-server-discover]").click();
  await first.locator("[data-community-open]").waitFor();
  await p.locator('.an-rail-link[aria-label="Лента"]').click();
  await button(p,"Открыть сервер Полярный свет").click();
  await p.keyboard.press("Control+k");
  const quick=p.getByRole("combobox",{name:"Поиск по разделам и беседам"});
  await quick.fill("Полярный свет");
  await quick.press("Enter");
  await quick.waitFor({state:"detached"});
  await p.locator("[data-community-room]").waitFor();
  await p.locator('[data-room-access="writer"]').waitFor();
  await view(p,"room",390,844,"folio");
  await p.locator("[data-room-text]").fill("Собираемся у полярной станции?");
  await p.locator("[data-room-post-add]").click();
  await p.locator("[data-room-send]").waitFor();
  if(shots){
    await p.locator(".cr-panel").evaluate(el=>el.scrollIntoView({block:"start",behavior:"instant"}));
    await p.screenshot({path:join(shots,"writer-390.png"),animations:"disabled"});
  }
  await relay(p,b);
  await b.locator("[data-room-review]").waitFor();
  await b.locator("[data-room-allow=false]").click();
  await b.locator("[data-room-review]").waitFor({state:"detached"});
  assert.equal(await b.locator("[data-room-post]").count(),1);
  const pc=await card(p);
  for(const [page,list] of [[b,[cc]],[c,[bc,pc]]])await page.evaluate(async list=>{
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    for(const entry of list)await a.trustContact("anon",entry.token,entry.id);
  },list);
  const target=async entry=>b.locator("[data-room-peer]").selectOption(
    await b.locator('[data-room-peer] option[value^="'+entry.id+':"]').getAttribute("value"));
  await target(cc);
  await b.locator("[data-room-role]").selectOption("writer");
  await b.locator("[data-room-auto]").check();
  await b.locator("[data-room-mesh]").check();
  await b.locator("[data-room-grant]").click();
  await b.locator('[data-room-granted="writer"]').waitFor();
  await target(pc);
  await b.locator("[data-room-auto]").check();
  await b.locator("[data-room-mesh]").check();
  await b.locator("[data-room-grant]").click();
  await b.locator("[data-room-prepare]").click();
  await b.locator("[data-room-send]").waitFor();
  await relay(b,p);
  await p.locator("[data-room-connect]").click();
  await p.locator("[data-room-send]").waitFor();
  await relay(p,b);
  await p.locator("[data-room-live=active]").waitFor();
  await p.locator("[data-room-storage]").click();
  await p.locator("[data-room-volunteer]").click();
  await p.locator("[data-room-send]").waitFor();
  await relay(p,c);
  await p.locator("[data-room-paired=waiting]").waitFor();
  assert.ok(await p.locator("[data-room-restore]").isDisabled());
  assert.ok(!(await p.locator(".cr-backup").textContent()).includes("Редакция"));
  await p.locator("[data-room-text]").fill("Собираемся у полярной станции?");
  await p.locator("[data-room-text]").press("Enter");
  await p.locator("[data-room-waiting]").waitFor();
  assert.equal(await p.locator("[data-room-send]").count(),0);
  for(const [width,height,theme] of [[1380,900,"pulse"],[834,1130,"folio"],[390,844,"folio"],[320,700,"pulse"]]){
    await view(p,"room",width,height,theme);
    await p.locator(".cr-panel").evaluate(el=>el.scrollIntoView({block:"start",behavior:"instant"}));
    if(shots){
      await p.screenshot({path:join(shots,"chat-"+width+".png"),animations:"disabled"});
      await p.locator(".cr-pair").evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
      await p.screenshot({path:join(shots,"keepers-"+width+".png"),animations:"disabled"});
    }
  }
  await p.setViewportSize({width:390,height:844});
  await p.locator("[data-room-stop]").click();
  await p.locator("[data-room-send]").waitFor();
  await relay(p,c);
  await p.locator("[data-room-volunteer]").waitFor();
  await p.locator("[data-server-video]").click();
  await p.locator('[data-video-open="'+roots[0]+'"]').waitFor();
  await button(p,"Вернуться на сервер").click();
  await p.locator("[data-community-room]").waitFor();
  await p.evaluate(async()=>{
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    const {setPrivacyProfile}=await import("/src/core/settings/profile.ts");
    await setPrivacyProfile("fast");
    if((await a.memberships("fast",a.getSnapshot().profiles.fast.id)).length)throw Error("Чужой профиль");
  });
  await p.locator("[data-community-room]").waitFor({state:"detached"});
  await p.evaluate(async()=>{
    const {setPrivacyProfile}=await import("/src/core/settings/profile.ts");
    await setPrivacyProfile("anon");
  });
  await p.locator("[data-community-room]").waitFor();
  await p.locator("[data-community-leave]").click();
  await p.locator("[data-community-confirm]").click();
  await first.locator("summary").click();
  await first.locator("[data-community-join]").click();
  await p.locator("[data-community-room]").waitFor();
  await p.locator(".cm-room .an-text-action").first().click();
  await first.locator("[data-community-open]").waitFor();
  await b.locator("[data-community-edit]").click();
  await b.locator("[data-community-name]").fill("Северное сияние");
  await b.locator("[data-community-publish]").click();
  await b.getByRole("heading",{name:"Северное сияние"}).waitFor();
  await p.evaluate(async entry=>{
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    await a.trustContact("anon",entry.token,entry.id);
  },await card(b));
  await first.getByRole("heading",{name:"Северное сияние"}).waitFor();
  await first.locator("[data-community-open]").waitFor();
  await b.locator("[data-community-edit]").click();
  await b.locator("[data-community-withdraw]").click();
  await b.locator("[data-community-publish]").click();
  await b.locator("[data-communities]").waitFor();
  await p.evaluate(async entry=>{
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    await a.trustContact("anon",entry.token,entry.id);
  },await card(b));
  await first.waitFor({state:"detached"});
  await p.locator(".cm-missing summary").click();
  await p.locator("[data-community-forget]").click();
  await p.locator(".cm-missing").waitFor({state:"detached"});
  assert.deepEqual(errors,[]);
  console.log("Три профиля, объявления, поиск, фильтры, предпросмотр, вступление, видео, смена профиля, выход и отзыв проверены.");
}finally{await client.close();}
