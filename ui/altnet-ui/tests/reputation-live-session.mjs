import assert from "node:assert/strict";
import { chromium } from "playwright";
import { mkdir } from "node:fs/promises";

const browser = await chromium.launch({executablePath:process.env.DESIGN_BROWSER || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"});
const base = process.env.ALTNET_TEST_URL || "http://127.0.0.1:5189";
const context = await browser.newContext({viewport:{width:1440,height:900},reducedMotion:"reduce"});
const page = await context.newPage();
page.setDefaultTimeout(20000);
const failures=[];
page.on("pageerror",error=>failures.push(error.message));
await page.addInitScript(()=>{
  localStorage.setItem("altnet.profile.v1","fast");
  localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');
  const fixture=window.reputationSessionFixture={enable:0,close:0,ack:0,send:0,item:null,room:"fixture-room",calls:[]};
  window.altNetVoice={air(op,raw) {
    fixture.calls.push(op);
    const arg=JSON.parse(raw);
    if(op==="airEndpoint")return Promise.resolve({device:arg.device,address:"200::1",certificate:btoa("x".repeat(160))});
    if(op==="airEnable") {fixture.trust=arg.sync.peers.map(p=>p.entryTrust);fixture.enable++;return Promise.resolve({available:[]});}
    if(op==="airClose") {fixture.close++;return Promise.resolve(null);}
    if(op==="airPoll")return Promise.resolve({room:fixture.room,host:null,roster:[],delivery:{},invite:null,
      state:{phase:"connected",self:"me",peer:"other",muted:false,localLevel:0,remoteLevel:0}});
    if(op==="airReputationNext")return Promise.resolve(fixture.item);
    if(op==="airReputationAck") {fixture.ack++;fixture.item=null;return Promise.resolve(null);}
    if(op==="airReputationDiscard")throw Error("Достоверная оценка отклонена");
    if(op==="airReputationSend") {
      if(!navigator.userActivation.isActive) throw Error("Нужен жест пользователя");
      fixture.send++;
      return Promise.resolve({id:"f".repeat(64)});
    }
    return Promise.resolve(null);
  }};
});

try {
  await page.goto(base+"/admin#section/profile");
  await page.locator('[data-identity-state="absent"]').waitFor();
  await page.locator('[data-identity-open="register"]:visible').click();
  for (const [name,value] of Object.entries({password:"local-test-password-2026",confirmPassword:"local-test-password-2026",
    name:"Тест",callsign:"Маяк",fastName:"Быстрый тест",fastCallsign:"Эфир",deviceName:"Станция"}))
    await page.locator('[data-identity-field="'+name+'"]:visible').fill(value);
  await page.locator('[data-identity-action="register"]:visible').click();
  await page.locator('[data-identity-state="unlocked"]').waitFor();
  await page.getByText("Показать код восстановления",{exact:true}).click();
  await page.getByRole("checkbox",{name:"Я сохранил копию и код отдельно"}).check();
  await page.locator('[data-identity-action="backup-done"]:visible').click();
  await page.locator('[data-identity-mode="fast"]').click();
  const selfId=await page.locator('[data-identity-value="fingerprint"]:visible').getAttribute("title");
  await page.evaluate(async selfId=>{
    const {createAccount,invitation,signReputationStatement}=await import("/src/core/identity/account.ts");
    const {digest}=await import("/src/core/identity/accountCrypto.ts");
    const options={password:"local-test-password-2026",name:"Тест",callsign:"Маяк",
      fastName:"Друг",fastCallsign:"Эфир",deviceName:"Станция"};
    const author=await createAccount(options);
    const sender=author.session.personas.fast.id;
    const token=await signReputationStatement(author.session,"fast",{
      kind:"person",id:selfId,mark:"trusted",label:"Личное"});
    window.reputationSessionFixture.pending={id:await digest(token),sender,
      device:author.session.deviceIds.fast,token};
    window.reputationSessionFixture.contactCard=invitation(author.session,"fast");
    window.reputationSessionFixture.contact=sender;
  },selfId);
  await page.locator('[data-identity-open="receive"]:visible').click();
  await page.locator('[data-identity-field="card"]:visible').fill(await page.evaluate(()=>window.reputationSessionFixture.contactCard));
  await page.locator('[data-identity-action="preview"]:visible').click();
  await page.locator('[data-identity-field="expectedFingerprint"]:visible').fill(await page.evaluate(()=>window.reputationSessionFixture.contact));
  await page.locator('[data-identity-action="trust"]:visible').click();
  await page.locator(".id-contact-list button").filter({hasText:"Друг"}).waitFor();
  try { await page.waitForFunction(()=>window.reputationSessionFixture.enable>=1,null,{timeout:5000}); }
  catch(error) {
    console.error(await page.evaluate(async()=>({calls:window.reputationSessionFixture.calls,
      enabled:!!window.altNetVoice?.air,selected:localStorage.getItem("altnet.profile.v1"),
      visible:document.body.innerText.slice(0,400)})));
    throw error;
  }
  await page.waitForTimeout(1000);
  const before=await page.evaluate(()=>({enable:window.reputationSessionFixture.enable,close:window.reputationSessionFixture.close}));
  await page.evaluate(()=>{window.reputationSessionFixture.item=window.reputationSessionFixture.pending;});
  await page.waitForFunction(()=>window.reputationSessionFixture.ack===1);
  await page.waitForTimeout(1100);
  assert.deepEqual(await page.evaluate(()=>({enable:window.reputationSessionFixture.enable,close:window.reputationSessionFixture.close})),before);
  await page.locator('[data-profile-card="self"] [data-card-tab="opinions"]').click();
  const verified=page.locator('[data-profile-card="self"] .rep-summary');
  await verified.locator('[data-reputation-count="trusted"] dd').filter({hasText:"1"}).waitFor();
  assert.match(await verified.locator('li').innerText(),/Друг/);
  await page.getByRole("button",{name:"Репутация",exact:true}).first().click();
  await page.locator("[data-reputation-target-contact]").selectOption(selfId);
  await page.locator("[data-reputation-summary]").click();
  await page.locator('[data-reputation-count="trusted"] dd').filter({hasText:"1"}).waitFor();
  assert.match(await page.locator(".rep-summary").innerText(),/могут принадлежать одному человеку/);
  const screenshots=process.env.ALTNET_REPUTATION_SCREENSHOTS || "H:/CodexData/Projects/Altnet 2.0/reputation-network-qa";
  await mkdir(screenshots,{recursive:true});
  await page.locator("[data-reputation-network]").scrollIntoViewIfNeeded();
  await page.screenshot({path:screenshots+"/desktop.png",animations:"disabled"});
  await page.setViewportSize({width:390,height:844});
  await page.locator("[data-reputation-network]").scrollIntoViewIfNeeded();
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  await page.screenshot({path:screenshots+"/mobile.png",animations:"disabled"});
  await page.getByRole("button",{name:"Оформление",exact:true}).click();
  await page.getByRole("radio",{name:"Фолио",exact:true}).check();
  await page.getByRole("button",{name:"Готово",exact:true}).click();
  const light=await page.evaluate(()=>{
    const header=document.querySelector(".altnet-header");
    const title=[...header.querySelectorAll("div")].find(node=>node.textContent.trim()==="Репутация");
    const panic=[...header.querySelectorAll("button")].find(node=>node.textContent.includes("Паника"));
    return {heading:getComputedStyle(title).color,panic:getComputedStyle(panic).color,background:getComputedStyle(header).backgroundColor};
  });
  assert.notEqual(light.heading,"rgb(255, 255, 255)");
  assert.notEqual(light.panic,"rgb(255, 255, 255)");
  await page.screenshot({path:screenshots+"/mobile-light.png",animations:"disabled"});
  await page.getByRole("button",{name:"Оформление",exact:true}).click();
  await page.getByRole("radio",{name:"Пульс",exact:true}).check();
  await page.getByRole("button",{name:"Готово",exact:true}).click();
  await page.setViewportSize({width:1440,height:900});
  await page.getByRole("button",{name:"Профиль",exact:true}).first().click();
  await page.locator(".id-contact-list button").filter({hasText:"Друг"}).click();
  await page.locator('[data-reputation-control="person"] select').selectOption("caution");
  // A local trust change must refresh the route policy. Receipt ACK above must not.
  await page.waitForFunction(()=>window.reputationSessionFixture.trust?.includes("caution"));
  const changed=await page.evaluate(()=>({enable:window.reputationSessionFixture.enable,close:window.reputationSessionFixture.close}));
  assert.deepEqual(changed,{enable:before.enable+1,close:before.close+1});
  await page.getByRole("button",{name:"Репутация",exact:true}).first().click();
  await page.getByRole("button",{name:"Поделиться отметкой «Друг»"}).click();
  await page.locator("[data-reputation-recipient]").selectOption(await page.evaluate(()=>window.reputationSessionFixture.contact));
  await page.locator("[data-reputation-prepare]").click();
  await page.locator("[data-reputation-send]").waitFor();
  assert.equal(await page.evaluate(()=>window.reputationSessionFixture.send),0);
  await page.locator("[data-reputation-send]").click();
  await page.locator("[data-reputation-queued]").waitFor();
  assert.equal(await page.evaluate(()=>window.reputationSessionFixture.send),1);
  await page.getByRole("button",{name:"Профиль",exact:true}).first().click();
  await page.locator(".id-contact-list button").filter({hasText:"Друг"}).click();
  await page.getByRole("button",{name:"Удалить контакт",exact:true}).click();
  await page.locator('[data-identity-action="remove-contact"]:visible').click();
  await page.waitForFunction(old=>window.reputationSessionFixture.close>old,changed.close);
  await page.waitForFunction(old=>window.reputationSessionFixture.enable>old,changed.enable);
  const closing=await page.evaluate(()=>window.reputationSessionFixture.close);
  await page.locator('[data-identity-action="lock"]:visible').click();
  await page.waitForFunction(old=>window.reputationSessionFixture.close>old,closing);
  assert.deepEqual(failures,[]);
  console.log("Приём и ACK не перезапускают сессию; удаление контакта и блокировка завершают прежний маршрут.");
} finally {
  await context.close();
  await browser.close();
}
