// No physical devices. Any attempt to capture is recorded, including an unexpected retry.
import {strict as assert} from "node:assert";
import {chromium} from "playwright";
import {parseArgs} from "node:util";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
const browser=await chromium.launch();
try{
  for(const width of [390,1440,320,768]){
    const p=await browser.newPage({viewport:{width,height:width===320?568:850},locale:"ru-RU"});
    p.setDefaultTimeout(7500);
    const errors=[];
    p.on("pageerror",e=>errors.push(e.message));
    await p.addInitScript(()=>{
      localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');
      localStorage.setItem("altnet.profile.v1","fast");
      const f=window.qaAV={requests:[],tracks:[],deny:true};
      const devices=navigator.mediaDevices;
      Object.defineProperty(devices,"enumerateDevices",{value:async()=>[]});
      Object.defineProperty(devices,"getUserMedia",{value:async opts=>{
        const mode=opts.video?"camera":"mic";
        f.requests.push(mode);
        if(f.deny)throw new DOMException("Отказ тестового устройства","NotAllowedError");
        let stream;
        if(opts.video){
          f.canvas=document.createElement("canvas");
          f.canvas.width=320;f.canvas.height=180;
          const ctx=f.canvas.getContext("2d");
          stream=f.canvas.captureStream(12);
          f.interval=setInterval(()=>{ctx.fillStyle=Date.now()%200>100?"#282":"#49a";ctx.fillRect(0,0,320,180);},80);
        }else{
          f.audio=new AudioContext();
          const source=f.audio.createOscillator(),sink=f.audio.createMediaStreamDestination();
          source.connect(sink);source.start();await f.audio.resume();
          stream=sink.stream;
        }
        f.tracks.push(...stream.getTracks());return stream;
      }});
    });
    await p.goto(url+"admin#section/av-settings");
    const modal=p.locator(".vv-dialog[open]");
    const button=name=>modal.getByRole("button",{name,exact:true});
    const start=button("Давайте проверим");
    const requests=()=>p.evaluate(()=>window.qaAV.requests);
    await start.waitFor();
    assert.deepEqual(await requests(),[]);
    const choose=name=>modal.getByRole("button",{name:new RegExp("^"+name)}).click();
    const settings=()=>p.evaluate(()=>JSON.parse(localStorage.getItem("altnet.settings.voiceVideo.v1.fast")));
    await choose("Режим рации");
    const assign=button("Нажмите для назначения");
    await assign.click();
    await p.keyboard.press("Control+Shift+v");
    assert.equal((await settings()).pttHotkey,"Ctrl+Shift+V");
    await assign.click();await p.keyboard.press("Escape");
    await assign.waitFor();
    assert.equal((await settings()).pttHotkey,"Ctrl+Shift+V");
    await assign.click();await p.keyboard.press("Space");
    assert.equal((await settings()).pttHotkey,"Space");
    await button("Сброс").click();
    assert.equal((await settings()).pttHotkey,"Не назначено");
    await assign.click();await choose("Активация по голосу");
    await p.keyboard.press("x");
    assert.equal((await settings()).pttHotkey,"Не назначено");
    const ranges=modal.locator('input[type="range"]');
    assert.equal(await ranges.count(),3);
    for(const [i,k] of ["micVolume","outputVolume","vadThreshold"].entries()){
      const range=ranges.nth(i);
      for(const [key,n] of [["Home",0],["End",100]]){
        await range.press(key);
        assert.equal((await settings())[k],n);
      }
    }
    const audio=()=>p.evaluate(()=>JSON.parse(localStorage.getItem("altnet.rtc.audio.v1.fast")));
    await choose("Студия");
    assert.equal((await audio()).preset,"off");
    await choose("Пользовательский");
    for(const preset of ["balanced","strong","music","off"]){
      await modal.getByLabel("Шумоподавление",{exact:true}).selectOption(preset);
      assert.equal((await audio()).preset,preset);
      for(const [i,k] of ["aec","agc"].entries()){
        const toggle=modal.getByRole("switch").nth(i);
        for(let step=0;step<2;step++){
          const next=!(await audio())[k];
          await toggle.click();
          assert.equal(await toggle.getAttribute("aria-checked"),String(next));
          assert.equal((await audio())[k],next);
        }
      }
    }
    await button("Сбросить обработку").click();
    await choose("Изоляция голоса");
    assert.equal((await audio()).preset,"balanced");
    await button("Отладка").click();
    await choose("Сбросить “Голос и видео”");
    assert.equal((await settings()).vadThreshold,65);
    await button("Голос").click();
    assert.deepEqual(await requests(),[]);
    await start.click();
    await modal.getByText(/Микрофон: .*Отказ тестового устройства/).waitFor();
    await button("Остановить").click();
    await p.evaluate(()=>{window.qaAV.deny=false;});
    await start.click();
    await p.waitForFunction(()=>window.qaAV.tracks[0]?.readyState==="live");
    await p.waitForFunction(()=>Number(document.querySelector(".vv-meter")?.getAttribute("aria-valuenow"))>0);
    await button("Видео").click();
    await p.waitForFunction(()=>window.qaAV.tracks[0].readyState==="ended");
    await button("Голос").click();
    await p.waitForTimeout(400);
    assert.deepEqual(await requests(),["mic","mic"],"Returning to the voice tab restarted capture");
    await start.waitFor();
    await button("Видео").click();await start.click();
    await p.waitForFunction(()=>document.querySelector(".vv-dialog video")?.videoWidth===320);
    await button("Звуки").click();
    await p.waitForFunction(()=>window.qaAV.tracks.at(-1)?.readyState==="ended");
    await button("Отладка").click();await button("Видео").click();
    await start.waitFor();assert.deepEqual(await requests(),["mic","mic","camera"]);
    await button("Голос").click();await start.click();
    await p.waitForFunction(()=>window.qaAV.tracks.at(-1)?.readyState==="live");
    await p.keyboard.press("Escape");await modal.waitFor({state:"hidden"});
    await p.waitForFunction(()=>window.qaAV.tracks.every(t=>t.readyState==="ended"));
    assert.deepEqual(await requests(),["mic","mic","camera","mic"]);
    assert.deepEqual(errors,[]);
    await p.close();console.log(width,"отказ, сигнал, смена вкладок и остановка");
  }
  // Отдельное окно настольного клиента. Захват и звук полностью синтетические.
  const native=await browser.newPage({viewport:{width:390,height:840}});
  native.setDefaultTimeout(5000);
  await native.addInitScript(()=>{
    localStorage.setItem("altnet.profile.v1","fast");
    localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');
    for(const key of ["fast","anon"])localStorage.setItem("altnet.rtc.audio.v1."+key,'{"preset":"music","aec":false}');
    const qa=window.qaProbe={ops:[],reply:"played"};
    window.altNetSecurity={desktopAir:async(op,target)=>{
      qa.ops.push([op,target]);
      if(op==="close")return [];
      if(op==="speaker")return [{op:qa.reply}];
      if(op==="preview")return await new Promise(resolve=>{qa.finish=resolve;});
      throw Error("Unexpected "+op);
    }};
  });
  await native.goto(url+"admin#section/av-settings");
  const probe=native.locator(".vv-dialog[open]");
  const press=name=>probe.getByRole("button",{name,exact:true}).click();
  await press("Проверить динамики");
  await native.waitForFunction(()=>window.qaProbe.ops.length===2);
  assert.deepEqual(await native.evaluate(()=>window.qaProbe.ops),[["speaker",""],["close","test"]]);
  await native.evaluate(()=>{window.qaProbe.reply="deviceError";});
  await press("Проверить динамики");
  await probe.getByText(/Проверка остановлена/).first().waitFor();
  await press("Видео");
  await press("Давайте проверим");
  await native.waitForFunction(()=>!!window.qaProbe.finish);
  await press("Отладка");
  await native.evaluate(()=>window.qaProbe.finish([{op:"deviceError"}]));
  await press("Сбросить обработку");
  await native.waitForFunction(()=>JSON.parse(localStorage.getItem("altnet.rtc.audio.v1.fast")).preset==="balanced");
  assert.equal(await native.evaluate(()=>JSON.parse(localStorage.getItem("altnet.rtc.audio.v1.anon")).preset),"music");
  await press("Сбросить скрытые подсказки");
  await probe.getByText("Подсказки восстановлены.").waitFor();
  await press("Видео");
  assert.equal(await probe.getByText(/Проверка остановлена/).count(),0);
  await press("Закрыть");
  assert.deepEqual(await native.evaluate(()=>window.qaProbe.ops.slice(2)),[["speaker",""],["close","test"],["preview",""],["close","test"]]);
  await native.close();
  const blocked=await browser.newPage();
  blocked.setDefaultTimeout(5000);
  const errors=[];
  blocked.on("pageerror",e=>errors.push(e.message));
  await blocked.addInitScript(()=>{
    localStorage.setItem("altnet.profile.v1","fast");
    localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');
    const key="altnet.settings.voiceVideo.v1.fast";
    localStorage.setItem(key,JSON.stringify({inputMode:"ptt",pttHotkey:"V"}));
    for(const method of ["getItem","setItem"]){
      const original=Storage.prototype[method];
      Storage.prototype[method]=function(k,...args){
        if(!window.allowSettings&&k===key)throw new DOMException("Test","SecurityError");
        return original.call(this,k,...args);
      };
    }
  });
  await blocked.goto(url+"admin#section/av-settings");
  const modal=blocked.locator(".vv-dialog[open]");
  await modal.getByRole("button",{name:/^Режим рации/}).click();
  await modal.getByRole("alert").filter({hasText:"не сохранены"}).waitFor();
  await blocked.evaluate(()=>{window.allowSettings=true;});
  assert.equal(await blocked.evaluate(()=>JSON.parse(localStorage.getItem("altnet.settings.voiceVideo.v1.fast")).pttHotkey),"V");
  await modal.getByRole("button",{name:/^Активация по голосу/}).click();
  await modal.getByRole("alert").filter({hasText:"не сохранены"}).waitFor({state:"hidden"});
  await modal.getByRole("button",{name:"Закрыть",exact:true}).click();
  await modal.waitFor({state:"hidden"});
  assert.deepEqual(errors,[]);
  await blocked.close();
}finally{await browser.close();}
