import {chromium,firefox} from "playwright";
import {readFile} from "node:fs/promises";
import {join} from "node:path";
import assert from "node:assert/strict";
const base=process.env.ALTNET_TEST_URL||"http://127.0.0.1:5847";
const folder=process.env.ALTNET_SHOTS;
for(const [kind,browser] of Object.entries({chromium,firefox})){
  const client=await browser.launch();
  const p=await client.newPage({locale:"ru-RU",viewport:{width:1360,height:910},reducedMotion:"reduce"});
  const errors=[];
  p.setDefaultTimeout(7500);
  p.on("pageerror",e=>errors.push(e.message));
  const btn=name=>p.getByRole("button",{name,exact:true});
  const field=name=>p.getByLabel(name,{exact:true});
  const click=name=>btn(name).click();
  const fill=(name,v)=>field(name).fill(v);
  async function shot(part,width,height=900){
    await p.setViewportSize({width,height});
    await p.evaluate(async()=>{await document.fonts.ready;await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));});
    const area=p.locator("[data-group-chat]");
    if(folder)await p.screenshot({path:join(folder,kind+"-"+part+"-"+width+".png"),animations:"disabled"});
    const fits=await area.evaluate(el=>[el,...el.querySelectorAll(".cr-panel,.cr-log,.gc-card,.gc-edit,.gc-cover")].every(e=>
      e.scrollWidth<=e.clientWidth+1&&e.getBoundingClientRect().right<=innerWidth+1));
    if(!fits)console.error("Размеры",await area.evaluate(el=>[el,...el.querySelectorAll(".cr-panel,.cr-log,.gc-card,.gc-edit,.gc-cover")].map(e=>
      [e.className,e.scrollWidth,e.clientWidth,e.getBoundingClientRect().right])));
    assert(fits,"Ширина "+width);
  }
  async function register(p,name,callsign,recovery){
    let started=false;
    await p.route(/^https?:/,r=>{
      if(new URL(r.request().url()).origin===base)return r.continue();
      const origin=new URL(r.request().url()).origin;
      if(!started&&r.request().resourceType()==="script"&&/^http:\/\/(ff|gc)\.kis\.v2\.scr\.kaspersky-labs\.com$/.test(origin))
        console.log(kind,"При открытии тестового стенда заблокирована вставка защитного ПО",origin);
      else errors.push("Внешний запрос "+origin+" "+r.request().resourceType());
      return r.abort();
    });
    await p.addInitScript(()=>{
      localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');
      localStorage.setItem("altnet.appearance.v1","pulse");
    });
    await p.goto(base+"/admin#section/profile");
    await p.locator("[data-identity-state=absent]").waitFor({timeout:30000});
    started=true;
    return p.evaluate(async({name,callsign,recovery})=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      const account=recovery?await a.recover({...recovery,password:crypto.randomUUID(),deviceName:"Новый"}):await a.register({name,callsign,fastName:"Лес",fastCallsign:"Дуб",deviceName:"Стенд",password:crypto.randomUUID()});
      location.hash="#section/messages";
      return account;
    },{name,callsign,recovery});
  }
  try{
    const account=await register(p,"Океан","Орбита");
    await click("Создать группу");await fill("Название","Не сохранять");
    await p.locator(".gc-new").getByRole("button",{name:"Отмена"}).click();
    assert.equal(await p.locator("[data-group-row]").count(),0);
    await click("Создать группу");await fill("Название","Полярная станция");await fill("Описание","Команда клубных кинопоказов");
    await click("🎬");await click("Создать закрытую группу");
    await p.locator("[data-room-access=owner]").waitFor();
    await click("Тема");await fill("Название темы","Вечер кино");await click("Создать тему");
    await click("Основная");
    assert.equal(await btn("Основная").getAttribute("aria-pressed"),"true");
    await p.locator(".gc-tabs button").filter({hasText:"Вечер кино"}).click();
    await click("Закрепить");
    await click("Опрос");
    for(let i=2;i<8;i++)await click("Добавить вариант");
    assert.ok(await btn("Добавить вариант").isDisabled());
    await btn("Убрать строку").last().click();
    assert.ok(await btn("Добавить вариант").isEnabled());
    await click("Закрыть редактор");
    assert.equal(await p.locator("[data-group-poll]").count(),0);
    await click("Опрос");await fill("Вопрос","Когда встречаемся?");
    await fill("Вариант 1","Пятница");await fill("Вариант 2","Суббота");await click("Создать опрос");
    await p.locator(".gc-bar").last().click();await click("Проголосовать");
    await p.getByText("Проголосовали · 1",{exact:false}).waitFor();
    await click("Список задач");await fill("Название списка","Подготовка зала");await fill("Задача 1","Выбрать фильм");
    await click("Добавить задачу");await fill("Задача 2","Проверить звук");await click("Создать список");
    await click("Добавить задачу");
    await fill("Текст задачи","Отменить добавление");
    await p.locator(".gc-card form").getByRole("button",{name:"Отмена"}).click();
    assert.equal(await field("Отменить добавление").count(),0);
    await field("Выбрать фильм").click();await p.getByText("Выполнено · 1 из 2",{exact:false}).waitFor();
    await fill("Сообщение","Собираемся после восьми");await p.locator("[data-room-post-add]").click();
    await p.locator("[data-room-post]").waitFor();
    await p.locator(".gc-page").evaluate(el=>el.scrollIntoView({block:"start"}));
    await shot("board",1360);await shot("board",390);await shot("board",320);
    await click("Свернуть карточки");
    assert.equal(await p.locator(".gc-card").count(),0);
    await click("Опросы и задачи · 2");
    await p.locator("[data-group-poll]").waitFor();
    await click("Уведомления");
    const alerts=p.locator(".gc-watch form");
    const notify=name=>alerts.getByRole("button",{name,exact:true});
    const mode=field("Когда уведомлять");
    const initialMode=await mode.inputValue();
    await mode.selectOption("none");
    assert.equal(await field("Слова через запятую").count(),0);
    for(const period of [1,8,24]){
      await notify(period+" ч").click();
      await alerts.locator("small").filter({hasText:/^До /}).waitFor();
    }
    await notify("Снять").click();
    assert.equal(await alerts.locator("small").filter({hasText:/^До /}).count(),0);
    await notify("Сбросить").click();
    assert.equal(await mode.inputValue(),initialMode);
    await mode.selectOption("all");
    await mode.selectOption("mentions");
    await fill("Слова через запятую","фильм, кино");await field("Тихие часы").check();
    const times=alerts.locator('input[type="time"]');
    await times.first().fill("22:30");await times.last().fill("22:30");
    assert.ok(await notify("Сохранить уведомления").isDisabled());
    await times.last().fill("07:15");
    assert.ok(await notify("Сохранить уведомления").isEnabled());
    await alerts.getByLabel("Вечер кино",{exact:true}).check();
    await p.locator(".gc-watch").evaluate(el=>el.scrollIntoView({block:"start"}));
    await shot("alerts",390);await click("Сохранить уведомления");await p.getByText("Настройки сохранены").waitFor();
    await click("Уведомления");assert.equal(await field("Слова через запятую").inputValue(),"фильм, кино");
    assert.equal(await times.first().inputValue(),"22:30");
    assert.equal(await times.last().inputValue(),"07:15");
    assert.ok(await alerts.getByLabel("Вечер кино",{exact:true}).isChecked());
    await click("Уведомления");await click("Закрыть тему");await btn("Открыть тему").waitFor();
    assert.equal(await p.locator("[data-room-text]").count(),0);
    await click("Открыть тему");await click("Отозвать голос");await p.getByText("Проголосовали · 0",{exact:false}).waitFor();
    await click("Завершить");await p.locator("[data-group-poll]").getByText("Опрос завершён").waitFor();
    await click("Изменить задачу 2");await fill("Текст задачи","Пригласить друзей");await click("Сохранить");
    await field("Пригласить друзей").waitFor();await click("Изменить тему");await fill("Название темы","Клуб кино");await click("Сохранить тему");
    await p.locator(".gc-tabs").getByText("Клуб кино").waitFor();
    await click("Группа");await fill("Название","Клуб у моря");await click("Сохранить группу");
    await p.locator(".gc-cover h1").getByText("Клуб у моря").waitFor();
    assert(await p.evaluate(()=>!JSON.stringify(localStorage).includes("Клуб у моря")&&!JSON.stringify(localStorage).includes("фильм, кино")));
    await click("Удалить тему со всеми сообщениями и списками");await click("Отмена");
    await field("Пригласить друзей").waitFor();
    await click("Удалить тему со всеми сообщениями и списками");await click("Удалить тему со всеми сообщениями и списками?");
    await p.locator(".gc-tabs").getByText("Клуб кино").waitFor({state:"detached"});
    await click("Группа");await click("Удалить группу");await click("Отмена");
    assert.equal(await btn("Удалить группу с историей на этом устройстве").count(),0);
    await click("Удалить группу");await click("Удалить группу с историей на этом устройстве");
    await p.locator("[data-group-chat]").waitFor({state:"detached"});
    const g=await client.newPage({locale:"ru-RU",viewport:{width:390,height:840},reducedMotion:"reduce"});
    g.setDefaultTimeout(9000);
    g.on("pageerror",e=>errors.push(e.message));
    try{
      await register(g,"Маяк","Сигнал");
      const r=await client.newPage({locale:"ru-RU",viewport:{width:1360,height:910},reducedMotion:"reduce"});
      r.setDefaultTimeout(9000);
      r.on("pageerror",e=>errors.push(e.message));
      await register(r,"Долина","Луна");
      const backup=await invitation(p,g,r);
      // Чистый профиль браузера и штатное восстановление с отзывом старого устройства.
      const fresh=await client.newPage({locale:"ru-RU",viewport:{width:1360,height:910},reducedMotion:"reduce"});
      fresh.setDefaultTimeout(9000);
      fresh.on("pageerror",e=>errors.push(e.message));
      await register(fresh,"Океан","Орбита",account);
      const restore=fresh.locator(".gc-recover");
      await restore.locator("summary").click();
      await restore.locator("input[type=file]").setInputFiles({name:"test.altgroup",mimeType:"application/octet-stream",buffer:Buffer.from(backup.file)});
      const field=restore.locator("input[type=password]");
      await field.fill("ALT-G1-"+"A".repeat(43));
      await restore.getByRole("button",{name:"Открыть копию"}).click();
      await restore.locator("[role=alert]").waitFor();
      assert.equal(await fresh.locator("[data-group-row]").count(),0);
      await field.fill(backup.code);
      await restore.getByRole("button",{name:"Открыть копию"}).click();
      await fresh.locator("[data-room-access=owner]").waitFor();
      await fresh.locator(".gc-cover h1").getByText("Волна").waitFor();
      assert(await fresh.evaluate(async({code,old})=>{
        const {accountService:a}=await import("/src/core/identity/accountService.ts");
        const own=a.getSnapshot().profiles.anon;
        return own.deviceId!==old&&own.devices.some(d=>d.id===old&&d.revoked)&&!JSON.stringify(localStorage).includes(code);
      },{code:backup.code,old:backup.old}));
      assert.equal(await field.inputValue(),"");
      await fresh.close();
      console.log("Новая сессия, неверный код, восстановление из файла и отзыв старого устройства OK");
    }catch(error){
      console.error("Участник",await g.locator("[data-group-chat]").innerText({timeout:500}).catch(()=>"Группа недоступна"));
      throw error;
    }
    assert.deepEqual(errors,[]);
    console.log(kind,"группа, темы, опрос, отзыв, задачи, настройки, удаление, 3 ширины OK");
  }catch(e){
    if(folder)await p.screenshot({path:join(folder,kind+"-fail.png")}).catch(()=>{});
    console.log(kind,errors,await p.locator("[data-group-chat]").innerText({timeout:500}).catch(()=>"Группа не открыта"));
    throw e;
  }finally{await client.close();}
}

