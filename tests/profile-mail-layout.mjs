// Изолированный UI. Реальные экран, архив, планировщик и настройки. Заглушки только на границе служб.
import {createRequire} from "node:module";
import {resolve,join} from "node:path";
import {readFileSync,readdirSync} from "node:fs";
import assert from "node:assert/strict";
const root=resolve("ui/altnet-ui");
const require=createRequire(join(root,"package.json"));
const {chromium,firefox}=require("playwright");
const {build}=require("esbuild");
const out=resolve(process.argv[2]);
const assets=join(out,process.argv[3]??"dist-final","assets");
const css=readFileSync(join(assets,readdirSync(assets).find(n=>/^index-.*\.css$/.test(n))),"utf8");
const fixture=String.raw`
import {createRoot} from "react-dom/client";
import ProfileMail from "./src/screens/ProfileMail";
import {digest,fingerprint,keypair} from "./src/core/identity/accountCrypto";
const id="a".repeat(64),device="b".repeat(64),issuer="c".repeat(64);
const me={id,primary:true,mailName:"mayak",callsign:"Маяк",deviceId:"d".repeat(64),devices:[{id:"d".repeat(64),label:"Тест",key:""}],contacts:[{id:issuer,mailName:"evgeniy",callsign:"Север",devices:[{id:device,label:"Ноутбук"}]}]};
const root=createRoot(document.querySelector("#root"));
const rows=["Карта экспедиции","Маршрут вдоль берега","Встреча в Эфире","Точки на карте"].map((subject,i)=>({
 id:String(i+1).repeat(64),subject,issuer,device,text:["Сверим маршрут в субботу?\nВ 10 у маяка.\n<img src=x>","До маяка можно дойти пешком.","Будем на связи в четверг.","Отправлю координаты вечером."][i],
 sent:false,read:i>1,star:i===1,expires:Date.now()+7*86400000-i*6800000,files:i?[]:[{kind:"pdf",size:246800}]}));
window.lab={me,device,issuer,rows,outbox:[],profiles:{},draw:p=>root.render(<ProfileMail key={p} profile={p} me={me}/>)};
window.lab.addWitnesses=async()=>{
 for(const [i,callsign] of ["Юг","Запад","Восток","Центр"].entries()){
  const {x:key}=await keypair();
  me.contacts.push({id:String(i+1).repeat(64),callsign,devices:[{id:await fingerprint(key),key,label:"Ноутбук"}]});
 }
};
window.lab.draw("anon");
window.lab.enableRotation=async()=>{
 const keys=(await Promise.all(Array.from({length:8},async()=>(await keypair()).x))).sort();
 const period=86400;
 const code=await digest(JSON.stringify(["altnet-global-names-v3",period,keys]));
 window.lab.registry={root:code,keys,period};
 window.lab.profiles={};
 root.render(<ProfileMail key="rotation" profile="anon" me={me}/>);
};
`;
import {rawFixture} from "./raw-fixture.mjs";
const js=await build({stdin:{contents:fixture,loader:"tsx",resolveDir:root},platform:"browser",bundle:true,jsx:"automatic",
 write:false,define:{"process.env.NODE_ENV":'"production"'},loader:{".css":"empty"},
 plugins:[rawFixture,{name:"fixture",setup(b){
 b.onResolve({filter:/(identity\/fileTransfer|\/accountService|nativeWorkspaceRecords)$/},args=>({path:args.path,namespace:"test"}));
 b.onLoad({filter:/.*/,namespace:"test"},args=>({contents:args.path.endsWith("fileTransfer")?`
 export const helperDevices=()=>[{id:window.lab.issuer,device:window.lab.device,label:"Север · Ноутбук"}];
 export function fileTransfer(){
 const l=window.lab;
 return {list:async k=>k==="outbox"?l.outbox:k==="inbox"?l.rows:[],readLetter:async()=>({file:new File(["test"],"demo.pdf")}),
 postIntroduction:async(_,__,verify)=>{verify();l.asks=(l.asks??0)+1;},proofs:async()=>1,sendLetter:async(subject,text,files,via)=>{
 const id="e".repeat(64);l.outbox.push({id,expires:Date.now()+7*86400000,helpers:["one"]});return {id,letter:{subject,text,via,files:[]}};}};
 }`:
 args.path.endsWith("accountService")?`
 export const accountService={
 signMailIntroduction:async()=>"test",
 getSnapshot:()=>({profiles:{anon:window.lab.me},
   reputation:{anon:window.lab.me.contacts.map(p=>({id:p.id,kind:"person",mark:"trusted"}))}}),
 mailOwners:(p,owner,device,name)=>p==="anon"&&name==="evgeniy"?[{id:window.lab.issuer,name:"Север"}]:[],
 mailArchive:async(p,owner,device,signal)=>{
 const lab=window.lab;
 return {data:lab.profiles[p]??JSON.stringify({owner,device,v:1,deleted:{},rows:p==="anon"?lab.rows:[]}),
 check:()=>signal.throwIfAborted(),save:async s=>{lab.profiles[p]=s}}}};`:
 'export const workspaceRecords=()=>({linuxSites:true,globalNames:!!window.lab.registry,batch:async()=>[window.lab.registry]});'}));
 }}]});
