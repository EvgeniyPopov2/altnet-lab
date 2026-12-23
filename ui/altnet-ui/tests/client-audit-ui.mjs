import {chromium,firefox} from "playwright";
import assert from "node:assert/strict";
import {join} from "node:path";
const origin=process.env.BROWSER_ORIGIN;
assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/);
const folder=process.env.BROWSER_EVIDENCE;
for(const engine of [chromium,firefox]){
  const browser=await engine.launch();
  try{
    for(const width of [1380,390]){
      const ctx=await browser.newContext({viewport:{width,height:844},reducedMotion:"no-preference"});
      const errors=[],out=[];
      try{
        await ctx.route("**/*",route=>{
          const u=new URL(route.request().url());
          if(["https:","http:"].includes(u.protocol)&&u.origin!==origin){
            if(!/^(ff|gc)\.kis\.v2\.scr\.kaspersky-labs\.com$/.test(u.hostname))out.push(u.hostname);
            return route.abort();
          }
          return route.continue();
        });
        const page=await ctx.newPage();
        page.setDefaultTimeout(13000);
        page.on("pageerror",error=>errors.push(error.message));
        await page.goto(origin+"/admin#section/profile");
        await page.locator("[data-identity-state=absent]").waitFor();
        const contact=await page.evaluate(async()=>{
          const {accountService:a}=await import("/src/core/identity/accountService.ts");
          await a.register({name:"Лёд",callsign:"Маяк-1",deviceName:"Стенд",fastName:"Лёд",fastCallsign:"Ветер-1",password:crypto.randomUUID()});
          const {createAccount,invitation}=await import("/src/core/identity/account.ts");
          const {session}=await createAccount({name:"Проводник",callsign:"Кедр-7",fastName:"Звук",fastCallsign:"Река-4",deviceName:"Узел",password:crypto.randomUUID()});
          const card=invitation(session,"anon");
          const peer=await a.inspectContact("anon",card);
          await a.trustContact("anon",card,session.personas.anon.id);
          return {contact:peer.id,device:peer.devices[0].id};
        });
        const shot=async label=>{
          if(folder&&engine===chromium)await page.screenshot({path:join(folder,label+"-"+width+".png"),animations:"disabled"});
        };
        async function section(id,selector){
          await page.evaluate(id=>{location.hash="#section/"+id;},id);
          await page.locator(selector).first().waitFor();
          await page.waitForTimeout(360);
          assert.doesNotMatch(await page.locator("body").innerText(),/Henk|Валерыч|Crystallick|War Thunder|Cheburashka Lab|dencoldgrey|Curd_one|Добавить тестовое устройство/i);
        }
        await section("feed",".an-home-row");
        await shot("contacts");
        const room=page.locator('section[data-identity-contact="'+contact.contact+'"]');
        await page.getByRole("button",{name:"Открыть беседу Проводник"}).click();
        await room.waitFor();
        await page.evaluate(async to=>{
          const {configure}=await import("/src/core/identity/dialogSync.ts");
          await configure("anon",to,{archive:true});
        },contact);
        await section("messages","[data-section=messages]");
        if(width<768)await page.locator(".altnet-mobile-list-button").click();
        await page.locator(".dm-folders").waitFor();
        await page.locator(".dm-folders").getByRole("button",{name:"Архив",exact:true}).click();
        await page.locator(".altnet-sidebar").getByRole("button",{name:/Проводник/}).click();
        await section("feed",".an-overview");
        await page.getByText("Все беседы в архиве.").waitFor();
        assert.equal(await page.locator(".an-home-row").count(),0);
        const search=async term=>{
          await page.keyboard.press("Control+k");
          const input=page.getByLabel("Поиск по разделам и беседам");
          await input.fill(term);
          return input;
        };
        await (await search("Кедр-7")).press("Enter");
        await room.waitFor();
        await section("security","[data-security-center] [data-identity-device]");
        await shot("security");
        await section("feed",".an-overview");
        await page.getByRole("button",{name:"Приватный быстрый",exact:true}).click();
        await page.locator(".an-net button[aria-pressed=true]",{hasText:"быстрый"}).waitFor();
        await search("Кедр-7");
        assert.equal(await page.locator(".an-quick-sheet [role=option]").count(),0);
        await page.keyboard.press("Escape");
        await section("security",'[data-security-center=fast] [data-identity-device]');
        assert.equal(await page.locator("[data-identity-device] b").textContent(),"Стенд");
        await page.locator("[data-security-lock]").click();
        await page.locator("[data-identity-device]").waitFor({state:"detached"});
        await section("messages","[data-dialog-empty]");
        await page.locator("[data-dialog-empty] button").first().click();
        await page.locator("[data-identity-state=locked]").waitFor();
        await section("security","[data-security-center]");
        const panic=page.locator("[data-security-panic]");
        assert.equal(await panic.getAttribute("aria-pressed"),"false");
        await page.evaluate(()=>{
          const save=Storage.prototype.setItem;
          Storage.prototype.setItem=function(key,value){
            if(key.startsWith("altnet.panic.")||key.startsWith("altnet.settings.voiceVideo."))
              throw new DOMException("Test quota","QuotaExceededError");
            return save.call(this,key,value);
          };
        });
        await panic.click();
        await page.getByText("Не удалось изменить режим паники",{exact:true}).waitFor({state:"attached"});
        assert.equal(await panic.getAttribute("aria-pressed"),"false");
        await section("av-settings",".vv-content");
        await page.getByLabel("Громкость звука").press("ArrowLeft");
        await page.getByText(/Настройки устройства не сохранены/).waitFor();
        assert.deepEqual(errors,[]);
        assert.deepEqual(out,[]);
        console.log(engine.name(),width,"контакт, архив, быстрый переход, смена профиля, блокировка OK");
      }finally{await ctx.close();}
    }
  }finally{await browser.close();}
}
