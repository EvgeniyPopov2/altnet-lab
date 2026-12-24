import {register} from "./qa-accounts.mjs";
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
      const confirm=async(target,accept,expected)=>{
        const answer=p.waitForEvent("dialog").then(async d=>{
          const message=d.message();
          await(accept?d.accept():d.dismiss());
          assert.match(message,expected);
        });
        await Promise.all([answer,target.click()]);
      };
      const profile=width===390?"anon":"fast";
      await p.addInitScript(profile=>{
        localStorage.setItem("altnet.profile.v1",profile);
        localStorage.setItem("altnet.mail.store.v1",JSON.stringify({version:1,messages:[{id:"old",folder:"inbox",
          createdAt:1,updatedAt:1,from:"Контакт",to:["a"],subject:"Прошлое письмо",body:"Из первого архива"}]}));
        Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{window.copy=text;}}});
      },profile);
      await p.goto(url+"admin#section/profile");
      await p.locator("[data-identity-state=absent]").waitFor();
      const contacts=await register(p,["Юг","Запад","Восток","Лёд","Ветер"],profile);
      await p.evaluate(async({profile,contacts})=>{
        const {accountService:a}=await import("/src/core/identity/accountService.ts");
        for(const id of contacts.slice(0,4))await a.setReputation(profile,"person",id,"trusted");
        location.hash="#section/mail";
      },{profile,contacts});
      const mail=p.getByRole("region",{name:"Почта AltNet",exact:true});
      const prefs=p.locator(".im-prefs");
      const folders=async ()=>{
        await mail.waitFor();
        if(!await btn("Управление ящиками",mail).isVisible())await click("Папки",mail);
      };
      const back=()=>click("Вернуться в почту",prefs);
      const boxes=async()=>{await folders();await click("Управление ящиками",mail);};
      const alias=prefs.getByLabel("Короткое имя почты");
      await mail.waitFor();
      if(width>600){
        await click("Мои ящики",mail);await alias.waitFor();await back();
      }
      await boxes();
      const old=btn("Читать локальный архив прежней версии",prefs);
      if(profile==="fast"){
        const contents=()=>p.evaluate(()=>localStorage.getItem("altnet.mail.store.v1"));
        const previous=await contents();
        await old.click();await p.getByText("Прошлое письмо",{exact:true}).click();
        await p.getByText("Из первого архива").waitFor();
        await click("← К настройкам");await alias.waitFor();
        assert.equal(await contents(),previous);
      }else assert.equal(await old.count(),0);
      const sign=btn("Подписать адрес",prefs);
      for(const s of ["ab","2test","имя","one two"]){
        await alias.fill(s);assert.ok(await sign.isDisabled());
      }
      await alias.fill("PolarQA");
      assert.equal(await alias.inputValue(),"polarqa");
      await sign.click();
      await btn("Убрать адрес",prefs).waitFor();
      const copied=async label=>{
        await p.evaluate(()=>{window.copy="";});
        await btn(label,prefs).last().click();
        return p.evaluate(()=>window.copy);
      };
      assert.equal(await copied("Копировать короткий адрес"),"polarqa@mail.alt");
      const full=await copied("Копировать адрес");
      assert.ok(full.endsWith("@mail.alt")&&full!=="polarqa@mail.alt");
      await prefs.getByLabel("Имя ящика").fill("team");await click("Добавить ящик",prefs);
      assert.equal(await copied("Копировать короткий адрес"),"team+polarqa@mail.alt");
      await click("Убрать адрес",prefs);
      await btn("Убрать адрес",prefs).waitFor({state:"detached"});
      assert.equal(await alias.inputValue(),"");
      await click("Сохранить",prefs);
      await folders();await click("Ярлыки",mail);
      await prefs.getByLabel("Новый ярлык").fill("Арктика");
      await click("Создать ярлык",prefs);await click("Сохранить",prefs);
      await folders();
      const tag=mail.getByRole("button",{name:/^Арктика/});
      await tag.click();
      await folders();assert.equal(await tag.getAttribute("aria-current"),"true");
      await click("Поиск адресов",mail);await prefs.getByText("Нет активных запросов").waitFor();
      assert.ok(await btn("Проверить ответы",prefs).isDisabled(),"Нет службы доставки в локальном архиве");
      await prefs.getByRole("status").filter({hasText:/локальный архив/}).waitFor();
      await back();await boxes();
      const reg=p.locator("[data-name-registry]");
      await click("Настроить реестр",reg);
      const options=reg.getByRole("checkbox");
      assert.equal(await options.count(),5);
      const getCode=btn("Получить код группы",reg);
      for(let i=0;i<4;i++){assert.ok(await getCode.isDisabled());await options.nth(i).check();}
      await getCode.click();
      const code=await reg.locator("code").innerText();
      const connect=btn("Подключить реестр",reg);
      assert.ok(await connect.isDisabled());
      await reg.getByLabel("Я сверил код группы").check();
      await options.nth(3).uncheck();assert.equal(await connect.count(),0);
      await options.nth(3).check();await getCode.click();
      assert.equal(await reg.locator("code").innerText(),code);
      assert.ok(await connect.isDisabled());
      await reg.getByLabel("Я сверил код группы").check();await connect.click();
      await reg.getByText("Нужно 3 из 4").waitFor();
      await alias.fill("polarqa");assert.ok(await sign.isDisabled());
      const submit=btn("Зарегистрировать имя",reg);
      await confirm(submit,false,/Закрепить polarqa/);
      assert.equal(await reg.getByRole("status").count(),0);
      await click("Проверить имя",reg);
      await reg.getByRole("status").filter({hasText:"polarqa@mail.alt"}).waitFor();
      await click("Проверить ответы",reg);
      await reg.getByText(/Участники пока недоступны/).waitFor();
      await confirm(submit,true,/Закрепить polarqa/);
      await reg.getByRole("status").filter({hasText:/Согласий/}).waitFor();
      assert.ok(await sign.isDisabled());
      await back();await boxes();
      await reg.getByText("Код и участники группы").click();
      assert.equal(await reg.locator("details code").innerText(),code);
      await reg.getByRole("status").filter({hasText:/Согласий/}).waitFor();
      assert.deepEqual(errors,[]);
      await p.close();console.log(engine.name(),width,"OK");
    }
  }finally{await browser.close();}
}
