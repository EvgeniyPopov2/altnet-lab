import {strict as assert} from "node:assert";
import {chromium} from "playwright";
import {parseArgs} from "node:util";
import {community,register} from "./qa-accounts.mjs";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
const browser=await chromium.launch();
try{
  for(const width of [390,1440,320,768]){
    const p=await browser.newPage({viewport:{width,height:width===320?568:880},locale:"ru-RU"});
    p.setDefaultTimeout(7500);
    const errors=[];
    p.on("pageerror",e=>errors.push(e.message));
    await p.addInitScript(()=>localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]'));
    await p.goto(url+"admin#section/profile");
    await p.locator("[data-identity-state=absent]").waitFor();
    await register(p);
    const {room}=await community(p);
    const field=room.locator("[data-room-text]"),add=room.locator("[data-room-post-add]");
    const entries=room.locator("[data-room-post]");
    await field.fill("   ");assert(await add.isDisabled());
    await field.fill("Общий канал");await add.click();await entries.filter({hasText:"Общий канал"}).waitFor();
    await room.locator("[data-room-create]").click();
    await room.locator("[data-room-name]").fill("Совет");
    await room.locator("[data-room-min]").selectOption("moderator");
    await room.locator("[data-room-create-add]").click();
    const council=room.locator("[data-room-channel]",{hasText:"Совет"});
    await council.waitFor();
    assert.equal(await entries.count(),0);
    await field.fill("Внутреннее обсуждение");await add.click();
    await entries.filter({hasText:"Внутреннее обсуждение"}).waitFor();
    await field.fill("Неотправленная запись");
    await room.locator('[data-room-channel="1"]').click();
    await entries.filter({hasText:"Общий канал"}).waitFor();
    assert.equal(await field.inputValue(),"");
    assert.equal(await entries.filter({hasText:"Внутреннее обсуждение"}).count(),0);
    await field.fill("Только для общего канала");
    await council.click();await entries.filter({hasText:"Внутреннее обсуждение"}).waitFor();
    assert.equal(await field.inputValue(),"Неотправленная запись","Черновик закрытого канала");
    await room.locator('[data-room-channel="1"]').click();
    assert.equal(await field.inputValue(),"Только для общего канала");
    // Удерживаем ответ после записи и набираем новый текст, в том числе такой же.
    for(const next of ["Следующая запись","Повтор"]){
      await field.fill("Повтор");
      await p.evaluate(async()=>{
        const {accountService:a}=await import("/src/core/identity/accountService.ts");
        const original=a.rooms;
        a.rooms=async function(...args){
          if(args[2]?.op!=="edit"||args[2]?.edit?.op!=="post")return original.apply(this,args);
          a.rooms=original;
          const saved=await original.apply(this,args);
          await new Promise(resolve=>{window.qaContinue=resolve;});
          return saved;
        };
      });
      await add.click();
      await p.waitForFunction(()=>!!window.qaContinue);
      await field.fill("новый");await field.fill(next);
      await p.evaluate(()=>{window.qaContinue();delete window.qaContinue;});
      await room.locator("[data-room-post-add]:enabled").waitFor();
      assert.equal(await field.inputValue(),next,"Подтверждение затёрло следующий черновик");
    }
    await council.click();
    assert.equal(await field.inputValue(),"Неотправленная запись");
    await room.locator("summary").filter({hasText:"Переименовать канал"}).click();
    const rename=room.getByLabel("Новое название канала",{exact:true});
    await rename.fill("Закрытая встреча");
    await rename.locator("..").getByRole("button",{name:"Сохранить"}).click();
    await room.locator("[data-room-channel]",{hasText:"Закрытая встреча"}).waitFor();
    assert.equal(await field.inputValue(),"Неотправленная запись");
    await entries.filter({hasText:"Внутреннее обсуждение"}).getByRole("button",{name:"Удалить",exact:true}).click();
    await room.getByRole("button",{name:"Удалить пустой канал"}).click();
    await room.locator("[data-room-channel]",{hasText:"Закрытая встреча"}).waitFor({state:"detached"});
    assert.equal(await field.inputValue(),"Повтор");
    assert.equal(await entries.filter({hasText:"Повтор"}).count(),2);
    assert(await room.evaluate(e=>e.scrollWidth<=e.clientWidth+1),"Channel overflow "+width);
    await p.evaluate(()=>{location.hash="#section/security";});
    await p.locator("[data-security-lock]").click();
    await p.locator("[data-security-lock]").waitFor({state:"detached"});
    await p.evaluate(()=>{location.hash="#section/servers";});
    await p.getByRole("heading",{name:"Мои серверы"}).waitFor();
    assert.equal(await p.getByText("Внутреннее обсуждение").count(),0);
    assert.deepEqual(errors,[]);
    await p.close();console.log(width,"каналы, черновик, ограничение и блокировка");
  }
}finally{await browser.close();}
