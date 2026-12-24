import assert from "node:assert/strict";
import {testPages} from "./qa-test-pages.mjs";
import {register} from "./qa-accounts.mjs";

// Изолированный реестр и транспорт. Сохранение привязки и запрос поиска выполняет почтовый сеанс.
await testPages(async ({p,btn,click,url})=>{
  await p.route("**/src/**",async route=>{
    const file=new URL(route.request().url()).pathname;
    if(!["/src/screens/ProfileMail.tsx","/src/core/mail/mailbox.ts","/src/core/mail/discovery.ts"].includes(file))return route.continue();
    const response=await route.fetch();
    const body=(await response.text()).replaceAll("workspaceRecords()","window.mailRecords")
      .replace("await loadNetwork(profile, book.network)","window.testRegistry")
      .replace("const names = networkNames(", "const names = window.testNames ?? networkNames(")
      .replace("return fileTransfer(","return window.mailTransport ?? fileTransfer(");
    return route.fulfill({response,body});
  });
  await p.goto(url+"tests/fixtures/platform-dialog.html");
  await p.evaluate(async()=>{await (await import("/src/core/identity/accountService.ts")).accountService.initialize();});
  const [id]=await register(p);
  await p.evaluate(async id=>{
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    const {createAccount,invitation,setMailName}=await import("/src/core/identity/account.ts");
    const {session}=await createAccount({name:"Океан",callsign:"Океан",fastName:"Лёд",fastCallsign:"Лёд",
      deviceName:"Тест",password:crypto.randomUUID()});
    const peer=(await setMailName(session,"anon","oceanqa")).session;
    const owner=peer.personas.anon.id;
    await a.trustContact("anon",invitation(peer,"anon"),owner);
    await a.setReputation("anon","person",id,"trusted");
    window.testRegistry={root:"0".repeat(64),period:60,records:[{name:"oceanqa",owner},{name:"northqa",owner:"a".repeat(64)}]};
    window.mailTransport={postIntroduction:async(proof,until,check)=>{
      check();window.posted=!!proof&&until>Date.now();
    }};
    window.events=[];
    window.testNames={
      async request(name,claim){
        window.events.push((claim?"claim:":"check:")+name);
        if(!claim)throw Error("Недостаточно подписей");
        const owner=a.getSnapshot().profiles.anon.id;
        window.testRegistry.records.push({name,owner});
        return owner;
      },
      async control(name,owner,code){
        if(name!=="polarqa"||owner!==a.getSnapshot().profiles.anon.id)throw Error("Неверный владелец");
        window.events.push(code?"transfer":"verify");
        return code==="ALT-R1-TEST-ONLY";
      },
    };
    await (await import("/tests/fixtures/platform-inbox.tsx")).mount(true,true);
  },id);
  const mail=p.locator(".pm-mail");
  await mail.locator(".im-notice").click();
  await p.getByText(/Совпадение имён · oldqa/).waitFor();
  await click("Вернуться в почту");
  if(!await btn("Управление ящиками").isVisible())await click("Папки");
  await click("Управление ящиками");
  const registry=p.locator("[data-network-names]");
  const name=p.getByLabel("Короткое имя почты");
  await name.fill("ab");
  assert.ok(await btn("Проверить имя",registry).isDisabled());
  await name.fill("oceanqa");
  await registry.getByText(/Такое имя уже занято/).waitFor();
  assert.ok(await btn("Зарегистрировать имя",registry).isDisabled());
  await name.fill("polarqa");
  await click("Проверить имя",registry);
  await registry.getByRole("alert").waitFor();
  await name.fill("oceanqa");
  assert.equal(await registry.getByRole("alert").count(),0,"Ошибка другого имени");
  await name.fill("polarqa");
  await click("Зарегистрировать имя",registry);
  await name.fill("otherqa");await name.fill("polarqa");
  assert.equal(await registry.locator("[data-confirm-name]").count(),0,"Старое подтверждение нельзя возвращать");
  await click("Зарегистрировать имя",registry);
  await click("Отмена",registry);
  assert.equal(await registry.locator("[data-confirm-name]").count(),0);
  await click("Зарегистрировать имя",registry);
  await click("Закрепить навсегда",registry);
  await registry.getByText("Ваше имя · polarqa@mail.alt").waitFor();
  await click("Проверить ключ устройства",registry);
  await registry.getByText(/замены ключа не было/).waitFor();
  const transfer=registry.locator("[data-mail-recovery]");
  await transfer.locator("input[type=password]").fill("ALT-R1-TEST-ONLY");
  await click("Подтвердить перенос",registry);
  assert.equal(await p.evaluate(()=>window.events.length),3);
  await transfer.getByRole("checkbox").check();
  await click("Подтвердить перенос",registry);
  await registry.getByText(/Теперь подпишите адрес/).waitFor();
  assert.equal(await transfer.locator("input[type=password]").inputValue(),"");
  await click("Вернуться в почту");
  await click("Написать");
  const address=p.getByPlaceholder("Адрес @mail.alt");
  await address.fill("unknownqa@mail.alt");
  await click("Проверить имя в реестре");
  await p.waitForFunction(()=>window.events.length===5);
  await address.fill("northqa@mail.alt");
  const find=btn("Найти получателя");
  assert.ok(await find.isDisabled());
  await p.getByLabel("Посредник",{exact:true}).selectOption({index:1});
  await find.click();
  await p.getByText(/Ожидаем ответ · northqa/).waitFor();
  assert.ok(await p.evaluate(()=>window.posted));
  await address.fill("oceanqa@mail.alt");
  await click("Закрепить ключ");
  await p.getByText(/Ключ совпадает с закреплённым/).waitFor();
  await address.fill("");await address.fill("oceanqa@mail.alt");
  assert.equal(await btn("Закрепить ключ").count(),0);
  await p.getByText(/Ключ совпадает с закреплённым/).waitFor();
  assert.deepEqual(await p.evaluate(()=>window.events),["check:polarqa","claim:polarqa","verify","transfer","check:unknownqa"]);
});
