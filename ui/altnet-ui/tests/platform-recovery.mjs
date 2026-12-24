import {strict as assert} from "node:assert";
import {parseArgs} from "node:util";
import {chromium,firefox} from "playwright";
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
      const profile=width===390?"anon":"fast";
      await p.addInitScript(active=>localStorage.setItem("altnet.profile.v1",active),profile);
      await p.route("**/*",route=>route.request().url().startsWith(url)&&route.request().method()==="GET"?route.continue():route.abort());
      await p.goto(url+"admin#section/profile");
      const field=name=>p.locator('[data-identity-field="'+name+'"]:visible');
      const action=name=>p.locator('[data-identity-action="'+name+'"]:visible').click();
      const rescue=p.locator(".id-rescue");
      const password=crypto.randomUUID();
      await p.locator('[data-identity-open="help"]').click();
      for(const name of ["Анонимный","Быстрый"]){
        await click(name,rescue);
        assert.equal(await btn(name,rescue).getAttribute("aria-pressed"),"true");
      }
      await click("Двое из трёх",rescue);
      await click("Продолжить с сохранённым запросом",rescue);
      for(const key of ["pending","first","second","phrase"])await field(key).fill("тест");
      await click("Начать заново",rescue);
      await click("Продолжить с сохранённым запросом",rescue);
      for(const key of ["pending","first","second","phrase"])assert.equal(await field(key).inputValue(),"");
      await click("Начать заново",rescue);
      await click("Моё устройство",rescue);
      await field("password").fill(password);await field("confirmPassword").fill(password);
      await action("rescue-request");
      await p.locator("[data-rescue-check]").waitFor();
      await click("Начать заново",rescue);
      assert.equal(await p.locator("[data-rescue-check]").count(),0);
      assert.equal(await field("password").inputValue(),"");
      await p.reload();
      await p.locator('[data-identity-open="register"]:visible').click();
      for(const [name,value] of Object.entries({name:"Луна",callsign:"След",fastName:"Маяк",fastCallsign:"Юг",
        deviceName:"Проверка",password,confirmPassword:password}))await field(name).fill(value);
      await action("register");
      const backup=p.locator(".id-backup");
      await backup.locator("summary").click();
      const code=await backup.locator('[data-identity-value="recoveryCode"]').inputValue();
      assert.ok(code.length>10);
      await backup.getByRole("checkbox").check();await action("backup-done");
      await p.evaluate(async profile=>{
        const {accountService:a}=await import("/src/core/identity/accountService.ts");
        const {createAccount,invitation}=await import("/src/core/identity/account.ts");
        for(const name of ["Море","Запад","Снег"]){
          const {session}=await createAccount({name,callsign:name,fastName:name,fastCallsign:name,
            deviceName:"Станция",password:crypto.randomUUID()});
          const id=session.personas[profile].id;
          await a.trustContact(profile,invitation(session,profile),id);
          await a.setReputation(profile,"person",id,"trusted");
        }
        location.hash="#section/security";
      },profile);
      const center=p.locator("[data-security-center]");
      const summary=center.locator("summary").filter({hasText:"Что делать при подозрении"});
      await summary.click();
      assert.ok(await summary.locator("..").evaluate(e=>e.open));
      await summary.click();
      const setup=center.locator("[data-rescue-setup]");
      await setup.locator("summary").click();
      await click("Двое из трёх",setup);
      for(let i=0;i<3;i++){
        const helper=setup.locator('select[name="helper'+i+'"]');
        if(i)assert.ok(await helper.locator("option").nth(i).isDisabled());
        await helper.selectOption({index:i+1});
      }
      const phrase=Array.from({length:6},()=>crypto.randomUUID().slice(0,8)).join(" ");
      const fill=(name,value)=>setup.locator('input[name="'+name+'"]').fill(value);
      await fill("password",password);await fill("recoveryCode",code);
      await fill("phrase",phrase);await fill("repeat",phrase+"x");
      await action("rescue-create");await setup.getByText("Фразы не совпадают.").waitFor();
      assert.equal(await setup.locator(".id-rescue-card").count(),0);
      await fill("repeat",phrase);await action("rescue-create");
      const files=setup.locator("[data-identity-value^=part-]");
      await files.nth(2).waitFor();
      assert.ok(await files.evaluateAll((elements,secrets)=>{
        const packets=elements.map(e=>e.value);
        return new Set(packets).size===3&&packets.every(v=>v.length>100&&secrets.every(s=>!v.includes(s)));
      },[code,phrase,password]));
      await click("Скрыть файлы",setup);
      assert.equal(await files.count(),0);
      for(const key of ["password","phrase","repeat","recoveryCode"])assert.equal(await setup.locator('input[name="'+key+'"]').inputValue(),"");
      assert.deepEqual(errors,[]);
      await p.close();console.log(engine.name(),width,"OK");
    }
  }finally{await browser.close();}
}
