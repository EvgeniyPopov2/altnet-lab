import {strict as assert} from "node:assert";
import {parseArgs} from "node:util";
import {chromium,firefox} from "playwright";
import {readFile} from "node:fs/promises";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
for(const engine of [chromium,firefox]){
  const browser=await engine.launch();
  try{
    for(const width of [1440,390]){
      const p=await browser.newPage({viewport:{width,height:900},reducedMotion:"reduce"});
      const errors=[];
      p.on("pageerror",e=>errors.push(e.message));
      p.setDefaultTimeout(5800);
      p.setDefaultNavigationTimeout(16000);
      await p.addInitScript(()=>window===window.top&&localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]'));
      const btn=(name,root=p)=>root.getByRole("button",{name,exact:true});
      const click=(name,root)=>btn(name,root).click();
      // HTTPS нужен для WebAuthn. Все файлы берём только с локального тестового Vite.
      const virtual=engine===chromium;
      const origin=virtual?"https://identity.test/":url;
      await p.route("**/*",async route=>{
        const req=route.request();
        if(!req.url().startsWith(origin)||req.method()!=="GET")return route.abort();
        if(!virtual)return route.continue();
        const response=await route.fetch({url:url+req.url().slice(origin.length),maxRedirects:0});
        await route.fulfill({response});
      });
      if(virtual){
        const cdp=await p.context().newCDPSession(p);
        await cdp.send("WebAuthn.enable");
        await cdp.send("WebAuthn.addVirtualAuthenticator",{options:{protocol:"ctap2",ctap2Version:"ctap2_1",
          transport:"internal",hasResidentKey:true,hasUserVerification:true,isUserVerified:true,hasPrf:true,
          hasHmacSecret:true,automaticPresenceSimulation:true}});
      }
      await p.addInitScript(()=>{
        localStorage.setItem("altnet.profile.v1","fast");
        Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{window.copy=text;}}});
      });
      await p.goto(origin+"admin#section/profile");
      const state=s=>p.locator('[data-identity-state="'+s+'"]').waitFor();
      const action=s=>p.locator('[data-identity-action="'+s+'"]:visible').click();
      const field=s=>p.locator('[data-identity-field="'+s+'"]:visible');
      const password=crypto.randomUUID();
      await state("absent");
      await p.locator('[data-identity-open="register"]:visible').click();
      for(const [name,value] of Object.entries({name:"Луна",callsign:"След",fastName:"Маяк",fastCallsign:"Юг",
        deviceName:"Проверка",password,confirmPassword:password}))await field(name).fill(value);
      await action("register");
      await state("unlocked");
      const backup=p.locator(".id-backup");
      await click("Копировать",backup);
      assert.ok(await p.evaluate(()=>window.copy===document.querySelector('[data-identity-value="backup"]').value&&!!window.copy));
      const [saved]=await Promise.all([p.waitForEvent("download"),click("Сохранить файл",backup)]);
      const text=await readFile(await saved.path(),"utf8");
      assert.ok(text.length>100&&!text.includes(password)&&text===await p.evaluate(()=>window.copy));
      await saved.delete();
      await backup.locator("summary").click();
      const code=await backup.locator('[data-identity-value="recoveryCode"]').inputValue();
      assert.ok(code.length>10&&!text.includes(code));
      await backup.getByRole("checkbox").check();await action("backup-done");
      const quick=p.locator("[data-quick-access]"),form=quick.locator('[data-quick-method="pin"]');
      const status=quick.getByRole("status");
      const screen=quick.locator("[data-screen-lock]");
      const input=name=>form.locator('input[name="'+name+'"]');
      const id=()=>p.locator('[data-identity-value="fingerprint"]:visible').getAttribute("title");
      const before=await id();assert.ok(before);
      const pin=String(crypto.getRandomValues(new Uint32Array(1))[0]%900000+100000);
      const configure=async (value,repeat=value)=>{
        await input("password").fill(password);
        await input("pin").fill(value);await input("repeat").fill(repeat);
        await form.locator("button").click();
      };
      const unlock=async value=>{await input("pin").fill(value);await form.locator("button").click();};
      await configure(pin,pin+"3");
      await status.getByText("PIN не совпадает.").waitFor();
      assert.equal(await input("password").inputValue(),"");
      await configure(pin);await screen.waitFor();
      await screen.click();await state("locked");
      await unlock(pin+"1");await status.filter({hasText:/Осталось попыток/}).waitFor();
      await unlock(pin);await state("unlocked");assert.equal(await id(),before);
      await quick.locator("summary").click();
      await configure(pin+"2");
      await status.filter({hasText:/Готово/}).waitFor();
      await screen.click();await state("locked");
      await unlock(pin);await status.filter({hasText:/Осталось попыток/}).waitFor();
      await unlock(pin+"2");await state("unlocked");
      if(virtual){
        await quick.locator("summary").click();
        const bio=quick.locator('[data-quick-method="bio"]');
        await bio.locator("input").fill(password);await bio.getByRole("button").click();
        await status.filter({hasText:/Готово/}).waitFor();
        await screen.click();await state("locked");
        await bio.getByRole("button").click();await state("unlocked");assert.equal(await id(),before);
      }
      await click("Отключить",quick);
      await screen.waitFor({state:"detached"});
      await configure(pin);
      await screen.click();await state("locked");
      for(let attempt=1;attempt<=5;attempt++){
        await unlock(pin+"3");
        if(attempt<5)await status.filter({hasText:new RegExp("Осталось попыток.*"+(5-attempt))}).waitFor();
      }
      await quick.waitFor({state:"detached"});
      await state("locked");
      await field("password").fill(password);await action("unlock");await state("unlocked");
      assert.equal(await id(),before);
      await configure(pin);await screen.waitFor();
      await p.reload();await state("locked");
      assert.equal(await quick.count(),0);
      assert.ok(!await p.evaluate(({password,code})=>Object.values(localStorage).some(x=>x.includes(password)||x.includes(code)),{password,code}));
      assert.deepEqual(errors,[]);
      await p.close();console.log(engine.name(),width,"OK");
    }
  }finally{await browser.close();}
}
