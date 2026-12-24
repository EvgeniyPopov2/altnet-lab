// Native IPC contract exercised by the actual component, without a real
// network, clipboard, microphone or camera. No invitations leave the page.
import {strict as assert} from "node:assert";
import {chromium,firefox} from "playwright";
import {parseArgs} from "node:util";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
for(const engine of [chromium,firefox]){
  const browser=await engine.launch();
  try{
    for(const host of [true,false]){
      const p=await browser.newPage({viewport:{width:host?1280:390,height:840}});
      p.setDefaultTimeout(5000);
      const errors=[];
      p.on("pageerror",e=>errors.push(e.message));
      await p.goto(url+"tests/fixtures/platform-dialog.html");
      await p.evaluate(async host=>{
        const {mount}=await import("/tests/fixtures/platform-pair.tsx");
        const link="alt://air/v1/"+"a".repeat(421);
        window.queue=[];
        window.ops=[];
        window.altNetDesktopRole=host?"host":"guest";
        Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{window.copied=text===link;}}});
        window.altNetSecurity={desktopAir:async(op,value)=>{
          if(op==="poll")return window.queue.splice(0);
          window.ops.push(op);
          if(op==="host")return [{op:"link",value:link}];
          if(op==="join"&&value!==link)throw Error();
          if(op==="confirm")return value==="123456"?[{op:"connected"}]:[];
          if(op==="text"){
            await new Promise(resolve=>{window.release=resolve;});
            return [{op:"sent",value,id:1}];
          }
          if(op==="call")return [{op:"talking"},{op:"level",id:62},{op:"videoReady"}];
          if(op==="videoOn")return [{op:"cameraOn"}];
          if(op==="videoOff")return [{op:"cameraOff"}];
          return [];
        }};
        mount();
      },host);
      const button=name=>p.getByRole("button",{name,exact:true});
      const click=name=>button(name).click();
      const push=(op,value="",id=0)=>p.evaluate(e=>{window.queue.push(e);},{op,value,id});
      if(host){
        await click("Создать приглашение");
        await click("Скопировать");
        assert.ok(await p.evaluate(()=>window.copied));
      }else{
        const input=p.getByLabel("Приглашение в Эфир");
        await input.fill("https://example.invalid/");
        assert.ok(await button("Подключиться").isDisabled());
        await input.fill("alt://air/v1/"+"a".repeat(421));
        await click("Подключиться");
      }
      await push("verify","123456");
      await p.getByText("123 456").waitFor();
      assert.equal(await button("Позвонить").count(),0);
      await click("Код совпадает");
      const field=p.getByLabel("Сообщение",{exact:true});
      await field.fill("   ");
      assert.ok(await button("Отправить").isDisabled());
      await field.fill("Первое");await click("Отправить");
      await p.waitForFunction(()=>!!window.release);
      assert.ok(await button("Отправить").isDisabled());
      const next=host?"Второе":"Первое";
      await field.clear();await field.fill(next);
      await p.evaluate(()=>window.release());
      await p.getByTitle("Отправлено").waitFor();
      assert.ok(await button("Отправить").isEnabled());
      assert.equal(await field.inputValue(),next,"A delayed reply must not erase the next draft");
      await push("ack","",1);
      await p.getByTitle("Доставлено").waitFor();
      await push("text","Получено",1);
      await p.getByRole("log").getByText("Получено").waitFor();
      if(!host){
        await push("call");
        await click("Отклонить");
        await button("Позвонить").waitFor();
        await push("call");
      }
      await click(host?"Позвонить":"Принять звонок");
      const meter=p.getByRole("meter");
      await click("Выключить микрофон");
      assert.equal(await meter.evaluate(n=>n.value),0);
      await click("Включить микрофон");
      assert.equal(await meter.evaluate(n=>n.value),62);
      await click("Включить камеру");
      assert.equal(await button("Выключить камеру").getAttribute("aria-pressed"),"true");
      await click("Выключить камеру");
      await push("cameraError");
      await p.getByText(/Голосовая связь продолжается/).waitFor();
      await click("Завершить");
      await button("Позвонить").waitFor();
      if(!host){
        await push("closed");
        await click("Вернуться к сообщениям");
      }else await click("Завершить сеанс");
      await p.waitForFunction(()=>window.ops.includes("close"));
      assert.deepEqual(await p.evaluate(()=>window.ops),[host?"host":"join","confirm","text",...host?[]:["end"],
        "call","mute","unmute","videoOn","videoOff","end","close"]);
      assert.deepEqual(errors,[]);
      console.log(engine.name(),host?"host":"guest","ok");
      await p.close();
    }
  }finally{await browser.close();}
}
