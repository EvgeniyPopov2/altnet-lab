import assert from "node:assert/strict";
import path from "node:path";
import { mkdir } from "node:fs/promises";
import { parseArgs } from "node:util";
import { chromium, firefox } from "playwright";
const {values} = parseArgs({options:{url:{type:"string",default:"http://127.0.0.1:5174"},engine:{type:"string",default:"chromium"},screenshots:{type:"string"}}});
const browser = await {chromium,firefox}[values.engine].launch(values.engine==="chromium" && process.env.DESIGN_BROWSER ? {executablePath:process.env.DESIGN_BROWSER} : {});
if(values.screenshots) await mkdir(values.screenshots,{recursive:true});
const profileUrl = new URL("/admin#section/profile",values.url).href;
const field=(p,n)=>p.locator('[data-identity-field="'+n+'"]:visible');
const material=(p,n)=>p.locator('[data-identity-value="'+n+'"]:visible');
const action=(p,n)=>p.locator('[data-identity-action="'+n+'"]:visible').click();
const open=(p,n)=>p.locator('[data-identity-open="'+n+'"]:visible').click();
const textButton=(p,n)=>p.getByRole("button",{name:n,exact:true});
const status=(p,s)=>p.locator('[data-identity-state="'+s+'"]').waitFor();
const profile=(p,mode)=>p.locator('[data-identity-mode="'+mode+'"]').click();
const password="Local fixture 61 account";
const failures=[];
const legacy = {
  "altnet.browser.bookmarks.v1.fast": JSON.stringify([{url:"alt://site/atlas",title:"Сохранённый атлас",createdAt:1}]),
  "altnet.dm.older-space.journal.v1": JSON.stringify({version:1,dmId:"older-space",entries:[{id:"fixture:1",createdAt:1,author:"me",text:"Сохранённая переписка"}]}),
};
async function participant(width,theme) {
  const ctx=await browser.newContext({viewport:{width,height:width<600?844:970},reducedMotion:"reduce",locale:"ru-RU"});
  await ctx.addInitScript(theme=>{
    localStorage.setItem("altnet.appearance.v1",theme);
    localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');
  },theme);
  const page=await ctx.newPage(); page.setDefaultTimeout(12000); page.setDefaultNavigationTimeout(40000);
  page.on("pageerror",e=>failures.push(e.message));
  await page.goto(profileUrl,{waitUntil:"domcontentloaded"}); await status(page,"absent");
  await page.evaluate(items=>{for(const [key,value] of Object.entries(items))localStorage.setItem(key,value);},legacy);
  return page;
}
async function fill(page,values) {for(const [name,value] of Object.entries(values)) await field(page,name).fill(value);}
async function register(page,name) {
  await open(page,"register");
  await fill(page,{name:"Странник "+name,callsign:"след-"+name,fastName:name,fastCallsign:"эфир-"+name,
    deviceName:"Основное "+name,password,confirmPassword:password});
  await action(page,"register"); await status(page,"unlocked");
  const backup=await material(page,"backup").inputValue();
  await page.getByText("Показать код восстановления",{exact:true}).click();
  const code=await material(page,"recoveryCode").inputValue();
  await page.getByRole("checkbox",{name:"Я сохранил копию и код отдельно"}).check();
  await action(page,"backup-done");
  return {backup,code};
}
async function fingerprint(p) {return await material(p,"fingerprint").getAttribute("title");}
async function invite(p,images) {
  await open(p,"invite"); await action(p,"invite"); const link=await material(p,"invite").inputValue();
  assert.match(link,/^alt:\/\/contact\/v1\//);
  if(images) {
    await p.getByText("Показать QR-код",{exact:true}).click();
    let previous="";
    for(let index=1;index<=192;index++) {
      const frame=p.getByRole("img",{name:"QR приглашения, часть "+index,exact:true});
      await frame.waitFor();
      await p.waitForFunction(([n,old])=>{const img=document.querySelector('img[alt="QR приглашения, часть '+n+'"]');return img?.complete && img.naturalWidth>0 && img.src!==old;},[index,previous]);
      previous=await frame.getAttribute("src");
      images.push({name:"part-"+index+".png",mimeType:"image/png",buffer:await frame.screenshot()});
      const next=textButton(p,"Далее"); if(!await next.count() || await next.isDisabled()) break; await next.click();
    }
  }
  await textButton(p,"К контактам").click(); return link;
}
async function capture(page,width) {
  if(!values.screenshots)return;
  const workspace=page.locator(".id-workspace");
  await page.evaluate(()=>document.fonts.ready);
  await workspace.evaluate(el=>{
    for(let box=el;box;box=box.parentElement) {
      if(box.scrollHeight>box.clientHeight && ["auto","scroll"].includes(getComputedStyle(box).overflowY)) box.scrollTop=0;
    }
    window.scrollTo({top:0,behavior:"instant"});
  });
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  assert.ok(await workspace.locator("[data-identity-mode=anon]").evaluate(el=>{
    const {left,top,width,height}=el.getBoundingClientRect();
    return [top+1,top+height-1].every(y=>el.contains(document.elementFromPoint(left+width/2,y)));
  }),"Верх или низ переключателя профиля перекрыт");
  assert.ok(await workspace.locator(".id-contact-list button").count()>0,"На снимке нужен проверенный контакт");
  assert.ok(await workspace.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  await page.screenshot({path:path.join(values.screenshots,"identity-"+width+".png"),animations:"disabled"});
}
try {
  const a=await participant(1440,"folio"), b=await participant(390,"pulse");
  const original=await register(a,"Маяк"); await register(b,"Север");
  const anonId = await fingerprint(a); await profile(a,"fast"); await profile(b,"fast");
  const aId=await fingerprint(a), bId=await fingerprint(b); assert.notEqual(aId,anonId); assert.notEqual(aId,bId);
  const aCard=await invite(a), frames=[];
  const card=await invite(b,frames);
  await open(a,"receive");
  await a.getByText("Прочитать QR из изображения",{exact:true}).click();
  await a.locator('.id-qr input[type="file"][multiple]').setInputFiles(frames);
  await a.getByText("QR-код прочитан.",{exact:true}).waitFor();
  assert.equal(await field(a,"card").inputValue(),card);
  await action(a,"preview");
  await field(a,"expectedFingerprint").fill("f".repeat(64)); await action(a,"trust");
  await a.locator(".id-preview [role=alert]").waitFor();
  await field(a,"expectedFingerprint").fill(bId); await action(a,"trust");
  const contact=a.locator(".id-contact-list button").filter({hasText:"Север"}); await contact.waitFor();
  await contact.click(); await a.getByRole("region",{name:"Карточка контакта Север"}).waitFor();
  await textButton(a,"К контактам").click();
  await profile(a,"anon"); assert.equal(await contact.count(),0);
  await profile(a,"fast"); await contact.waitFor();
  await textButton(a,"Изменить карточку").click(); await field(a,"name").fill("Станция Маяк"); await action(a,"rename");
  await a.getByRole("heading",{name:"Станция Маяк"}).waitFor();
  await b.evaluate(()=>{location.hash="#section/browser";});
  const address=b.getByRole("textbox",{name:"Адрес сайта"}); await address.fill(aCard); await address.press("Enter");
  await b.locator(".id-preview").getByRole("heading",{name:"Маяк"}).waitFor();
  assert.equal(await b.locator(".id-contact-list button").count(),0);
  assert.ok(!b.url().includes("alt://contact/"));
  await textButton(b,"К контактам").click();
  await b.evaluate(uri=>window.dispatchEvent(new CustomEvent("altnet:contact-invite",{detail:{uri}})),aCard);
  await b.locator(".id-preview").getByRole("heading",{name:"Маяк"}).waitFor();
  await field(b,"expectedFingerprint").fill(aId); await action(b,"trust");
  await b.locator(".id-contact-list button").filter({hasText:"Маяк"}).waitFor();
  const updated=await invite(a);
  await open(b,"receive"); await field(b,"card").fill(updated); await action(b,"preview");
  await field(b,"expectedFingerprint").fill(aId); await action(b,"trust");
  await b.locator(".id-contact-list button").filter({hasText:"Станция Маяк"}).waitFor();
  await profile(b,"anon"); await profile(b,"fast");
  await capture(a,1440); await capture(b,390);
  await textButton(a,"Сообщения").click();
  await a.locator(".altnet-sidebar").getByRole("button",{name:/Север/}).click();
  await a.getByRole("region",{name:"Карточка контакта Север"}).waitFor();
  await a.reload({waitUntil:"domcontentloaded"}); await status(a,"locked");
  await field(a,"password").fill(password); await action(a,"unlock"); await status(a,"unlocked");
  await action(a,"lock"); await status(a,"locked");
  await field(a,"password").fill("incorrect fixture"); await action(a,"unlock"); await a.locator(".id-workspace [role=alert]").waitFor();
  await field(a,"password").fill(password); await action(a,"unlock"); await status(a,"unlocked"); await contact.waitFor();
  await a.reload({waitUntil:"domcontentloaded"}); await status(a,"locked");
  await field(a,"password").fill(password); await action(a,"unlock"); await status(a,"unlocked");
  assert.equal(await fingerprint(a),aId);
  assert.deepEqual(await a.evaluate(keys=>Object.fromEntries(keys.map(key=>[key,localStorage.getItem(key)])),Object.keys(legacy)),legacy);

  const added=await participant(768,"pulse"); await open(added,"enroll");
  await fill(added,{deviceName:"Планшет",password,confirmPassword:password}); await action(added,"enroll-create");
  await added.getByText("Показать секретный код",{exact:true}).click();
  const request=await material(added,"request").inputValue(), pairing=await material(added,"pairingCode").inputValue();
  await a.getByText("Подтвердить новое устройство",{exact:true}).click();
  assert.ok(request.startsWith("alt-enroll-v2."));
  await field(a,"request").fill(request);
  await field(a,"secretCode").fill("0".repeat(64)); await action(a,"enroll-preview");
  await a.locator(".id-form [role=alert]").waitFor();
  assert.equal(await a.locator("[data-identity-action=enroll-approve]").count(),0);
  await field(a,"secretCode").fill(pairing); await action(a,"enroll-preview");
  const check=a.getByRole("checkbox",{name:/Подключаю своё устройство/});
  await check.waitFor();
  assert.ok(await check.evaluate(input=>input.required&&!input.checked));
  await check.check();
  await action(a,"enroll-approve"); const response=await material(a,"response").inputValue();
  await textButton(added,"У меня есть ответ").click(); await fill(added,{response,expectedFastFingerprint:aId,password});
  await action(added,"enroll-finish"); await status(added,"unlocked"); await profile(added,"fast"); assert.equal(await fingerprint(added),aId);
  await added.locator('[data-identity-contact="'+bId+'"]').waitFor();
  await added.reload({waitUntil:"domcontentloaded"}); await status(added,"locked");
  await field(added,"password").fill(password); await action(added,"unlock"); await status(added,"unlocked");
  await profile(added,"fast"); await added.locator('[data-identity-contact="'+bId+'"]').waitFor();
  assert.equal(await textButton(added,"Изменить карточку").count(),0);
  await textButton(a,"Отозвать Планшет").click(); await action(a,"revoke"); await a.getByText("Отозвано",{exact:true}).waitFor();

  const recovery=await participant(320,"folio"); await open(recovery,"restore");
  await recovery.locator(".id-import input[type=file]").setInputFiles({name:"altnet-backup.altnet",mimeType:"text/plain",buffer:Buffer.from(original.backup)});
  await fill(recovery,{recoveryCode:original.code,deviceName:"Восстановлено",password,confirmPassword:password});
  await recovery.getByRole("checkbox",{name:"Отозвать прежние устройства при восстановлении"}).check();
  await action(recovery,"restore"); await status(recovery,"unlocked"); await profile(recovery,"fast"); assert.equal(await fingerprint(recovery),aId);
  assert.deepEqual(failures,[]); console.log(values.engine,"— 4 изолированных клиента, обе карточки, резервирование, контакты, вход, подключение и отзыв устройств");
} finally {await browser.close();}
