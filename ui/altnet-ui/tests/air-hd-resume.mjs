import assert from "node:assert/strict";
import {mkdir} from "node:fs/promises";
import path from "node:path";
import {chromium} from "playwright";
import {createServer} from "vite";

// Моделируется только доверенная граница native. Проверяется настоящий React и captureTrack.
const server=await createServer({server:{host:"127.0.0.1",port:0},logLevel:"error"});
await server.listen();
let browser,checks=0;
const root=`http://127.0.0.1:${server.httpServer.address().port}`;
async function fixture({tracks=false,width=1200}={}) {
  const page=await browser.newPage({viewport:{width,height:820}});
  await page.addInitScript(()=>{
    class Decoder {
      static async isConfigSupported(){return {supported:true};}
    }
    class Encoder {
      static async isConfigSupported(){return {supported:true};}
    }
    window.VideoDecoder=Decoder;window.VideoEncoder=Encoder;
    const state=window.hdTest={requests:[],deferOpen:false,deferStop:false,pollError:false,requireGesture:true,
      next:0,snapshot:{local:null,controlId:null,reconnecting:null,pending:false,tracks:{},error:"",capture:{camera:true,screen:true}}};
    const descriptor=id=>({v:2,id,source:"camera",format:"720p30",codec:"vp8"});
    state.waiting=(remainingMs=42000)=>{
      state.snapshot.local=null;state.snapshot.pending=false;
      state.snapshot.reconnecting={id:state.snapshot.controlId,remainingMs};
    };
    state.resume=()=>{
      state.snapshot.local=descriptor("new-wire-id");state.snapshot.reconnecting=null;
      state.snapshot.modes=[[1280,720,30,1382400],[960,540,20,650000]];
    };
    state.expire=()=>{state.snapshot.local=null;state.snapshot.controlId=null;state.snapshot.reconnecting=null;};
    window.altNetVoice={air:async(op,json)=>{
      const arg=JSON.parse(json);state.requests.push({op,arg,gesture:navigator.userActivation.isActive});
      if(op==="airVideoFrames"||op==="airCameraOff")return {active:false,reconnecting:false,error:"",devices:{video0:"Основная",video2:"USB"},frames:{}};
      if(op==="airTrackOpen"){
        if(state.requireGesture&&!navigator.userActivation.isActive)throw new Error("Требуется нажатие");
        const id=`control-${++state.next}`;
        state.snapshot={...state.snapshot,local:{...descriptor(id),source:arg.source},controlId:id,reconnecting:null};
        if(state.deferOpen)await new Promise(resolve=>state.releaseOpen=resolve);
        return {id,format:arg.format};
      }
      if(op==="airTrackPoll"){
        if(state.pollError)throw new Error("Соединение отсутствует");
        return {...state.snapshot};
      }
      if(op==="airTrackStop"){
        if(arg.cancelPending||arg.id===state.snapshot.controlId)state.expire();
        if(state.deferStop)await new Promise(resolve=>state.releaseStop=resolve);
        return {};
      }
      return {};
    }};
  });
  await page.goto(`${root}/tests/fixtures/air-hd-resume.html${tracks?"?tracks":""}`);
  await page.getByRole("button",{name:"HD-камера",exact:true}).waitFor();
  return page;
}
const openCount=page=>page.evaluate(()=>window.hdTest.requests.filter(r=>r.op==="airTrackOpen").length);
const stops=page=>page.evaluate(()=>window.hdTest.requests.filter(r=>r.op==="airTrackStop").map(r=>r.arg));
const settings=(page,detail)=>page.evaluate(detail=>window.dispatchEvent(new CustomEvent("hd-fixture",{detail})),detail);
async function start(page,{consent=true}={}) {
  const checkbox=page.getByRole("checkbox",{name:/Возвращать камеру/});
  if(await checkbox.count())await checkbox.setChecked(consent);
  await page.getByRole("button",{name:"HD-камера",exact:true}).click();
  await page.getByRole("button",{name:"Выключить HD-камеру",exact:true}).waitFor();
}
async function waiting(page) {
  await page.evaluate(()=>window.hdTest.waiting());
  await page.getByRole("button",{name:"Отменить восстановление HD-камеры"}).waitFor();
}
async function check(name,run) {await run();checks++;console.log(`PASS ${name}`);}

