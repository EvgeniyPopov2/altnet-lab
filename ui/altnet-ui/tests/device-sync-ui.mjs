import assert from "node:assert/strict";
import {chromium} from "playwright";
const browser=await chromium.launch({executablePath:process.env.DESIGN_BROWSER || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"});
const base=process.env.ALTNET_TEST_URL || "http://127.0.0.1:5189",password="Local device sync fixture password",errors=[];
const field=(p,n)=>p.locator('[data-identity-field="'+n+'"]:visible');
const value=(p,n)=>p.locator('[data-identity-value="'+n+'"]:visible');
const action=(p,n)=>p.locator('[data-identity-action="'+n+'"]:visible').click();
const open=(p,n)=>p.locator('[data-identity-open="'+n+'"]:visible').click();
const state=(p,n)=>p.locator('[data-identity-state="'+n+'"]:visible').waitFor();
const profile=(p,n)=>p.locator('[data-identity-mode="'+n+'"]:visible').click();
const fill=async(p,v)=>{for(const [k,x] of Object.entries(v))await field(p,k).fill(x);};
async function page(width) {
  const c=await browser.newContext({viewport:{width,height:width<600?844:970},locale:"ru-RU",reducedMotion:"reduce"});
  await c.addInitScript(()=>localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]'));
  const p=await c.newPage();p.setDefaultTimeout(20000);p.on("pageerror",e=>errors.push(e.message));
  await p.goto(base+"/admin#section/profile");await state(p,"absent");return p;
}
async function home(p) {await p.evaluate(()=>{location.hash="#section/profile";});await state(p,"unlocked");}
async function transferQr(source,destination,step) {
  const box=source.locator('[data-device-qr="'+step+'"]'),reader=destination.locator('[data-device-reader="'+step+'"]');
  await box.locator("summary").click();
  const files=[];
  for(let n=1;n<=96;n++) {
    const img=box.locator('img[data-part="'+n+'"]');
    await img.waitFor();
    const [url,count]=await img.evaluate(el=>[el.src,Number(el.dataset.count)]);
    assert.ok(url.startsWith("data:image/png;base64,"));
    files.push({name:"scan-"+n+".png",mimeType:"image/png",buffer:Buffer.from(url.split(",")[1],"base64")});
    if(n===count)break;
    await box.locator("[data-qr-next]").click();
  }
  assert.ok(files.length>1);
  assert.equal(new Set(files.map(f=>f.buffer.toString("base64"))).size,files.length,"Duplicate QR frame");
  assert.ok(await box.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  await reader.locator("input").setInputFiles(files.reverse());
  await reader.locator("input:enabled").waitFor({timeout:60000});
  assert.equal(await reader.locator('[role=status]').innerText(),"QR-код прочитан.");
  assert.ok(await field(destination,step).inputValue()===await value(source,step).inputValue());
  await box.locator("summary").click();
  console.log("QR",step,files.length);
}
async function mark(p,label,selection) {
  await p.evaluate(()=>{location.hash="#section/reputation";});await p.locator(".rep-page").waitFor();
  await p.locator(".rep-tabs button").getByText("Материал",{exact:true}).click();
  await p.locator('.rep-composer input[placeholder="bafy…"]').fill("bafybeigdyrzt5sfp7udm7hu76uh7y26nf3uyhfiikvcdp63prcxm26fwh4");
  await p.locator('.rep-composer input[maxlength="120"]').fill(label);
  await p.locator(".rep-composer select").selectOption(selection);
  await p.locator(".rep-composer button.rep-save").click();await p.locator('.rep-composer [role="status"]').waitFor();
}
try {
  const a=await page(1440),b=await page(390);
  await open(a,"register");await fill(a,{name:"Аноним",callsign:"След",fastName:"Основной",fastCallsign:"Маяк",deviceName:"Основной",password,confirmPassword:password});
  await action(a,"register");await state(a,"unlocked");
  await a.getByText("Показать код восстановления",{exact:true}).click();
  await a.getByRole("checkbox",{name:"Я сохранил копию и код отдельно"}).check();await action(a,"backup-done");
  await profile(a,"fast");const fingerprint=await value(a,"fingerprint").getAttribute("title");
  await open(b,"enroll");await fill(b,{deviceName:"Мобильный",password,confirmPassword:password});await action(b,"enroll-create");
  await b.getByText("Показать секретный код",{exact:true}).click();
  const code=await value(b,"pairingCode").inputValue();
  await b.getByText("Показать секретный код",{exact:true}).click();
  await a.getByText("Подтвердить новое устройство",{exact:true}).click();
  await transferQr(b,a,"request");await field(a,"secretCode").fill(code);await action(a,"enroll-preview");
  const confirm=a.getByRole("checkbox",{name:/Подключаю своё устройство/});
  await confirm.waitFor();
  assert.equal(await confirm.isChecked(),false);
  assert.equal(await confirm.evaluate(el=>el.form.checkValidity()),false);
  const codeText=code.replace(/[\s:-]/g,"").toLowerCase();
  const shown=await confirm.locator("..").innerText();
  assert.ok(shown.includes(codeText.slice(0,8))&&shown.includes(codeText.slice(-8)));
  await confirm.check();
  await action(a,"enroll-approve");
  await b.getByRole("button",{name:"У меня есть ответ",exact:true}).click();
  await transferQr(a,b,"response");
  await fill(b,{expectedFastFingerprint:fingerprint,password});await action(b,"enroll-finish");await state(b,"unlocked");
  await profile(a,"anon");await profile(b,"anon");await mark(a,"Проверка", "trusted");await home(a);await home(b);
  const aOwn=await a.locator('[data-identity-device]').filter({hasText:"Это устройство"}).getAttribute("data-identity-device");
  const bOwn=await b.locator('[data-identity-device]').filter({hasText:"Это устройство"}).getAttribute("data-identity-device");
  await a.locator(".id-device-sync summary").click();await a.locator("[data-device-sync-recipient]").selectOption(bOwn);
  await action(a,"device-sync-create");const packet=await value(a,"device-sync-packet").inputValue();
  assert.ok(packet.startsWith("alt-device-sync-v2."));assert.ok(!packet.includes("Проверка"));
  await b.locator(".id-device-sync summary").click();await b.locator("[data-device-sync-sender]").selectOption(aOwn);
  await field(b,"device-sync-input").fill(packet);await action(b,"device-sync-receive");
  await b.locator(".id-device-sync [role=status]").getByText("Изменения сохранены на этом устройстве.").waitFor();
  const alert=b.locator("[data-login-alert]");
  await alert.getByText("Вход на другом устройстве").waitFor();
  await alert.getByRole("button",{name:"Понятно"}).click();
  await alert.waitFor({state:"detached"});
  await b.evaluate(()=>{location.hash="#section/reputation";});await b.locator(".rep-item").getByText("Проверка",{exact:true}).waitFor();
  await b.reload();
  await b.locator("[data-login-alert]").waitFor({state:"detached"});await b.evaluate(()=>{location.hash="#section/profile";});await state(b,"locked");await field(b,"password").fill(password);await action(b,"unlock");await state(b,"unlocked");
  await b.evaluate(()=>{location.hash="#section/reputation";});await b.locator(".rep-item").getByText("Проверка",{exact:true}).waitFor();
  // Manual roster import while a real native room is reported as active
  // must leave the exact input intact, then succeed once the room ends.
  await home(a);await home(b);await profile(a,"fast");await profile(b,"fast");
  const fastA=await a.locator('[data-identity-device]').filter({hasText:"Это устройство"}).getAttribute("data-identity-device");
  const fastB=await b.locator('[data-identity-device]').filter({hasText:"Это устройство"}).getAttribute("data-identity-device");
  const ad=a.locator('.id-device-sync');if(!await ad.evaluate(e=>e.open))await ad.locator('summary').click();
  await a.locator('[data-device-roster-recipient]').selectOption(fastB);await action(a,"device-roster-create");
  const roster=await value(a,"device-roster-packet").inputValue();assert.ok(roster.startsWith("alt-device-roster-v1."));
  const bd=b.locator('.id-device-sync');if(!await bd.evaluate(e=>e.open))await bd.locator('summary').click();
  await b.locator('[data-device-sync-sender]').selectOption(fastA);await field(b,"device-sync-input").fill(roster);
  await b.evaluate(()=>{window.__testRoomOpen=true;window.altNetVoice={air:async(op)=>op==="airPoll"?{room:window.__testRoomOpen?"room":null}:null};});
  await action(b,"device-sync-receive");
  await b.getByRole("alert").filter({hasText:"Завершите звонок"}).waitFor();
  assert.equal(await field(b,"device-sync-input").inputValue(),roster);
  await b.evaluate(()=>{window.__testRoomOpen=false;});await action(b,"device-sync-receive");
  await b.getByRole("status").filter({hasText:"Другие данные этим пакетом не синхронизируются"}).waitFor();
  assert.deepEqual(errors,[]);console.log("Ручной шифрованный обмен между своими устройствами и повторный вход: десктоп + мобильный интерфейс");
} finally {await browser.close();}