// Между изолированными профилями переносится только штатный зашифрованный
// конверт. Проверка реальных сетевых маршрутов выполняется в verify-groups.py.
async function trust(host,guest){
  for(const [from,to] of [[host,guest],[guest,host]]){
    const card=await from.evaluate(async()=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      return {id:a.getSnapshot().profiles.anon.id,token:await a.exportCard("anon")};
    });
    await to.evaluate(async({id,token})=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      await a.trustContact("anon",token,id);
    },card);
  }
}

async function invitation(host,guest,reader){
  await trust(host,guest);
  const button=(page,name)=>page.getByRole("button",{name,exact:true});
  async function relay(from,to,quit=false){
    await from.evaluate(async()=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      const mailbox=a.mailbox;
      a.mailbox=async action=>{
        if(action.op!=="queue")return mailbox.call(a,action);
        const own=a.getSnapshot().profiles.anon;
        window.groupTestEnvelope={id:own.id,device:own.deviceId,token:action.packet};
        a.mailbox=mailbox;
        return "unchanged";
      };
    });
    if(quit==="claim")await button(from,"Запросить вход").click();
    else if(quit==="council")await from.locator("[data-gc-dispatch]").click();
    else if(quit)await button(from,"Подтвердить выход").click();
    else await from.locator("[data-room-send]").click();
    await from.waitForFunction(()=>!!window.groupTestEnvelope);
    const envelope=await from.evaluate(()=>{
      const e=window.groupTestEnvelope;
      delete window.groupTestEnvelope;
      return e;
    });
    assert.ok(envelope.token.startsWith("alt://community/v1/")&&!envelope.token.includes("Приватная запись"));
    await to.evaluate(async delivery=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      for(let i=0;i<2;i++)await a.rooms("anon",a.getSnapshot().profiles.anon.id,{op:"incoming",...delivery});
    },envelope);
  }
  await button(host,"Создать группу").click();
  await host.getByLabel("Название",{exact:true}).fill("Подготовка");
  await button(host,"Создать закрытую группу").click();
  await host.locator("[data-room-role]").selectOption("writer");
  await host.locator("[data-room-grant]").click();
  await host.locator("[data-room-prepare]").click();
  await host.locator(".cm-actions").filter({has:host.locator("[data-room-send]")}).getByRole("button",{name:"Отмена"}).click();
  assert.equal(await host.locator("[data-room-send]").count(),0);
  await host.locator("[data-room-prepare]").click();
  await relay(host,guest);
  const menu=guest.locator(".altnet-mobile-list-button");
  if(await menu.isVisible()&&await menu.getAttribute("aria-expanded")==="false")await menu.click();
  await guest.locator("[data-group-row]").click();
  assert.equal(await guest.locator("[data-room-access]").count(),0);
  await button(guest,"Принять приглашение").click();
  await guest.locator("[data-room-access=writer]").waitFor();
  await guest.locator("[data-room-connect]").click();
  await relay(guest,host);
  await button(guest,"Опрос").waitFor();
  assert.equal(await button(guest,"Тема").count(),0);
  await host.locator("[data-room-text]").fill("Приватная запись");
  await host.locator("[data-room-post-add]").click();
  await host.locator("[data-room-post]").waitFor();
  await host.locator("[data-room-prepare]").click();
  await relay(host,guest);
  const toast=guest.locator(".gc-notice");
  await toast.waitFor();
  assert.ok((await toast.innerText()).includes("Новое в групповом чате"));
  assert.ok(!(await toast.innerText()).includes("Приватная запись"));
  assert.equal(await guest.locator("[data-room-post]").count(),1);
  await button(guest,"Скрыть уведомление").click();
  await toast.waitFor({state:"detached"});
  await button(guest,"Опрос").click();
  for(const [label,value] of [["Вопрос","Время?"],["Вариант 1","Утро"],["Вариант 2","Вечер"]])
    await guest.getByLabel(label,{exact:true}).fill(value);
  await button(guest,"Создать опрос").click();
  await guest.getByText("Ожидают подтверждения · 1").waitFor();
  await guest.locator(".gc-cover").getByRole("button",{name:"Выйти",exact:true}).click();
  await button(guest,"Отмена").click();
  await guest.getByText("Ожидают подтверждения · 1").waitFor();
  await guest.locator(".gc-cover").getByRole("button",{name:"Выйти",exact:true}).click();
  await relay(guest,host,true);
  await guest.locator("[data-group-row]").waitFor({state:"detached"});
  await host.locator("[data-room-granted=removed]").waitFor();
  console.log("Приглашение, права, дубли, скрытый текст, очередь и выход OK");
  await host.setViewportSize({width:1360,height:910});
  await button(host,"Создать группу").click();
  await host.getByLabel("Название",{exact:true}).fill("Волна");
  await button(host,"Создать закрытую группу").click();
  await host.locator("[data-room-role]").selectOption("writer");
  await host.locator("summary").filter({hasText:"Персональная ссылка"}).click();
  await button(host,"Создать ссылку").click();
  const issued=host.getByLabel("Ссылка группы",{exact:true});
  const oldLink=await issued.inputValue();
  await host.evaluate(()=>Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{window.qaGroup=text;}}}));
  await button(host,"Копировать ссылку").click();
  assert.ok(await host.evaluate(link=>window.qaGroup===link,oldLink));
  await button(host,"Скрыть").click();
  await issued.waitFor({state:"detached"});
  const active=host.locator("summary").filter({hasText:"Действующие ссылки"});
  await active.click();
  await button(host,"Отозвать ссылку").click();
  await button(host,"Отозвать ссылку").waitFor({state:"detached"});
  await active.click();
  await button(host,"Создать ссылку").click();
  const link=await issued.inputValue();
  assert.notEqual(link,oldLink);
  assert.ok(link.startsWith("alt://group/v1/")&&!link.includes("Волна"));
  if(await menu.isVisible()&&await menu.getAttribute("aria-expanded")==="false")await menu.click();
  await button(guest,"Войти по ссылке").click();
  await guest.getByLabel("Вставьте ссылку").fill(link);
  await button(guest,"Проверить ссылку").click();
  await guest.locator(".gc-join").getByText("Волна",{exact:true}).waitFor();
  await guest.getByText(/Вход после одобрения/).waitFor();
  await relay(guest,host,"claim");
  await host.locator("[data-gc-applications] summary").filter({hasText:"· 1"}).click();
  assert.equal(await host.locator("[data-room-granted=writer]").count(),0);
  await host.locator("summary").filter({hasText:"Антиспам"}).click();
  await host.locator(".gc-modes button").filter({hasText:"Строгий"}).click();
  await host.locator(".gc-modes button[aria-pressed=true]").filter({hasText:"Строгий"}).waitFor();
  for(const width of [1360,320]){
    await host.setViewportSize({width,height:850});
    await host.locator("[data-gc-applications]").evaluate(e=>e.scrollIntoView({block:"start"}));
    const visible=host.locator(".gc-admin").first();
    assert(await visible.evaluate(e=>[e,...e.querySelectorAll(".gc-case,.gc-modes,details[open]")].every(x=>
      x.getBoundingClientRect().right<=innerWidth+1&&x.scrollWidth<=x.clientWidth+1)));
    if(folder)await host.screenshot({path:join(folder,host.context().browser().browserType().name()+"-requests-"+width+".png"),animations:"disabled"});
  }
  await button(host,"Одобрить").click();
  await host.setViewportSize({width:1360,height:910});
  await host.locator("summary").filter({hasText:"Антиспам"}).click();
  await host.locator("[data-gc-applications] summary").click();
  await host.locator("[data-room-granted=writer]").waitFor();
  await host.locator("summary").filter({hasText:"Временно ограничить"}).click();
  await button(host,"Ограничить запись").click();
  await button(host,"Снять ограничение").waitFor();
  await host.locator("summary").filter({hasText:"Права ролей"}).click();
  const mayPoll=host.getByLabel("Создавать опросы");
  await mayPoll.uncheck();
  await button(host,"По умолчанию").click();
  assert.ok(await mayPoll.isChecked());
  await mayPoll.uncheck();await button(host,"Сохранить права").click();
  await host.locator(".gc-history").getByText(/Изменены права роли/).waitFor({state:"attached"});
  await host.locator("summary").filter({hasText:"Журнал модерации"}).click();
  assert.equal(await host.locator(".gc-history").getByText(/Заявка одобрена/).count(),1);
  await host.locator(".gc-admin").first().evaluate(e=>e.scrollIntoView({block:"start"}));
  if(folder)await host.screenshot({path:join(folder,host.context().browser().browserType().name()+"-management.png"),animations:"disabled"});
  await host.setViewportSize({width:320,height:820});
  await host.locator(".gc-admin").first().evaluate(e=>e.scrollIntoView({block:"start"}));
  const admin=host.locator(".gc-admin").first();
  if(folder)await host.screenshot({path:join(folder,host.context().browser().browserType().name()+"-management-320.png"),animations:"disabled"});
  assert(await admin.evaluate(e=>[e,...e.querySelectorAll("details[open],.gc-edit,.gc-history,.gc-row")].every(x=>
    x.getBoundingClientRect().right<=innerWidth+1&&x.scrollWidth<=x.clientWidth+1)));
  await host.locator("[data-room-prepare]").click();
  await relay(host,guest);
  await guest.locator("[data-group-row]").filter({hasText:"Волна"}).click();
  await button(guest,"Принять приглашение").click();
  await guest.getByText(/Только чтение до/).waitFor();
  assert.equal(await guest.locator("[data-room-text]").count(),0);
  await button(host,"Снять ограничение").click();
  await button(host,"Снять ограничение").waitFor({state:"detached"});
  await host.locator("[data-room-prepare]").click();
  await relay(host,guest);
  await guest.locator("[data-room-connect]").click();
  await relay(guest,host);
  await guest.locator("[data-room-text]").waitFor();
  assert.equal(await button(guest,"Опрос").count(),0);
  await button(guest,"Список задач").waitFor();
  console.log("Одноразовая ссылка, срок, журнал, снятие ограничения и настройка роли OK");
  // Третий профиль получает только каналы читателя, сообщает о публикации
  // и видит собственную квитанцию после решения владельца.
  async function deliverPending(page){
    const packet=await page.evaluate(async()=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      const own=a.getSnapshot().profiles.anon;
      const {state}=await a.rooms("anon",own.id);
      const letter=state.inbox.find(x=>x.packet.group?.name==="Волна");
      const {prepared}=await a.rooms("anon",own.id,{op:"prepare",tag:letter.packet.tag,peer:{id:letter.id,device:letter.device},connect:true});
      const mailbox=a.mailbox;
      let envelope;
      a.mailbox=async action=>{
        if(action.op!=="queue")return mailbox.call(a,action);
        envelope={id:own.id,device:own.deviceId,token:action.packet};
        return "unchanged";
      };
      try{await prepared.send();return envelope;}finally{a.mailbox=mailbox;}
    });
    await host.evaluate(async delivery=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      await a.rooms("anon",a.getSnapshot().profiles.anon.id,{op:"incoming",...delivery});
    },packet);
  }
  await guest.locator("[data-room-text]").fill("Проверка жалобы");
  await guest.locator("[data-room-post-add]").click();
  await guest.locator("[data-room-waiting]").waitFor();
  await deliverPending(guest);
  await host.locator("[data-room-post]").filter({hasText:"Проверка жалобы"}).waitFor();
  await trust(host,reader);
  await host.locator("[data-room-peer]").selectOption({index:1});
  await host.locator("[data-room-role]").selectOption("reader");
  await host.locator("[data-room-grant]").click();
  await host.locator("[data-room-prepare]").click();
  await relay(host,reader);
  await reader.locator("[data-group-row]").filter({hasText:"Волна"}).click();
  await button(reader,"Принять приглашение").click();
  await reader.locator("[data-room-connect]").click();
  await relay(reader,host);
  await reader.locator("summary").filter({hasText:"Пожаловаться"}).click();
  assert.equal(await reader.locator("[data-room-text]").count(),0);
  await reader.getByLabel("Причина жалобы").selectOption("fraud");
  await button(reader,"Отправить жалобу").click();
  await reader.getByText("Действие в очереди",{exact:true}).waitFor();
  await deliverPending(reader);
  await host.locator("[data-gc-reports] summary").filter({hasText:"· 1"}).click();
  await host.locator("[data-gc-reports]").getByText("Мошенничество").waitFor();
  await host.locator("[data-gc-reports]").evaluate(e=>e.scrollIntoView({block:"start"}));
  if(folder)await host.screenshot({path:join(folder,host.context().browser().browserType().name()+"-reports-320.png"),animations:"disabled"});
  await button(host,"Удалить сообщение").click();
  await host.locator("[data-gc-reports] summary").filter({hasText:"· 0"}).waitFor();
  assert.equal(await host.locator("[data-room-post]").count(),0);
  await host.locator("[data-room-prepare]").click();
  await relay(host,reader);
  await reader.locator("summary").filter({hasText:"Мои жалобы"}).click();
  await reader.getByText(/Сообщение удалено/).waitFor();
  assert.equal(await reader.locator("[data-room-post]").count(),0);
  await host.locator("[data-room-peer]").selectOption({index:0});
  await host.locator("[data-room-role]").selectOption("moderator");
  await host.locator("[data-room-grant]").click();
  await host.locator("summary").filter({hasText:"Полномочия администратора"}).click();
  await host.getByLabel("Рассматривать заявки").check();
  await host.getByLabel("Разбирать жалобы").check();
  await button(host,"Сохранить полномочия").click();
  await host.locator("[data-gc-admins] summary").filter({hasText:"· 1"}).click();
  await host.locator("[data-room-prepare]").click();
  await relay(host,guest);
  await button(guest,"Принять приглашение").click();
  await guest.locator("[data-room-connect]").click();
  await relay(guest,host);
  await guest.locator(".gc-desk [data-gc-applications]").waitFor();
  await guest.locator(".gc-desk [data-gc-reports]").waitFor();
  assert.equal(await guest.locator("[data-gc-admins]").count(),0);
  assert.equal(await guest.locator("[data-room-grant]").count(),0);
  await button(host,"Отозвать полномочия").click();
  await host.locator("[data-gc-admins] summary").filter({hasText:"· 0"}).waitFor();
  await host.locator("[data-room-prepare]").click();
  await relay(host,guest);
  await guest.locator(".gc-desk").waitFor({state:"detached"});
  await guest.locator("[data-room-access=moderator]").waitFor();
  assert(!await reader.evaluate(()=>JSON.stringify(localStorage).includes("Проверка жалобы")));
  console.log("Три профиля, жалоба читателя, решение, квитанция и отзыв полномочий OK");
  const shift=host.locator("[data-gc-succession]");
  await shift.locator("summary").click();
  await button(host,"Создать защищённую копию").click();
  await shift.locator("input[readonly]").waitFor();
  assert(await shift.locator("input[readonly]").evaluate(e=>e.value.startsWith("ALT-G1-")&&!JSON.stringify(localStorage).includes(e.value)));
  async function checkDownload(label,file){
    const waiting=host.waitForEvent("download");
    await button(host,label).click();
    const result=await waiting;
    assert.equal(result.suggestedFilename(),file+".altgroup");
    const content=await readFile(await result.path(),"utf8");
    assert.ok(content.length>120&&!content.includes("Волна")&&!content.includes("ALT-G1-"));
    await result.delete();
  }
  await checkDownload("Сохранить копию","AltNet-reserve");
  await button(host,"Скрыть код").click();
  await shift.locator("select").selectOption({index:1});
  await shift.locator(".gc-modes button").filter({hasText:"Навсегда"}).click();
  await button(host,"Передать навсегда").click();
  await shift.locator("[data-gc-confirm]").waitFor();
  await shift.locator(".gc-modes button").filter({hasText:"На время"}).click();
  assert.equal(await shift.locator("[data-gc-confirm]").count(),0);
  await button(host,"Передать на время").click();
  await button(shift,"Отмена").click();
  assert.equal(await shift.locator("[data-gc-confirm]").count(),0);
  await button(host,"Передать на время").click();
  await shift.evaluate(e=>e.scrollIntoView({block:"start"}));
  assert(await shift.evaluate(e=>[e,...e.querySelectorAll(".gc-edit,.gc-row,.gc-case")].every(x=>x.scrollWidth<=x.clientWidth+1&&x.getBoundingClientRect().right<=innerWidth+1)));
  if(folder)await host.screenshot({path:join(folder,host.context().browser().browserType().name()+"-handoff-320.png"),animations:"disabled"});
  await shift.locator("[data-gc-confirm]").click();
  await checkDownload("Скачать защищённый файл","AltNet-transfer");
  await host.locator("[data-gc-package]").click();
  await relay(host,guest);
  await guest.locator("[data-gc-take]:enabled").click();
  await guest.locator("[data-room-access=owner]").waitFor();
  assert.equal(await host.locator("[data-room-access=owner]").count(),0);
  await guest.setViewportSize({width:1360,height:920});
  await guest.locator("[data-gc-succession] summary").click();
  await button(guest,"Вернуть владельцу").click();
  if(folder)await guest.screenshot({path:join(folder,host.context().browser().browserType().name()+"-return-1360.png"),animations:"disabled"});
  await guest.locator("[data-gc-confirm]").click();
  await guest.locator("[data-gc-package]").click();
  await relay(guest,host);
  await host.locator("[data-gc-take]:enabled").click();
  await host.locator("[data-room-access=owner]").waitFor();
  assert.equal(await guest.locator("[data-room-access=owner]").count(),0);
  console.log("Защищённая копия, временная передача и возврат управления OK");
      const backup=await host.evaluate(async()=>{
        const {accountService:a}=await import("/src/core/identity/accountService.ts");
        const own=a.getSnapshot().profiles.anon;
        const {state}=await a.rooms("anon",own.id);
        const tag=state.hosted.find(h=>h.group?.name==="Волна").tag;
        const {file,code}=await a.rooms("anon",own.id,{op:"saveGroup",tag});
        return {file,code,old:own.deviceId};
      });

  await trust(guest,reader);
  await host.locator("[data-room-peer]").selectOption({index:1});
  await host.locator("[data-room-role]").selectOption("moderator");
  await host.locator("[data-room-grant]").click();
  const council=host.locator("[data-gc-council]");
  await council.locator("summary").click();
  const picks=council.locator("button.gc-voter");
  await picks.filter({hasText:"Сигнал"}).click();await picks.filter({hasText:"Луна"}).click();
  await button(host,"Создать совет").click();
  await button(council,"Отмена").click();
  assert.equal(await button(council,"Подтвердить").count(),0);
  await button(host,"Создать совет").click();
  await council.getByRole("button",{name:"Подтвердить",exact:true}).click();
  await council.getByText("Два голоса из 2",{exact:true}).waitFor();
  await host.locator("summary").filter({hasText:"Антиспам ·"}).evaluate(el=>el.parentElement.open=true);
  await host.locator(".gc-modes button[aria-pressed=false]").filter({hasText:"публикаций"}).click();
  await council.locator(".gc-proposal").waitFor();
  const apply=button(host,"Применить решение");
  const motion=await council.locator(".gc-proposal strong").innerText();
  await council.locator(".gc-voter button").first().click();
  await relay(host,guest,"council");
  await guest.locator("[data-group-row]").filter({hasText:"Волна"}).click();
  await Promise.race([button(guest,"Принять приглашение").waitFor(),button(guest,"Против").waitFor()]);
  if(await button(guest,"Принять приглашение").isVisible())await button(guest,"Принять приглашение").click();
  await button(guest,"Против").click();await relay(guest,host,"council");
  await council.locator(".gc-voter").filter({hasText:"Против"}).waitFor();
  assert.ok(await apply.isDisabled());
  await button(host,"Снять с голосования").click();
  await council.locator(".gc-proposal").waitFor({state:"detached"});
  await host.locator(".gc-modes button[aria-pressed=false]").filter({hasText:"публикаций"}).click();
  assert.equal(await council.locator(".gc-proposal strong").innerText(),motion);
  assert.equal(await council.locator(".gc-voter").filter({hasText:"Против"}).count(),0);
  assert(await apply.isDisabled());
  const kind=host.context().browser().browserType().name();
  for(const [i,page] of [guest,reader].entries()){
    await council.locator(".gc-voter button").nth(i).click();
    await relay(host,page,"council");
    if(!i)await page.locator("[data-group-row]").filter({hasText:"Волна"}).click();
    const accept=button(page,"Принять приглашение");
    await Promise.race([accept.waitFor(),page.locator("[data-gc-council] .gc-proposal").waitFor()]);
    if(await accept.isVisible())await accept.click();
    const panel=page.locator("[data-gc-council]");
    await panel.locator(".gc-proposal").waitFor();
    await panel.evaluate(e=>e.scrollIntoView({block:"start"}));
    if(folder&&i===0)await page.screenshot({path:join(folder,kind+"-council-1360.png"),animations:"disabled"});
    await button(page,"За").click();await relay(page,host,"council");
    await council.locator("summary span").filter({hasText:(i+1)+" из 2"}).waitFor();
    if(!i)assert(await apply.isDisabled());
  }
  await council.evaluate(e=>e.scrollIntoView({block:"start"}));
  assert(await council.evaluate(e=>[e,...e.querySelectorAll(".gc-voter,.gc-edit")].every(x=>x.scrollWidth<=x.clientWidth+1&&x.getBoundingClientRect().right<=innerWidth+1)));
  if(folder)await host.screenshot({path:join(folder,kind+"-council-320.png"),animations:"disabled"});
  await apply.click();await council.locator(".gc-proposal").waitFor({state:"detached"});
  await council.getByText(/Решение принято/).waitFor({state:"attached"});
  console.log("Одобрение двух администраторов через интерфейс OK");
  await council.evaluate(e=>{e.open=true;});
  const archive=council.locator("[data-gc-reserve]");
  await button(host,"Включить резерв").click();
  await archive.getByRole("button",{name:"Подтвердить",exact:true}).click();
  await archive.getByText(/Подтверждено 0 из 2/).waitFor();
  await host.evaluate(async()=>{
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    const own=a.getSnapshot().profiles.anon;
    const {state}=await a.rooms("anon",own.id);
    const tag=state.hosted.find(h=>h.group?.name==="Волна").tag;
    for(let i=1;i<=73;i++){
      await a.rooms("anon",own.id,{op:"edit",tag,edit:{op:"post",channel:1,text:"Запись архива № "+i}});
    }
  });
  await archive.getByText(/Сообщений · 73/).waitFor({timeout:18000});
  await archive.evaluate(e=>e.scrollIntoView({block:"center"}));
  assert(await archive.evaluate(e=>e.scrollWidth<=e.clientWidth+1&&e.getBoundingClientRect().right<=innerWidth+1));
  if(folder)await host.screenshot({path:join(folder,kind+"-reserve-320.png"),animations:"disabled"});
  const hashes=[];
  for(const [i,page] of [guest,reader].entries()){
    await council.locator(".gc-voter button").nth(i).click();
    await relay(host,page,"council");
    const panel=page.locator("[data-gc-council]");
    await panel.evaluate(e=>{e.open=true;});
    await panel.getByText("Копия проверена").waitFor();
    const [download]=await Promise.all([page.waitForEvent("download"),button(page,"Сохранить зашифрованную копию").click()]);
    try{
      const data=await (await import("node:fs/promises")).readFile(await download.path(),"utf8");
      const prefix="ALT-GROUP-HISTORY1.";
      assert(data.startsWith(prefix)&&!data.includes("Запись архива")&&!data.includes("unlock"));
      const hash=(await import("node:crypto")).createHash("sha256").update(data.slice(prefix.length)).digest("hex");
      assert.equal(download.suggestedFilename(),"AltNet-history-"+hash.slice(0,12)+".altgroup");
      hashes.push(hash);
    }finally{await download.delete();}
    if(folder&&!i){
      await panel.evaluate(e=>e.scrollIntoView({block:"center"}));
      await page.screenshot({path:join(folder,kind+"-reserve-1360.png"),animations:"disabled"});
    }
  }
  assert.equal(hashes[0],hashes[1]);
  console.log("Зашифрованные файлы двух администраторов совпали с подписанным отпечатком OK");
  // Меняем часы двух одноразовых страниц. Проверяем восстановление через
  // те же кнопки и зашифрованные конверты после истечения допуска.
  const after=Date.now()+49*3600000;
  for(const page of [guest,reader]){
    await page.clock.setFixedTime(new Date(after));
    await page.evaluate(()=>document.dispatchEvent(new Event("visibilitychange")));
  }
  await reader.setViewportSize({width:390,height:900});
  const witness=reader.locator("[data-gc-council]");
  await button(reader,"Поддержать преемника").click();
  await witness.getByRole("button",{name:"Подтвердить",exact:true}).click();
  await witness.locator("[data-gc-dispatch]").waitFor();
  await witness.evaluate(e=>e.scrollIntoView({block:"start"}));
  if(folder)await reader.screenshot({path:join(folder,kind+"-council-390.png"),animations:"disabled"});
  await relay(reader,guest,"council");
  await button(guest,"Восстановить управление").click();
  await guest.locator("[data-gc-council]").getByRole("button",{name:"Подтвердить",exact:true}).click();
  await guest.locator("[data-room-access=owner]").waitFor();
  assert.equal(await guest.locator(".gc-members button").count(),1);
  const history=await guest.evaluate(async()=>{
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    const {state}=await a.rooms("anon",a.getSnapshot().profiles.anon.id);
    return state.hosted.find(h=>h.group?.name==="Волна").posts.map(p=>p.text);
  });
  assert.deepEqual(history,Array.from({length:73},(_,n)=>"Запись архива № "+(n+1)));
  console.log("Автоматическое обновление и восстановление всех 73 сообщений OK");
  console.log("Преемник и второй администратор восстановили управление, роль участника сохранена без приглашения OK");
  return backup;
}
