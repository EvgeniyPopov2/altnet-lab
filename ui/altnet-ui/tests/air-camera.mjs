import {tagger} from "./qa-controls.mjs";
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {chromium} from "playwright";
import {createServer} from "vite";

const server = await createServer({plugins:process.env.ALT_QA_OUT?[tagger]:[],server:{host:"127.0.0.1",port:0},logLevel:"error"});
await server.listen();
  if(process.env.ALT_QA_OUT)process.env.ALT_QA_LOCAL_PORT=String(server.httpServer.address().port);
let browser;
try {
  browser = await chromium.launch(process.env.DESIGN_BROWSER ? {executablePath:process.env.DESIGN_BROWSER} : {});
  const port = server.httpServer.address().port;
  const jpeg = process.argv[2] ? (await readFile(process.argv[2])).toString("base64") : undefined;
  for (const width of [390, 1440]) {
    const page=await browser.newPage({viewport:{width,height:800}});
    await page.addInitScript(jpeg => {
      const canvas=document.createElement("canvas");
      canvas.width=320; canvas.height=180;
      const image=jpeg ?? canvas.toDataURL("image/jpeg").split(",")[1];
      let camera=false;
      window.avTest={starts:0,selected:"",remote:true,pending:false,resume:false};
      window.altNetVoice={air:async(op,json)=>{
        const arg=JSON.parse(json);
        if(op==="airCameraOn"){
          if(!navigator.userActivation.isActive) throw new Error("Требуется нажатие");
          camera=true;window.avTest.starts++;window.avTest.selected=arg.device;window.avTest.resume=arg.resume;
        }
        if(window.avTest.pending) camera=false;
        if(op==="airCameraOff") {camera=false;window.avTest.pending=false;}
        const frames={};
        for (const [id,on] of [["self",camera],["friend",window.avTest.remote]]) {
          if(on) frames[id]={serial:1,...(arg.known?.[id]===1?{}:{jpeg:image})};
        }
        return {active:camera,reconnecting:window.avTest.pending,error:"",devices:{video0:"Основная",video2:"USB"},frames};
      }};
    },jpeg);
    await page.goto(`http://127.0.0.1:${port}/tests/fixtures/native-voice.html?camera`);
    const incoming=page.getByAltText("Камера Маяк");
    await incoming.waitFor();
    assert.equal(await incoming.evaluate(async img=>{await img.decode();return img.naturalWidth;}),320);
    assert.equal(await page.evaluate(()=>window.avTest.starts),0);
    await page.getByLabel("Устройство камеры").selectOption("video2");
    await page.getByRole("button",{name:"Включить камеру"}).click();
    await page.getByAltText("Изображение вашей камеры").waitFor();
    assert.equal(await page.evaluate(()=>window.avTest.selected),"video2");
    await page.getByLabel("Шумоподавление").selectOption("strong");
    assert.equal(await page.evaluate(()=>JSON.parse(localStorage.getItem("altnet.rtc.audio.v1.fast")).preset),"strong");
    await page.getByRole("button",{name:"Выключить камеру"}).click();
    await page.getByAltText("Изображение вашей камеры").waitFor({state:"detached"});
    assert.ok(await incoming.isVisible());
    const opt=page.getByRole("checkbox",{name:/Возвращать видео/});
    assert.equal(await opt.isChecked(),false);
    await opt.check();
    await page.getByRole("button",{name:"Включить камеру"}).click();
    assert.equal(await page.evaluate(()=>window.avTest.resume),true);
    await page.evaluate(()=>{window.avTest.pending=true;});
    await page.getByRole("button",{name:"Отменить восстановление видео"}).click();
    await page.getByRole("button",{name:"Включить камеру"}).waitFor();
    assert.equal(await page.evaluate(()=>window.avTest.starts),2);
    await page.evaluate(()=>{window.avTest.remote=false;});
    await incoming.waitFor({state:"detached"});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.close();
  }
  console.log("Camera controls, decoded remote picture, device selection and noise preferences passed at 390 and 1440 px.");
} finally {
  await browser?.close();
  await server.close();
}
