import assert from "node:assert/strict";
import {chromium} from "playwright";

const browser=await chromium.launch({executablePath:process.env.DESIGN_BROWSER || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"});
const context=await browser.newContext({viewport:{width:1100,height:800},reducedMotion:"reduce"});
const page=await context.newPage();
page.setDefaultTimeout(20000);
await page.addInitScript(()=>{
  localStorage.setItem("altnet.profile.v1","fast");
  localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');
  window.altNetVoice={air:async (op)=>op==="airReputationSend"?{id:"f".repeat(64)}:null};
});
try {
  await page.goto((process.env.ALTNET_TEST_URL || "http://127.0.0.1:5189")+"/admin#section/reputation");
  await page.getByRole("button",{name:"Профиль",exact:true}).first().click();
  await page.locator('[data-identity-state="absent"]').waitFor();
  await page.locator('[data-identity-open="register"]:visible').click();
  for(const [name,value] of Object.entries({password:"fixture-password-2026",confirmPassword:"fixture-password-2026",name:"Тест",callsign:"Волна",fastName:"Автор",fastCallsign:"Маяк",deviceName:"ПК"}))
    await page.locator(`[data-identity-field="${name}"]:visible`).fill(value);
  await page.locator('[data-identity-action="register"]:visible').click();
  await page.locator('[data-identity-state="unlocked"]').waitFor();
  await page.getByText("Показать код восстановления",{exact:true}).click();
  await page.getByRole("checkbox",{name:"Я сохранил копию и код отдельно"}).check();
  await page.locator('[data-identity-action="backup-done"]:visible').click();
  await page.locator('[data-identity-mode="fast"]').click();
  const {recipient,card}=await page.evaluate(async()=>{const {createAccount,invitation}=await import("/src/core/identity/account.ts");
    const other=await createAccount({password:"fixture-password-2026",name:"Тест",callsign:"Волна",fastName:"Получатель",fastCallsign:"Маяк",deviceName:"ПК"});
    return {recipient:other.session.personas.fast.id,card:invitation(other.session,"fast")};});
  await page.locator('[data-identity-open="receive"]:visible').click();
  await page.locator('[data-identity-field="card"]:visible').fill(card);
  await page.locator('[data-identity-action="preview"]:visible').click();
  await page.locator('[data-identity-field="expectedFingerprint"]:visible').fill(recipient);
  await page.locator('[data-identity-action="trust"]:visible').click();
  await page.locator(".id-contact-list button").filter({hasText:"Получатель"}).click();
  await page.locator('[data-reputation-control="person"] select').selectOption("trusted");
  await page.getByRole("button",{name:"Репутация",exact:true}).first().click();
  await page.getByRole("button",{name:"Поделиться отметкой «Получатель»"}).click();
  await page.locator("[data-reputation-recipient]").selectOption(recipient);
  await page.locator("[data-reputation-prepare]").click();
  await page.locator("[data-reputation-send]").click();
  await page.locator("[data-reputation-queued]").waitFor();
  const target=recipient;
  await page.locator('.rep-list button[aria-label^="Удалить отметку"]').click();
  await page.locator("[data-reputation-withdrawn]").waitFor();
  await page.reload();
  await page.getByRole("button",{name:"Профиль",exact:true}).first().click();
  await page.locator('[data-identity-state="locked"]').waitFor();
  await page.locator('[data-identity-field="password"]:visible').fill("fixture-password-2026");
  await page.locator('[data-identity-action="unlock"]:visible').click();
  await page.locator('[data-identity-state="unlocked"]').waitFor();
  await page.getByRole("button",{name:"Репутация",exact:true}).first().click();
  const history=page.locator(`[data-reputation-withdrawn="${target}"]`);
  await history.getByRole("button",{name:"Отправить отзыв"}).click();
  await page.locator("[data-reputation-recipient]").selectOption(recipient);
  await page.locator("[data-reputation-withdraw]").click();
  await page.locator("[data-reputation-send]").click();
  await page.locator("[data-reputation-queued]").waitFor();
  assert.equal(await history.count(),1);
  console.log("Отзыв доступен и отправляется после закрытия и повторного входа.");
} catch(e) {console.error((await page.locator("body").innerText()).slice(0,1600));throw e;}
finally {await context.close();await browser.close();}
