import {chromium,firefox} from "playwright";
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
  async function register(p,name,callsign){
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
    await p.evaluate(async({name,callsign})=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      await a.register({name,callsign,fastName:"Лес",fastCallsign:"Дуб",deviceName:"Стенд",password:crypto.randomUUID()});
      location.hash="#section/messages";
    },{name,callsign});
  }
  try{
    await register(p,"Океан","Орбита");
    await click("Создать группу");await fill("Название","Полярная станция");await fill("Описание","Команда клубных кинопоказов");
    await click("🎬");await click("Создать закрытую группу");
    await p.locator("[data-room-access=owner]").waitFor();
    await click("Тема");await fill("Название темы","Вечер кино");await click("Создать тему");
    await click("Закрепить");
    await click("Опрос");await fill("Вопрос","Когда встречаемся?");
    await fill("Вариант 1","Пятница");await fill("Вариант 2","Суббота");await click("Создать опрос");
    await p.locator(".gc-bar").last().click();await click("Проголосовать");
    await p.getByText("Проголосовали · 1",{exact:false}).waitFor();
    await click("Список задач");await fill("Название списка","Подготовка зала");await fill("Задача 1","Выбрать фильм");
    await click("Добавить задачу");await fill("Задача 2","Проверить звук");await click("Создать список");
    await field("Выбрать фильм").click();await p.getByText("Выполнено · 1 из 2",{exact:false}).waitFor();
    await fill("Сообщение","Собираемся после восьми");await p.locator("[data-room-post-add]").click();
    await p.locator("[data-room-post]").waitFor();
    await p.locator(".gc-page").evaluate(el=>el.scrollIntoView({block:"start"}));
    await shot("board",1360);await shot("board",390);await shot("board",320);
    await click("Свернуть карточки");
    assert.equal(await p.locator(".gc-card").count(),0);
    await click("Опросы и задачи · 2");
    await p.locator("[data-group-poll]").waitFor();
    await click("Уведомления");await field("Когда уведомлять").selectOption("mentions");
    await fill("Слова через запятую","фильм, кино");await field("Тихие часы").click();
    await p.locator(".gc-watch").evaluate(el=>el.scrollIntoView({block:"start"}));
    await shot("alerts",390);await click("Сохранить уведомления");await p.getByText("Настройки сохранены").waitFor();
    await click("Уведомления");assert.equal(await field("Слова через запятую").inputValue(),"фильм, кино");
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
    await click("Удалить тему со всеми сообщениями и списками");await click("Удалить тему со всеми сообщениями и списками?");
    await p.locator(".gc-tabs").getByText("Клуб кино").waitFor({state:"detached"});
    await click("Группа");await click("Удалить группу");await click("Удалить группу с историей на этом устройстве");
    await p.locator("[data-group-chat]").waitFor({state:"detached"});
    const g=await client.newPage({locale:"ru-RU",viewport:{width:390,height:840},reducedMotion:"reduce"});
    g.setDefaultTimeout(9000);
    g.on("pageerror",e=>errors.push(e.message));
    try{
      await register(g,"Маяк","Сигнал");
      await invitation(p,g);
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
async function invitation(host,guest){
  const button=(page,name)=>page.getByRole("button",{name,exact:true});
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
  await button(guest,"Опрос").click();
  for(const [label,value] of [["Вопрос","Время?"],["Вариант 1","Утро"],["Вариант 2","Вечер"]])
    await guest.getByLabel(label,{exact:true}).fill(value);
  await button(guest,"Создать опрос").click();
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
  const link=await host.getByLabel("Ссылка группы",{exact:true}).inputValue();
  assert.ok(link.startsWith("alt://group/v1/")&&!link.includes("Волна"));
  if(await menu.isVisible()&&await menu.getAttribute("aria-expanded")==="false")await menu.click();
  await button(guest,"Войти по ссылке").click();
  await guest.getByLabel("Вставьте ссылку").fill(link);
  await button(guest,"Проверить ссылку").click();
  await guest.locator(".gc-join").getByText("Волна",{exact:true}).waitFor();
  await relay(guest,host,"claim");
  await host.locator("[data-room-granted=writer]").waitFor();
  await host.locator("summary").filter({hasText:"Временно ограничить"}).click();
  await button(host,"Ограничить запись").click();
  await button(host,"Снять ограничение").waitFor();
  await host.locator("summary").filter({hasText:"Права ролей"}).click();
  await host.getByLabel("Создавать опросы").uncheck();await button(host,"Сохранить права").click();
  await host.locator(".gc-history").getByText(/Изменены права роли/).waitFor({state:"attached"});
  await host.locator("summary").filter({hasText:"Журнал модерации"}).click();
  assert.equal(await host.locator(".gc-history").getByText(/Ссылка использована/).count(),1);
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
}