for(const engine of [chromium,firefox]){
 const browser=await engine.launch({headless:true});
 try{
 for(const [width,height,theme] of [[360,760,"pulse"],[760,850,"folio"],[1280,790,"pulse"]]){
  const page=await browser.newPage({viewport:{width,height}});
  const errors=[];
  page.on("pageerror",err=>{errors.push(err.message);console.error(err.message);});
  page.setDefaultTimeout(7500);
  await page.route("**/*",route=>route.request().url()==="https://mail.test/"?
   route.fulfill({contentType:"text/html",body:'<!doctype html><html data-appearance="'+theme+'"><body class="altnet-client-layout" data-appearance="'+theme+'"><div id="root" style="height:100vh;width:100vw;padding:12px"></div></body></html>'}):route.abort());
  await page.goto("https://mail.test/");
  await page.addStyleTag({content:css});
  await page.addScriptTag({content:js.outputFiles[0].text});
  const shot=async label=>{
   await page.evaluate(async()=>{await Promise.all(document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).map(a=>a.finished.catch(()=>{})));});
   if(label==="compose")assert.ok(await page.locator("form").evaluate(f=>f.clientWidth>Math.min(700,window.innerWidth*.7)));
   if(label==="themes")assert.equal(await page.locator(".im-prefs nav button").first().evaluate(b=>getComputedStyle(b).color),"rgb(241, 255, 248)");
   const dims=await page.locator(".pm-mail").evaluate(el=>[el,...el.querySelectorAll("header,article,aside,.im-prefs,.im-scroll,nav,form")].filter(x=>x.clientWidth).map(x=>[x.tagName,x.scrollWidth-x.clientWidth]));
   if(engine===chromium)await page.screenshot({path:join(out,label+"-"+width+".png")});
   assert.ok(dims.every(([,n])=>n<3),JSON.stringify({width,label,dims}));
  };
  const button=name=>page.getByRole("button",{name,exact:true});
  const text=s=>page.getByText(s,{exact:true}).first();
  const settingsTab=name=>width<=600?page.getByLabel("Раздел настроек").selectOption({label:name}):button(name).click();
  const folder=async key=>{
   if(width<800)await button("Папки").click();
   await page.locator("[data-folder="+key+"]").click();
  };
  await text("Карта экспедиции").waitFor();
  await shot("list");
  assert.ok((await button("Копировать адрес").getAttribute("title")).endsWith("@mail.alt"));
  await page.locator(".pm-item").first().click();
  await button("Ответить").waitFor();
  assert.equal(await page.locator(".pm-mail img").count(),0);
  await page.getByText(/Проверить 1/).click();
  await page.getByRole("link",{name:/Сохранить/}).waitFor();
  await shot("read");
  await button("Ответить").click();
  await page.getByLabel("Текст письма").fill("Договорились, встречаемся в 10.");
  await button("Сохранить").click();
  await text("Черновик зашифрован и сохранён.").waitFor();
  await shot("compose");
  await button("Отправить").click();
  await button("Отменить отправку").click();
  assert.equal(await page.evaluate(()=>window.lab.outbox.length),0);
  await button("Закрыть письмо").click();
  await button("Настройки почты").click();
  await page.getByLabel("Время на отмену отправки").selectOption("0");
  await shot("settings");
  await settingsTab("Ящики");
  await page.getByLabel("Короткое имя почты").fill("еvgeniy");
  assert.ok(await button("Подписать адрес").isDisabled());
  await page.getByLabel("Короткое имя почты").fill("evgeniy");
  assert.ok(await button("Подписать адрес").isDisabled());
  assert.ok(await page.getByText(/Такое имя уже занято/).isVisible());
  const relay=page.locator(".im-routing input");
  assert.equal(await relay.count(),2);
  for(const opt of await relay.all()){
    assert.equal(await opt.isChecked(),false);
    await opt.check();assert.equal(await opt.isChecked(),true);await opt.uncheck();
  }
  await page.getByLabel("Лимит пересылки, МиБ").selectOption("64");
  await page.locator(".im-routing").evaluate(e=>e.scrollIntoView({block:"center"}));
  await shot("delivery");
  await page.getByLabel("Короткое имя почты").fill("mayak");
  for(const name of ["Принимать запросы по моему короткому адресу","Помогать доверенным контактам находить друг друга","Разрешить цепочки для выбранных действий"]){
   const opt=page.getByLabel(name);
   assert.ok(!await opt.isChecked());
   await opt.check();
  }
  await shot("alias");
  await button("Настроить реестр").click();
  assert.ok(await button("Получить код группы").isDisabled());
  await page.locator("[data-name-registry]").evaluate(e=>e.scrollIntoView({block:"center"}));
  await shot("registry");
  await button("Свернуть").click();
  await page.getByLabel("Имя ящика").fill("studio");
  await button("Добавить ящик").click();
  await settingsTab("Ярлыки");
  await page.getByLabel("Новый ярлык").fill("Планы");
  await button("Создать ярлык").click();
  await settingsTab("Фильтры и блокировка");
  await page.getByLabel("Тема или текст содержит").fill("маяк");
  await button("Добавить фильтр").click();
  await settingsTab("Шаблоны");
  await button("Создать шаблон").click();
  await page.getByLabel("Название",{exact:true}).fill("Подтверждение");
  await page.getByLabel("Содержимое").fill("Принято.");
  await settingsTab("Подписи");
  await button("Создать подпись").click();
  await page.getByLabel("Название",{exact:true}).fill("Личная");
  await page.getByLabel("Содержимое").fill("С уважением, Маяк");
  await page.getByLabel("Новые письма").selectOption({label:"Личная"});
  await settingsTab("Автоответчик");
  await page.getByLabel("Отвечать во время отсутствия").check();
  await page.getByLabel("Текст ответа").fill("Буду через час");
  await settingsTab("Оформление");
  await button("Хвойный лес").click();
  await shot("themes");
  await button("Сохранить").click();
  await text("Настройки сохранены.").waitFor();
  await folder("drafts");
  await page.locator(".pm-item").click();
  await button("Отправить").click();
  await button("Проверить хранение").click();
  await page.getByText(/Хранение подтверждено/).waitFor();
  await button("К списку").click();
  await folder("inbox");
  await page.getByLabel("Выбрать Карта экспедиции").check();
  await page.getByLabel("Назначить ярлык").selectOption({label:"Планы"});
  await page.locator(".im-tag").first().waitFor();
  await page.locator(".pm-item").first().click();
  await button("В корзину").click();
  await folder("trash");
  await page.locator(".pm-item").click();
  await button("Восстановить").click();
  await folder("inbox");
  await button("Написать").click();
  const to=page.getByLabel("Кому",{exact:true});
  const body=page.getByLabel("Текст письма");
  assert.ok((await body.inputValue()).includes("С уважением, Маяк"));
  await page.getByLabel("Шаблон",{exact:true}).selectOption({label:"Подтверждение"});
  assert.ok((await body.inputValue()).includes("Принято."));
  await page.getByRole("combobox",{name:/От кого/}).selectOption("studio");
  await to.fill("unknown@mail.alt");
  assert.ok(await button("Найти получателя").isDisabled());
  const how=page.getByLabel("Как искать");
  assert.equal(await how.inputValue(),"1");
  await how.selectOption("3");
  await page.getByLabel("Посредник").selectOption({index:1});
  await shot("chain");
  await button("Найти получателя").click();
  await page.getByText(/Ожидаем ответ/).waitFor();
  assert.equal(await page.evaluate(()=>window.lab.asks),1);
  assert.equal(await page.evaluate(()=>JSON.parse(window.lab.profiles.anon).searches[0].question.chain.limit),3);
  assert.ok(await page.evaluate(()=>JSON.parse(window.lab.profiles.anon).settings.chainSearch));
  assert.equal(await page.evaluate(()=>JSON.parse(window.lab.profiles.anon).settings.mailQuota),64);
  assert.ok(await button("Отправить").isDisabled());
  const identity=page.locator(".im-claim details");
  await identity.locator("summary").click();
  assert.equal(await identity.locator("code").innerText(),"a".repeat(64));
  await shot("discovery");
  await button("Закрыть запрос").click();
  await button("Найти получателя").waitFor();
  await to.fill("team+Evgeniy@mail.alt");
  await page.getByLabel("Тема",{exact:true}).fill("Запланированное");
  assert.ok(await button("Отправить").isDisabled());
  await shot("pin");
  await button("Закрепить ключ").click();
  await page.getByText(/Ключ совпадает/).waitFor();
  assert.ok(await button("Отправить").isEnabled());
  await button("Запланировать отправку").click();
  await button("Запланировать").click();
  await button("Вернуть в черновики").click();
  await text("Запланированное").click();
  assert.equal(await to.inputValue(),"team+evgeniy@mail.alt");
  await to.fill("test@example.org");
  await page.getByText(/Обычная почта не подключена/).waitFor();
  assert.ok(await button("Отправить").isDisabled());
  await page.evaluate(()=>window.lab.draw("fast"));
  await page.getByText(/Yggdrasil/).waitFor();
  assert.equal(await page.locator("[data-external-mail]").count(),0);
  assert.equal(await page.locator(".pm-item").count(),0);
  await page.evaluate(()=>{
   const l=window.lab,book=JSON.parse(l.profiles.anon);
   const peer={id:"f".repeat(64),device:"e".repeat(64)};
   book.searches.push({state:"incoming",question:{via:{id:l.issuer,device:l.device},requester:peer,
     profile:"anon",name:"mayak",nonce:"test",until:Date.now()+3600000},peer,display:"Ирина",proof:"invalid"});
   l.profiles.anon=JSON.stringify(book);
   l.draw("anon");
  });
  await page.getByText(/Поиск адресов · требуют внимания/).click();
  await page.getByText(/Вас ищут/).waitFor();
  assert.ok(await button("Подтвердить и ответить").isDisabled());
  await shot("incoming");
  await page.getByLabel("Отпечаток от собеседника").fill("f".repeat(64));
  await button("Подтвердить и ответить").click();
  await page.locator(".im-claim [role=alert]").waitFor();
  await button("Отклонить").click();
  await text("Нет активных запросов").waitFor();
  await button("Вернуться в почту").click();
  await text("Карта экспедиции").waitFor();
  assert.equal(await page.locator(".pm-mail").getAttribute("data-theme"),"forest");
  await page.getByLabel("Поиск в папке").fill("has:file");
  assert.equal(await page.locator(".pm-item").count(),1);
  await page.getByLabel("Поиск в папке").fill("is:unread subject:Маршрут");
  await text("Маршрут вдоль берега").waitFor();
  assert.ok(await page.evaluate(()=>JSON.parse(window.lab.profiles.anon).settings.vacation.enabled));
  assert.equal(await page.evaluate(()=>window.lab.outbox.length),1);
  await page.evaluate(()=>window.lab.addWitnesses());
  await button("Настройки почты").click();
  await settingsTab("Ящики");
  await button("Настроить реестр").click();
  const reg=page.locator("[data-name-registry]");
  for(const name of ["Юг","Запад","Восток","Центр"])await reg.getByRole("checkbox",{name:new RegExp("^"+name)}).check();
  await button("Получить код группы").click();
  await reg.getByText("Я сверил код группы").waitFor();
  const domain=await reg.locator("code").innerText();
  assert.match(domain,/^[a-f0-9]{64}$/);
  assert.ok(await button("Подключить реестр").isDisabled());
  await reg.getByLabel("Я сверил код группы").check();
  await button("Подключить реестр").click();
  await reg.getByText(/Нужно 3 из 4/).waitFor();
  await reg.locator("summary").click();
  await reg.evaluate(e=>e.scrollIntoView({block:"center"}));
  await shot("registry-ready");
  await page.getByLabel("Короткое имя почты").fill("newname");
  assert.ok(await button("Подписать адрес").isDisabled());
  page.once("dialog",d=>d.accept());
  await button("Зарегистрировать имя").click();
  await reg.getByText(/Согласий — 0 из 3/).waitFor();
  await page.waitForFunction(()=>window.lab.asks===5);
  const registry=await page.evaluate(()=>JSON.parse(window.lab.profiles.anon).registry);
  assert.equal(registry.domain,domain);
  assert.equal(registry.task.name,"newname");
  assert.equal(registry.members.length,4);
  assert.equal(registry.votes.length,0);
  await button("Отмена").click();
  assert.ok((await button("Копировать адрес").getAttribute("title")).includes("a".repeat(64)));
  await button("Написать").click();
  await to.fill("evgeniy@mail.alt");
  assert.ok(await button("Проверить имя в реестре").isVisible());
  assert.ok(await button("Отправить").isDisabled());
  await page.evaluate(()=>window.lab.enableRotation());
  await text("Карта экспедиции").waitFor();
  await button("Настройки почты").click();
  await settingsTab("Ящики");
  await page.locator("[data-auto-admission]").waitFor({state:"attached"});
  assert.equal(await page.locator("[data-name-registry]").count(),0);
  assert.equal(await page.locator("[data-network-names] details code").count(),1);
  await page.getByLabel("Короткое имя почты").fill("astra");
  assert.ok(await button("Подписать адрес").isDisabled());
  await button("Зарегистрировать имя").click();
  const confirm=page.locator("[data-confirm-name]");
  await confirm.evaluate(el=>el.scrollIntoView({block:"center"}));
  assert.equal(await confirm.locator("bdi").innerText(),"astra@mail.alt");
  await shot("rotation");
  await confirm.getByRole("button",{name:"Отмена"}).click();
  assert.equal(await confirm.count(),0);
  assert.ok(await button("Подписать адрес").isDisabled());
  assert.deepEqual(errors,[]);
  console.log(engine.name(),width,"OK");
  await page.close();
 }
 }finally{await browser.close();}
}
