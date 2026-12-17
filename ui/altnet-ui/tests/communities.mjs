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
  assert.ok(await p.locator(".cm-"+part).evaluate(el=>el.scrollWidth<=el.clientWidth+1&&el.getBoundingClientRect().right<=innerWidth+1),"Ширина "+width);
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
  const cards=p.locator("[data-community]");
  assert.equal(await cards.count(),3);
  await button(p,"Музыка").click();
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
  await view(p,"room",1380,900,"pulse");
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
  await view(p,"room",390,844,"folio");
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