try {
  browser=await chromium.launch(process.env.DESIGN_BROWSER?{executablePath:process.env.DESIGN_BROWSER}:{});
  await check("HD consent defaults off; Open remains inside the click",async()=>{
    const page=await fixture();
    assert.equal(await page.getByRole("checkbox",{name:/Возвращать камеру/}).isChecked(),false);
    await start(page,{consent:false});
    const request=await page.evaluate(()=>window.hdTest.requests.find(r=>r.op==="airTrackOpen"));
    assert.equal(request.arg.resume,false);assert.equal(request.gesture,true);
    await page.getByRole("button",{name:"Выключить HD-камеру"}).click();
    assert.deepEqual(await stops(page),[{room:"hd-room",id:"control-1"}]);
    await page.close();
  });
  for(const width of [390,1440])await check(`consented reconnect keeps control and cancels original id at ${width}px`,async()=>{
    const page=await fixture({width});await start(page);await waiting(page);
    assert.equal(await page.getByRole("checkbox",{name:/Возвращать камеру/}).isDisabled(),true);
    assert.equal(await page.getByLabel("Устройство камеры").isDisabled(),true);
    await settings(page,{connected:false});
    await page.getByText(/Осталось до 42 с/).waitFor();
    assert.equal((await stops(page)).length,0);
    assert.equal(await openCount(page),1);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    if(process.env.ALTNET_QA_SCREENSHOTS){
      await mkdir(process.env.ALTNET_QA_SCREENSHOTS,{recursive:true});
      await page.screenshot({path:path.join(process.env.ALTNET_QA_SCREENSHOTS,`hd-camera-wait-${width}.png`),fullPage:true});
    }
    await page.evaluate(()=>window.hdTest.resume());
    await page.getByRole("button",{name:"Выключить HD-камеру"}).waitFor();
    assert.equal(await openCount(page),1);
    await page.getByRole("button",{name:"Выключить HD-камеру"}).click();
    assert.deepEqual(await stops(page),[{room:"hd-room",id:"control-1"}]);
    await page.close();
  });
  await check("cancel during waiting clears authority without a second Open",async()=>{
    const page=await fixture();await start(page);await waiting(page);
    await page.getByRole("button",{name:"Отменить восстановление HD-камеры"}).click();
    await page.getByRole("button",{name:"HD-камера",exact:true}).waitFor();
    assert.deepEqual(await stops(page),[{room:"hd-room",id:"control-1"}]);assert.equal(await openCount(page),1);
    await page.close();
  });
  await check("native restart awaiting peer ACK does not claim that the camera is off",async()=>{
    const page=await fixture();await start(page);await waiting(page);
    await page.evaluate(()=>{
      window.hdTest.resume();
      window.hdTest.snapshot.reconnecting={id:"control-1",remainingMs:23000};
    });
    await page.getByText(/Восстанавливаем HD-видео для прежних участников/).waitFor();
    assert.equal(await page.getByText(/HD-камера выключена/).count(),0);
    assert.equal(await openCount(page),1);
    await page.getByRole("button",{name:"Отменить восстановление HD-камеры"}).click();
    assert.deepEqual(await stops(page),[{room:"hd-room",id:"control-1"}]);await page.close();
  });
  await check("Stop before Open reply immediately cancels pending and late reply is id scoped",async()=>{
    const page=await fixture();await page.evaluate(()=>{window.hdTest.deferOpen=true;window.hdTest.deferStop=true;});
    await start(page);await page.getByRole("button",{name:"Выключить HD-камеру"}).click();
    await page.waitForFunction(()=>window.hdTest.requests.some(r=>r.op==="airTrackStop"));
    assert.deepEqual(await stops(page),[{room:"hd-room",cancelPending:true}]);
    assert.equal(await page.getByRole("button",{name:"HD-камера",exact:true}).isDisabled(),true);
    await page.evaluate(()=>{window.hdTest.deferStop=false;window.hdTest.releaseStop();});
    await page.waitForFunction(()=>!Array.from(document.querySelectorAll("button")).find(b=>b.textContent==="HD-камера").disabled);
    await page.evaluate(()=>{window.hdTest.deferOpen=false;});
    await start(page);
    await page.evaluate(()=>window.hdTest.releaseOpen());
    await page.waitForFunction(()=>window.hdTest.requests.filter(r=>r.op==="airTrackStop").length===2);
    assert.deepEqual(await stops(page),[{room:"hd-room",cancelPending:true},{room:"hd-room",id:"control-1"}]);
    assert.equal(await page.evaluate(()=>window.hdTest.snapshot.controlId),"control-2");
    assert.equal(await openCount(page),2);
    await page.close();
  });
  await check("screen never inherits camera recovery permission",async()=>{
    const page=await fixture();await page.getByRole("checkbox",{name:/Возвращать камеру/}).check();
    await page.getByRole("button",{name:"Показать экран"}).click();
    const request=await page.evaluate(()=>window.hdTest.requests.find(r=>r.op==="airTrackOpen"));
    assert.equal(request.arg.source,"screen");assert.equal(request.arg.resume,false);
    await page.getByRole("button",{name:"Остановить показ экрана"}).click();await page.close();
  });
  for(const change of [{device:"video2"},{resume:false},{room:"another-room"}])await check(`changed ${Object.keys(change)[0]} cancels consent`,async()=>{
    const page=await fixture({tracks:true});await start(page);await waiting(page);
    await settings(page,change);
    await page.waitForFunction(()=>window.hdTest.requests.some(r=>r.op==="airTrackStop"));
    assert.deepEqual(await stops(page),[{room:"hd-room",id:"control-1"}]);
    assert.equal(await openCount(page),1);await page.close();
  });
  for(const event of ["hidden","pagehide"])await check(`${event} cancels pending before reply, visibility does not reopen`,async()=>{
    const page=await fixture();await page.evaluate(()=>{window.hdTest.deferOpen=true;});await start(page);
    await page.evaluate(event=>{
      if(event==="hidden"){
        Object.defineProperty(document,"hidden",{value:true,configurable:true});
        document.dispatchEvent(new Event("visibilitychange"));
      }else window.dispatchEvent(new Event("pagehide"));
    },event);
    await page.waitForFunction(()=>window.hdTest.requests.some(r=>r.op==="airTrackStop"));
    assert.deepEqual(await stops(page),[{room:"hd-room",cancelPending:true}]);
    await page.evaluate(()=>{
      Object.defineProperty(document,"hidden",{value:false,configurable:true});
      document.dispatchEvent(new Event("visibilitychange"));window.hdTest.releaseOpen();
    });
    await page.waitForFunction(()=>window.hdTest.requests.filter(r=>r.op==="airTrackStop").length===2);
    assert.equal(await openCount(page),1);await page.close();
  });
  for(const kind of ["expired","foreign","malformed"])await check(`${kind} native intent does not authorize reopening`,async()=>{
    const page=await fixture();await start(page);await waiting(page);
    await page.evaluate(kind=>{
      if(kind==="expired")window.hdTest.expire();
      if(kind==="foreign")window.hdTest.snapshot.controlId="another-control";
      if(kind==="malformed")window.hdTest.snapshot.reconnecting.remainingMs=90001;
    },kind);
    await page.getByRole("button",{name:"HD-камера",exact:true}).waitFor();
    assert.equal(await openCount(page),1);assert.deepEqual(await stops(page),[{room:"hd-room",id:"control-1"}]);
    await page.close();
  });
  await check("temporary polling failure retains only cancel, never requests another camera",async()=>{
    const page=await fixture();await start(page);await waiting(page);await page.evaluate(()=>window.hdTest.pollError=true);
    await page.getByText(/Проверяем состояние HD-камеры/).waitFor();
    assert.equal((await stops(page)).length,0);assert.equal(await openCount(page),1);
    await page.getByRole("button",{name:"Отменить восстановление HD-камеры"}).click();
    assert.deepEqual(await stops(page),[{room:"hd-room",id:"control-1"}]);await page.close();
  });
  console.log(`${checks} HD camera resume UI/core checks passed.`);
}finally{await browser?.close();await server.close();}
