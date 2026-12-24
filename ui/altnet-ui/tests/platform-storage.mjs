// No native services or real files. Exercise UI and local account with a bounded storage double.
import {strict as assert} from "node:assert";
import {parseArgs} from "node:util";
import {chromium,firefox} from "playwright";
import {register} from "./qa-accounts.mjs";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);

for(const engine of [chromium,firefox]){
  const browser=await engine.launch();
  try{
    for(const profile of ["anon","fast"]){
      const p=await browser.newPage({viewport:{width:profile==="fast"?1250:390,height:840}});
      const errors=[];
      p.on("pageerror",err=>errors.push(err.name));
      p.setDefaultTimeout(7500);
      await p.route("**/*",route=>{
        const req=route.request();
        if(!req.url().startsWith(url)||req.method()!=="GET")return route.abort();
        if(new URL(req.url()).pathname==="/src/core/nativeWorkspaceRecords.ts")
          return route.fulfill({contentType:"text/javascript",body:"export function workspaceRecords(){return window.storageDriver}"});
        return route.continue();
      });
      await p.goto(url+"tests/fixtures/platform-dialog.html");
      await p.evaluate(async profile=>{
        localStorage.setItem("altnet.profile.v1",profile);
        await (await import("/src/core/identity/accountService.ts")).accountService.initialize();
      },profile);
      const ids=await register(p,Array.from({length:10},(_,i)=>"Сосед "+(i+1)),profile);
      await p.evaluate(async({profile,ids})=>{
        const {accountService:a}=await import("/src/core/identity/accountService.ts");
        for(const id of ids.slice(0,9))await a.setReputation(profile,"person",id,"trusted");
        const me=a.getSnapshot().profiles[profile];
        const state={quota:1024,background:512,mode:1,used:800,paused:false,count:2,done:1,
          keeper:profile==="fast"?{paired:true,active:0}:undefined};
        window.operations=[];
        window.storageDriver={linuxSites:true,async batch(bucket,[{op,key,value}]){
          if(bucket!=="contact-attachments"||op!=="attachment"||value.profile!==profile||
            value.issuer!==me.id||value.device!==me.deviceId||!["usage","settings","purge"].includes(key)){
            window.operations.push({op:"unexpected"});throw Error("Unexpected native action");
          }
          if(key!=="usage"){
            const {quota,background,mode,paused,permanent,autonomous,delegates}=value;
            window.operations.push({op:key,quota,background,mode,paused,permanent,autonomous,devices:delegates?.length});
            if(window.failSave)throw Error("Disconnected");
            Object.assign(state,{quota,background,mode,paused,permanent});
            if(state.keeper)state.keeper.autonomous=autonomous;
            if(key==="purge")Object.assign(state,{count:0,done:0,used:0,mode:0});
          }
          return [new TextEncoder().encode(JSON.stringify(state)).buffer];
        }};
        (await import("/tests/fixtures/platform-storage.tsx")).show(profile);
      },{profile,ids});
      const button=name=>p.getByRole("button",{name,exact:true});
      const quota=p.locator("[data-custody-quota]"),background=p.locator("[data-custody-background]");
      const apply=p.locator("[data-custody-apply]");
      await p.locator("[data-custody-plan] > summary").click();
      for(const [field,invalid,valid] of [[background,["","-1","1.5","8388609"],"8388608"],[quota,["","-1","0.1","32769"],"32768"]]){
        for(const value of invalid){
          await field.fill(value);
          assert.ok(await apply.isDisabled(),"Invalid limit "+JSON.stringify(value)+" must block saving");
        }
        await field.fill(valid);assert.ok(await apply.isEnabled());
      }
      await button("Помощь друзьям · свой лимит").click();
      assert.equal(await quota.inputValue(),"32768");
      await button("Базовый · 1 ГиБ").click();
      assert.equal(await quota.inputValue(),"1024");
      const presets=p.locator(".nc-presets").last().getByRole("button");
      for(const [i,n] of [0,128,512,1024,4096,8192].entries()){
        await presets.nth(i).click();assert.equal(await quota.inputValue(),String(n));
        assert.equal(await p.locator("[data-custody-duty]").isEnabled(),n>=1024);
      }
      await p.locator("[data-custody-mode]").selectOption("0");
      assert.ok(await p.locator("[data-custody-duty]").isDisabled());
      await p.locator("[data-custody-mode]").selectOption("2");
      await p.locator("[data-custody-duty]").check();
      if(profile==="fast")await p.locator("[data-keeper-inbox]").check();
      else assert.equal(await p.locator("[data-keeper-inbox]").count(),0);
      await p.locator("[data-keeper-networks] > summary").click();
      const nets=p.locator('[data-keeper-group="network"]');
      await nets.first().selectOption("64");
      assert.equal(await nets.count(),8);assert.ok(await button("Назад").isDisabled());
      await button("Далее").click();
      assert.equal(await nets.count(),1);assert.ok(await button("Далее").isDisabled());
      await button("Назад").click();assert.equal(await nets.first().inputValue(),"64");
      const groups=p.locator("[data-keeper-networks] > summary");
      await p.locator("[data-keeper-strict]").check();
      await p.locator("[data-keeper-refresh]").uncheck();
      await p.locator('[data-keeper-group="machine"]').first().selectOption("1");
      await p.locator(".nc-metered input").first().check();
      await button("Сохранить группы").click();
      await p.getByText("Сохранено только на этом устройстве.").waitFor();
      await groups.click();await nets.first().waitFor({state:"detached"});
      await groups.click();assert.equal(await nets.first().inputValue(),"64");
      assert.ok(await p.locator(".nc-metered input").first().isChecked());
      assert.ok(await p.locator("[data-keeper-strict]").isChecked());
      assert.ok(!await p.locator("[data-keeper-refresh]").isChecked());
      await groups.click();
      await button("Удалить копии друзей").click();await button("Отмена").click();
      assert.deepEqual(await p.evaluate(()=>window.operations),[]);
      await p.evaluate(()=>{window.failSave=true;});
      await apply.click();await p.getByText(/Не удалось сохранить/).waitFor();
      assert.equal(await quota.inputValue(),"8192");
      await p.evaluate(()=>{window.failSave=false;});
      await apply.click();await p.getByText("Настройки сохранены").waitFor();
      const writes=await p.evaluate(()=>window.operations);
      assert.equal(writes.length,2);assert.deepEqual(writes[0],writes[1]);
      assert.equal(writes[1].quota,8192);assert.equal(writes[1].background,8388608);
      assert.equal(writes[1].devices,profile==="fast"?9:undefined);
      await background.fill("0");assert.ok(await apply.isEnabled());
      await p.locator("[data-custody-duty]").uncheck();
      await apply.click();await p.waitForFunction(()=>window.operations.length===3);
      const last=await p.evaluate(()=>window.operations.at(-1));
      assert.equal(last.background,0);assert.equal(last.devices,profile==="fast"?0:undefined);
      assert.ok(!last.autonomous);
      await button("Удалить копии друзей").click();
      await button("Отключить автоприём и удалить копии друзей").click();
      await p.getByText("Зашифрованные копии удалены.").waitFor();
      assert.deepEqual(await p.evaluate(()=>window.operations.map(o=>o.op)),["settings","settings","settings","purge"]);
      assert.deepEqual(errors,[]);
      await p.close();console.log(engine.name(),profile,"storage controls passed");
    }
  }finally{await browser.close();}
}
