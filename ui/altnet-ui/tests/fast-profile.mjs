import {controlPlugin} from "./qa-controls.mjs";
import assert from "node:assert/strict";
import {build} from "esbuild";
import {chromium} from "playwright";
import {join} from "node:path";

// Render the real dialog against an isolated native bridge. No user profile or media.
const bundle=await build({stdin:{contents:`
  import {createRoot} from "react-dom/client";
  import Dialog from "./src/components/rtc/ContactAirWindow";
  import "./src/workspaceAppearance.css";
  window.calls=[];
  window.altNetVoice={air:async (op,body)=>{
    window.calls.push(op);
    if(op==="airEnable")return {available:["a","b"]};
    if(op==="airLinkRoute") {
      const arg=JSON.parse(body);
      if(Object.keys(arg).join(",")!=="recommendations")throw Error("unexpected route change");
      window.off=!arg.recommendations;
    }
    const ids=JSON.parse(body).probe??[];
    const n=ids.length;
    return {state:{phase:"idle"},delivery:{},roster:[],links:window.tor?{entryRoute:"tor",entryConnected:true}:
      {recommendations:{enabled:!window.off,accepted:1,pending:2},peers:{ready:true,online:2,total:2,backup:false,shared:true,rtt:14}},
      survey:n?{running:false,checked:1,total:n,up:4200,down:6500,level:window.slow?2:0,
                  rtt:window.slow?490:54,reason:window.slow?"latency":"ok"}:null};
  }};
  createRoot(document.getElementById("app")).render(<Dialog enabled/>);
  `,resolveDir:process.cwd(),loader:"tsx"},plugins:[controlPlugin,{name:"isolated",setup(builder){
    builder.onResolve({filter:/\/(accountService|deviceSyncAuto|deviceSyncPreferences|cinemaSession|panelPolicy)$/},args=>({path:args.path,namespace:"demo"}));
    builder.onLoad({filter:/.*/,namespace:"demo"},()=>({contents:`
      const contacts=[{id:"a",callsign:"Маяк",displayName:"Анна"},{id:"b",callsign:"Север",displayName:"Максим"}];
      const snap={status:"unlocked",profiles:{fast:{contacts}}};
      export const accountService={subscribe:()=>()=>{},getSnapshot:()=>snap,initialize:async()=>{},
        airBook:async()=>({me:{id:"local"},contacts:contacts.map(member=>({member}))}),receiveFastReputation:async()=>{}};
      export const beginOwnSyncCall=()=>true,endOwnSyncCall=()=>{},pumpOwnFastSync=()=>{},autoDeviceSyncEnabled=()=>false,
        onAutoDeviceSyncChange=()=>()=>{},deviceSyncMode=()=>false,useMediaEvent=x=>x;
    `}));
  }}],jsx:"automatic",bundle:true,write:false,outdir:"output",define:{"process.env.NODE_ENV":'"production"'}});
const browser=await chromium.launch(process.env.DESIGN_BROWSER?{executablePath:process.env.DESIGN_BROWSER}:{});
try {
  for(const [width,height,theme] of [[1440,900,"pulse"],[390,844,"folio"],[320,660,"pulse"]]) {
    const page=await browser.newPage({viewport:{width,height}});
    page.setDefaultTimeout(5000);
    page.on("pageerror",error=>console.error(error.message.slice(0,120)));
    await page.route("**/*",route=>route.fulfill({contentType:"text/html",body:`<html data-appearance="${theme}"><style>*{box-sizing:border-box}body{background:var(--an-bg)}button{background:none;color:inherit;font:inherit;border:0}</style><div class="altnet-client-layout" id="app"></div></html>`}));
    await page.goto("http://127.0.0.1/");
    await page.addStyleTag({content:bundle.outputFiles.find(f=>f.path.endsWith(".css")).text});
    await page.addScriptTag({content:bundle.outputFiles.find(f=>f.path.endsWith(".js")).text});
    await page.waitForFunction(()=>window.calls.includes("airPoll"));
    await page.evaluate(()=>window.dispatchEvent(new CustomEvent("altnet-open-contact-air",{detail:"a"})));
    const meter=page.getByRole("region",{name:"Качество соединения"});
    await meter.getByText("Можно начать в HD").waitFor();
    assert.match(await meter.innerText(),/той же подсети/);
    assert.match(await meter.innerText(),/Точки от контактов · 1 · Ждут подтверждения · 2/);
    const dialog=page.getByRole("dialog");
    const fits=()=>dialog.evaluate(d=>d.scrollWidth<=d.clientWidth && d.getBoundingClientRect().width<=innerWidth);
    assert.ok(await fits());
    if(process.env.ALTNET_PREVIEW)await dialog.screenshot({path:join(process.env.ALTNET_PREVIEW,"air-"+width+".png")});
    await meter.getByText(/Точки от контактов/).click();
    const exchange=meter.getByRole("checkbox",{name:"Обмен точками входа"});
    if(process.env.ALTNET_PREVIEW)await dialog.screenshot({path:join(process.env.ALTNET_PREVIEW,"exchange-"+width+".png")});
    await exchange.uncheck();
    await meter.getByText("Обмен точками выключен").waitFor();
    assert.ok(await fits());
    await exchange.check();
    await meter.getByText(/Точки от контактов/).click();
    await page.locator('[data-air-contact="b"]').check();
    await meter.getByText(/1 из 2/).waitFor();
    assert.doesNotMatch(await meter.innerText(),/Можно начать в HD/);
    await page.evaluate(()=>{window.slow=true;});
    await page.locator('[data-air-contact="b"]').uncheck();
    await meter.getByText(/Долгий отклик/).waitFor();
    assert.ok(await fits());
    await page.evaluate(()=>{window.tor=true;});
    await page.getByText(/Вход в Yggdrasil через Tor/).waitFor();
    assert.equal(await meter.count(),0);
    await page.getByRole("button",{name:"Закрыть Эфир"}).click();
    assert.equal(await page.evaluate(()=>window.calls.some(op=>/Camera|Create|TrackOpen/.test(op))),false);
    await page.close();
    console.log("OK",width,theme);
  }
} finally {await browser.close();}
