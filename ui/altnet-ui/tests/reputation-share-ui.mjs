import assert from "node:assert/strict";
import { chromium } from "playwright";

const browser=await chromium.launch({executablePath:process.env.DESIGN_BROWSER || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"});
const password="Local fixture 61 account", base=process.env.ALTNET_TEST_URL || "http://127.0.0.1:5199";
const field=(p,n)=>p.locator('[data-identity-field="'+n+'"]:visible');
const action=(p,n)=>p.locator('[data-identity-action="'+n+'"]:visible').click();
const open=(p,n)=>p.locator('[data-identity-open="'+n+'"]:visible').click();
const state=(p,n)=>p.locator('[data-identity-state="'+n+'"]:visible').waitFor();
async function participant(width,name) {
  const context=await browser.newContext({viewport:{width,height:width<600?844:970},reducedMotion:"reduce"});
  const page=await context.newPage(); page.setDefaultTimeout(15000);
  await page.goto(base+"/admin#section/profile"); await state(page,"absent"); await open(page,"register");
  for (const [k,v] of Object.entries({name:"Профиль "+name,callsign:"Тихий "+name,fastName:name,fastCallsign:"Эфир "+name,deviceName:"Компьютер",password,confirmPassword:password})) await field(page,k).fill(v);
  await action(page,"register"); await state(page,"unlocked");
  await page.getByText("Показать код восстановления",{exact:true}).click();
  await page.getByRole("checkbox",{name:"Я сохранил копию и код отдельно"}).check();
  await action(page,"backup-done"); await page.locator('[data-identity-mode="fast"]').click();
  return {context,page};
}
async function card(page) {
  const fingerprint=await page.locator('[data-identity-value="fingerprint"]:visible').getAttribute("title");
  await open(page,"invite"); await action(page,"invite");
  const value=await page.locator('[data-identity-value="invite"]:visible').inputValue();
  await page.getByText("К контактам",{exact:true}).click();
  return {value,fingerprint};
}
async function trust(page,other) {
  await open(page,"receive"); await field(page,"card").fill(other.value); await action(page,"preview");
  await field(page,"expectedFingerprint").fill(other.fingerprint); await action(page,"trust");
}
async function reputation(page,mobile=false) {
  if(mobile) await page.getByRole("button",{name:"Ещё",exact:true}).click();
  await page.getByRole("button",{name:"Репутация",exact:true}).first().click();
}
try {
  const a=await participant(1440,"Луна"), b=await participant(390,"Север"), stranger=await participant(1440,"Чужой");
  const ac=await card(a.page), bc=await card(b.page);
  await trust(a.page,bc); await trust(b.page,ac);
  await a.page.locator(".id-contact-list button").filter({hasText:"Север"}).click();
  await a.page.locator('[data-reputation-control="person"] select').selectOption("caution");
  await a.page.waitForTimeout(500);
  await reputation(a.page);
  await a.page.evaluate(()=>{window.__reputationCopies=[];Object.defineProperty(navigator,"clipboard",{configurable:true,value:{writeText:async text=>window.__reputationCopies.push(text)}});});
  await a.page.getByRole("button",{name:"Поделиться отметкой «Север»"}).click();
  await a.page.getByText(/Получатель сможет связать отметку/).waitFor();
  assert.equal(await a.page.getByLabel("Подписанная отметка").count(),0);
  await a.page.getByRole("button",{name:"Подписать в старом формате"}).click();
  const token=await a.page.getByLabel("Подписанная отметка").inputValue();
  assert.ok(token.startsWith("alt://reputation/v1/"));
  assert.deepEqual(await a.page.evaluate(()=>window.__reputationCopies),[]);
  await a.page.getByRole("button",{name:"Копировать отметку"}).click();
  await a.page.getByText("Отметка скопирована.",{exact:true}).waitFor();
  assert.deepEqual(await a.page.evaluate(()=>window.__reputationCopies),[token]);
  await reputation(b.page,true);
  await b.page.getByLabel("Полученная отметка").fill(token);
  await b.page.getByRole("button",{name:"Проверить подпись"}).click();
  await b.page.getByText("Подпись проверена",{exact:true}).waitFor();
  assert.match(await b.page.locator(".rep-result").innerText(),/Автор · Луна/);
  assert.match(await b.page.locator(".rep-result").innerText(),/Отметка · Осторожно/);
  assert.match(await b.page.locator(".rep-result").innerText(),/Профиль автора · Быстрый/);
  await reputation(stranger.page);
  await stranger.page.getByLabel("Полученная отметка").fill(token);
  await stranger.page.getByRole("button",{name:"Проверить подпись"}).click();
  await stranger.page.getByRole("alert").filter({hasText:"не является проверенным контактом"}).waitFor();
  await b.page.getByLabel("Полученная отметка").fill(token.slice(0,-1)+(token.endsWith("A")?"B":"A"));
  await b.page.getByRole("button",{name:"Проверить подпись"}).click();
  await b.page.locator(".rep-exchange [role=alert]").waitFor();
  assert.equal(await b.page.locator(".rep-result").count(),0);
  await a.page.getByRole("button",{name:"Профиль",exact:true}).first().click();
  await a.page.locator('[data-identity-mode="anon"]').click();
  await reputation(a.page);
  assert.equal(await a.page.getByLabel("Подписанная отметка").count(),0);
  assert.equal(await a.page.getByLabel("Полученная отметка").inputValue(),"");
  await a.page.getByRole("button",{name:"Профиль",exact:true}).first().click();
  await a.page.locator('[data-identity-mode="fast"]').click();
  await reputation(a.page);
  assert.equal(await a.page.getByLabel("Подписанная отметка").count(),0);
  await a.page.getByRole("button",{name:"Поделиться отметкой «Север»"}).click();
  await a.page.getByRole("button",{name:"Подписать в старом формате"}).click();
  await a.page.getByLabel("Подписанная отметка").waitFor();
  await a.page.getByRole("button",{name:"Профиль",exact:true}).first().click();
  await action(a.page,"lock"); await state(a.page,"locked");
  await field(a.page,"password").fill(password); await action(a.page,"unlock"); await state(a.page,"unlocked");
  await reputation(a.page);
  assert.equal(await a.page.getByLabel("Подписанная отметка").count(),0);
  assert.equal(await a.page.getByLabel("Полученная отметка").inputValue(),"");
  assert.equal(await a.page.locator(".rep-result").count(),0);
  assert.equal(await a.page.locator(".rep-item").count(),1);
  for(const item of [a,b,stranger]) await item.context.close();
  console.log("Подписанная отметка, контакт, неизвестный автор, подмена и очистка после блокировки проверены.");
} finally { await browser.close(); }
