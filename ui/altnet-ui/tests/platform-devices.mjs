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
}finally{await browser.close();}
