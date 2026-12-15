import assert from "node:assert/strict";
import { chromium } from "playwright";
import { build } from "esbuild";

const built=await build({entryPoints:["src/core/sites/ipfsSitePackage.ts"],bundle:true,platform:"node",format:"esm",write:false});
const packer=await import("data:text/javascript;base64,"+Buffer.from(built.outputFiles[0].contents).toString("base64"));
const site=await packer.createSitePackage("Материал для проверки",[{path:"index.html",title:"Главная",html:"<!doctype html><p>Проверенный материал</p>"}]);
const browser=await chromium.launch({executablePath:process.env.DESIGN_BROWSER || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"});
const password="Local fixture 61 account", url=process.env.ALTNET_TEST_URL || "http://127.0.0.1:5199";
const field=(p,n)=>p.locator('[data-identity-field="'+n+'"]:visible');
try {
  for (const width of [1440,390]) {
    const ctx=await browser.newContext({viewport:{width,height:width<600?844:970},reducedMotion:"reduce"});
    const p=await ctx.newPage(); p.setDefaultTimeout(15000);
    await p.goto(url+"/admin#section/profile");
    await p.locator('[data-identity-state="absent"]').waitFor();
    await p.locator('[data-identity-open="register"]:visible').click();
    for (const [k,v] of Object.entries({name:"Луна",callsign:"Луна",fastName:"Маяк",fastCallsign:"Маяк",deviceName:"Компьютер",password,confirmPassword:password})) await field(p,k).fill(v);
    await p.locator('[data-identity-action="register"]:visible').click();
    await p.locator('[data-identity-state="unlocked"]').waitFor();
    await p.getByText("Показать код восстановления",{exact:true}).click();
    await p.getByRole("checkbox",{name:"Я сохранил копию и код отдельно"}).check();
    await p.locator('[data-identity-action="backup-done"]:visible').click();
    if(width<600) await p.getByRole("button",{name:"Ещё",exact:true}).click();
    await p.getByRole("button",{name:"Браузер .alt",exact:true}).first().click();
    await p.getByText("Открыть IPFS-пакет CAR с устройства",{exact:true}).click();
    await p.getByLabel("CID сайта для импорта").fill("bafyreigtyjaoj5k2suhsp5ntybwqu6m7ljsn2dawfsvnctymnj4p3muv3i");
    await p.getByLabel("Файл CAR").setInputFiles({name:"site.car",mimeType:"application/vnd.ipld.car",buffer:Buffer.from(site.car)});
    await p.getByRole("button",{name:"Проверить и открыть"}).click();
    await p.getByRole("alert").filter({hasText:"не совпадает"}).waitFor();
    assert.equal(await p.locator('[data-reputation-control="content"]').count(),0);
    await p.getByLabel("CID сайта для импорта").fill(site.root);
    await p.getByRole("button",{name:"Проверить и открыть"}).click();
    await p.frameLocator('iframe[title="Материал для проверки"]').getByText("Проверенный материал").waitFor();
    const address=p.getByRole("textbox",{name:"Адрес сайта"});
    await address.fill("ipfs://"+site.root); await address.press("Enter");
    await p.frameLocator('iframe[title="Главная"]').getByText("Проверенный материал").waitFor();
    await p.locator('[data-reputation-control="content"]').waitFor();
    const select=p.locator('[data-reputation-control="content"] select');
    await select.selectOption("caution");
    await p.waitForFunction(()=>document.querySelector('[data-reputation-control="content"] select')?.value==="caution");
    await address.fill("ipfs://bafyreigtyjaoj5k2suhsp5ntybwqu6m7ljsn2dawfsvnctymnj4p3muv3i"); await address.press("Enter");
    await p.getByText("Локальная копия IPFS не найдена").waitFor();
    assert.equal(await p.locator('[data-reputation-control="content"]').count(),0);
    await address.fill("ipfs://"+site.root); await address.press("Enter");
    await p.waitForFunction(()=>document.querySelector('[data-reputation-control="content"] select')?.value==="caution");
    const size=await p.locator("html").evaluate(e=>({width:e.clientWidth,scroll:e.scrollWidth}));
    assert.ok(size.scroll<=size.width+1,JSON.stringify(size));
    await ctx.close();
  }
  console.log("Проверенный CAR и отметка по CID, отклонённый CID, десктоп и телефон проверены.");
} finally { await browser.close(); }
