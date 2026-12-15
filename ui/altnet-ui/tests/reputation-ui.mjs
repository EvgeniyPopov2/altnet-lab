import assert from "node:assert/strict";
import { chromium } from "playwright";
import { mkdir } from "node:fs/promises";
import path from "node:path";

const browser = await chromium.launch({executablePath:process.env.DESIGN_BROWSER || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"});
const password = "Local fixture 61 account";
const cid = "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3uyhfiikvcdp63prcxm26fwh4";
const url = process.env.ALTNET_TEST_URL || "http://127.0.0.1:5199";
const failures = [];
const screenshotDir = process.env.ALTNET_REPUTATION_SCREENSHOTS;
const theme = process.env.ALTNET_REPUTATION_THEME || "pulse";
if (screenshotDir) await mkdir(screenshotDir,{recursive:true});
const field=(p,n)=>p.locator('[data-identity-field="'+n+'"]:visible');
const action=(p,n)=>p.locator('[data-identity-action="'+n+'"]:visible').click();
const open=(p,n)=>p.locator('[data-identity-open="'+n+'"]:visible').click();
const status=(p,n)=>p.locator('[data-identity-state="'+n+'"]:visible').waitFor();

async function person(width,name) {
  const context = await browser.newContext({viewport:{width,height:width < 600 ? 844 : 970}, reducedMotion:"reduce", locale:"ru-RU"});
  await context.addInitScript(theme=>{localStorage.setItem("altnet.appearance.v1",theme);localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');},theme);
  const page = await context.newPage();
  page.setDefaultTimeout(15000);
  page.on("pageerror",error=>failures.push(error.message));
  await page.goto(url+"/admin#section/profile");
  await status(page,"absent"); await open(page,"register");
  for (const [k,v] of Object.entries({name:"Профиль "+name,callsign:"Тихий "+name,fastName:name,fastCallsign:"Эфир "+name,deviceName:"Компьютер",password,confirmPassword:password})) await field(page,k).fill(v);
  await action(page,"register"); await status(page,"unlocked");
  await page.getByText("Показать код восстановления",{exact:true}).click();
  await page.getByRole("checkbox",{name:"Я сохранил копию и код отдельно"}).check();
  await action(page,"backup-done");
  await page.locator('[data-identity-mode="fast"]').click();
  return {context,page};
}

try {
  const a=await person(1440,"Луна"), b=await person(390,"Север");
  await open(b.page,"invite"); await action(b.page,"invite");
  const card=await b.page.locator('[data-identity-value="invite"]:visible').inputValue();
  const fingerprint=await b.page.locator('[data-identity-value="fingerprint"]:visible').getAttribute("title");
  await open(a.page,"receive"); await field(a.page,"card").fill(card); await action(a.page,"preview");
  await field(a.page,"expectedFingerprint").fill(fingerprint); await action(a.page,"trust");
  await a.page.locator(".id-contact-list button").filter({hasText:"Север"}).click();
  const inline=a.page.locator('[data-reputation-control="person"] select');
  await inline.selectOption("caution");
  await a.page.waitForTimeout(700);
  await a.page.getByRole("button",{name:"Репутация",exact:true}).first().click();
  await a.page.locator(".rep-personal .rep-item").getByText("Осторожно",{exact:true}).waitFor();
  assert.equal(await a.page.locator(".rep-item").count(),1);
  await a.page.getByRole("button",{name:"Материал",exact:true}).click();
  await a.page.getByLabel("CID материала").fill(cid);
  await a.page.getByLabel("Название для себя").fill("Тестовая статья");
  await a.page.getByRole("button",{name:"Сохранить",exact:true}).click();
  await a.page.getByText("Личная отметка сохранена.").waitFor();
  assert.equal(await a.page.locator(".rep-item").count(),2);
  if (screenshotDir) {
    await a.page.waitForTimeout(1200);
    await a.page.screenshot({path:path.join(screenshotDir,theme+"-desktop.png")});
    await b.page.getByText("К контактам",{exact:true}).click();
    await b.page.getByRole("button",{name:"Ещё",exact:true}).click();
    await b.page.getByRole("button",{name:"Репутация",exact:true}).click();
    await b.page.getByRole("button",{name:"Материал",exact:true}).click();
    await b.page.getByLabel("CID материала").fill(cid);
    await b.page.getByLabel("Название для себя").fill("Тестовая статья");
    await b.page.getByRole("button",{name:"Сохранить",exact:true}).click();
    await b.page.getByText("Личная отметка сохранена.").waitFor();
    const narrow = await b.page.locator("html").evaluate(e=>({width:e.clientWidth,scroll:e.scrollWidth}));
    assert.ok(narrow.scroll <= narrow.width+1,JSON.stringify(narrow));
    await b.page.waitForTimeout(1200);
    await b.page.screenshot({path:path.join(screenshotDir,theme+"-mobile.png")});
  }
  await a.page.getByRole("button",{name:"Профиль",exact:true}).first().click();
  await a.page.locator('[data-identity-mode="anon"]').click();
  await a.page.getByRole("button",{name:"Репутация",exact:true}).first().click();
  assert.equal(await a.page.locator(".rep-item").count(),0);
  await a.page.getByRole("button",{name:"Профиль",exact:true}).first().click();
  await action(a.page,"lock"); await status(a.page,"locked");
  await field(a.page,"password").fill(password); await action(a.page,"unlock"); await status(a.page,"unlocked");
  await a.page.locator('[data-identity-mode="fast"]').click();
  await a.page.getByRole("button",{name:"Репутация",exact:true}).first().click();
  await a.page.getByText("Тестовая статья",{exact:true}).waitFor();
  assert.equal(await a.page.locator(".rep-item").count(),2);
  await a.page.getByRole("button",{name:"Удалить отметку «Тестовая статья»"}).click();
  await a.page.waitForFunction(()=>document.querySelectorAll(".rep-item").length===1);
  assert.deepEqual(failures,[]);
  console.log("Регистрация, проверенный контакт, CID, раздельные профили, блокировка, вход и удаление проверены.");
  await a.context.close(); await b.context.close();
} finally { await browser.close(); }
