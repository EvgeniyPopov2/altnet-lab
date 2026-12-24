import {chromium} from "playwright";
import {register} from "./qa-accounts.mjs";
import {strict as assert} from "node:assert";
import {parseArgs} from "node:util";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
const browser=await chromium.launch();
try{
  for(const width of [1440,390,320,768]){
    const page=await browser.newPage({viewport:{width,height:820},hasTouch:width<700,locale:"ru-RU"});
    page.setDefaultTimeout(7500);
    const errors=[];
    page.on("pageerror",e=>errors.push(e.message));
    const on=async i=>page.evaluate(index=>window.switchQA(index),i);
    await page.goto(url+"tests/fixtures/platform-dialog.html");
    await page.evaluate(async()=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      await a.initialize();
    });
    await register(page,["Маяк","Кедр"]);
    await page.evaluate(async()=>{window.switchQA=(await import("/tests/fixtures/platform-dialog.tsx")).mount();});
    await on(0);
    const input=page.locator("[data-dm-text]"),send=page.locator("[data-dm-send]");
    const rows=page.locator(".dm-flow article"),first=rows.first();
    const actions=async()=>first.getByRole("button",{name:"Действия с сообщением"}).click();
    const choose=async name=>{await actions();await first.getByRole("button",{name,exact:true}).click();};
    await input.fill("   ");assert(await send.isDisabled());
    await input.fill("Сообщение без сети :)");await input.press("Enter");
    await first.getByText("Сообщение без сети 🙂").waitFor();
    await first.getByText("В очереди").waitFor();
    await choose("Изменить");assert.equal(await input.inputValue(),"Сообщение без сети 🙂");
    await input.fill("Не отправлять");
    await page.locator(".dm-reply button").click();
    assert.equal(await input.inputValue(),"");
    await first.getByText("Сообщение без сети 🙂").waitFor();
    await choose("Изменить");
    await input.fill("Исправление");await send.click();await first.getByText("Исправление").waitFor();
    await choose("Ответить");await input.fill("Ответ");await send.click();
    await rows.nth(1).locator("blockquote").filter({hasText:"Исправление"}).waitFor();
    await choose("👍");await first.locator("footer").filter({hasText:"👍"}).waitFor();
    await choose("Закрепить");
    const pin=page.getByTitle("Закреплённые");await pin.filter({hasText:"1"}).waitFor();
    await pin.click();assert.equal(await rows.count(),1);await pin.click();
    await choose("Открепить");await pin.filter({hasText:"0"}).waitFor();
    const find=page.getByLabel("Найти в переписке");await find.fill("иСпРаВ");
    assert.equal(await rows.count(),1);await find.fill("Неттакогосообщения");
    await page.getByText("Нет совпадений").waitFor();await find.clear();
    await page.getByTitle("Стикеры",{exact:true}).click();
    await page.locator(".dm-stickers button").first().click();
    await rows.locator(".dm-art").first().waitFor();
    await page.getByTitle("Эмодзи",{exact:true}).click();
    await page.getByLabel("Поиск эмодзи").fill("ракета");
    await page.locator(".emoji-grid button").first().click();
    assert((await input.inputValue()).length>0);
    await send.click();await rows.nth(3).waitFor();
    await page.getByTitle("Настройки диалога").click();
    const prefs=page.locator(".dm-settings");
    await prefs.getByPlaceholder("Например, семья").fill("Поход");await prefs.getByPlaceholder("Например, семья").press("Enter");
    for(const c of await prefs.getByRole("checkbox").all()){
      const initial=await c.isChecked();
      await c.setChecked(!initial);await c.setChecked(initial);
    }
    await page.getByTitle("Настройки диалога").click();
    await actions();
    const forward=page.getByLabel("Переслать проверенному контакту");
    await forward.selectOption({index:1});
    await page.getByText("Переслано в очередь").waitFor();
    await on(1);await page.getByText("Переслано",{exact:true}).waitFor();assert.equal(await rows.count(),1);
    await on(0);await rows.nth(3).waitFor();assert.equal(await rows.count(),4);
    await page.getByTitle("Настройки диалога").click();
    assert.equal(await prefs.getByPlaceholder("Например, семья").inputValue(),"Поход");
    assert.deepEqual(errors,[]);
    await page.close();
    console.log("Пройдены очередь, правка, ответ, реакция, закрепление, поиск, стикеры, эмодзи, настройки и пересылка",width);
  }
}finally{await browser.close();}
