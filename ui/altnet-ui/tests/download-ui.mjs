import {controlPlugin} from "./qa-controls.mjs";
// Реальный диалог и очередь, изолированный журнал и локальный источник блоков.
import {build} from "esbuild";
import {join} from "node:path";
import {readFile} from "node:fs/promises";
import {chromium,firefox} from "playwright";
import assert from "node:assert/strict";
const bundle=await build({stdin:{contents:`
import {createRoot} from "react-dom/client";
import {DownloadButton,DownloadScope} from "./src/components/DownloadCenter";
import {createSitePackage,SITE_CHUNK_BYTES} from "./src/core/sites/ipfsSitePackage";
import {CarReader,CarWriter} from "@ipld/car";
import {CID} from "multiformats/cid";
(async()=>{
 const items=[];
 for(const [i,title] of ["Орбита · Северное сияние","Путеводитель по Алтаю"].entries()){
   const {root}=await createSitePackage(title,[{path:"index.html",title,html:"x"}]);
   items.push({root,title,stage:i?"a".repeat(32):undefined,done:i?0:32*1024**2,total:i?0:96*1024**2,present:i?0:4,count:i?0:12,paused:i===1});
 }
 const site=await createSitePackage("Атлас ночного неба",[{path:"index.html",title:"Атлас",
   html:"abcdefgh".split("").map(k=>k.repeat(SITE_CHUNK_BYTES)).join("")}]);
 const reader=await CarReader.fromBytes(site.car);
 const head=await reader.get(CID.parse(site.root));
 let sample;
 for await(const block of reader.blocks())if(!block.cid.equals(head.cid)){sample=block;break;}
 async function fragment(block){
   const {writer,out}=CarWriter.create([head.cid]);
   const data=new Response(new ReadableStream({async start(c){
     for await(const part of out)c.enqueue(part);
     c.close();
   }})).arrayBuffer();
   await writer.put(head);
   await writer.put(block);
   await writer.close();
   return data;
 }
 window.site=site.root;
 const state={items,ticket:1,profile:window.profile,paused:true,limit:0,
   budget:{month:"2026-12",limitMiB:5120,received:1650*1024**2,sent:765*1024**2,mode:"auto",blocked:false,serial:1}};
 window.metrics=value=>{state.resources={ram:3890,available:1160,temp:67.5,cores:4,weak:true,...value};};
 window.changeSession=()=>{
   state.ticket++;
   state.limit=128;
   window.dispatchEvent(new Event("altnet-downloads-ready"));
 };
 let ticks=0,received=0,sent=0;
 window.mock=window.altNetRecords={linuxSites:true,async batch(bucket,[{op,key,value,select}]){
   if(bucket===(window.profile==="anon"?"tor-replica-settings":"replica-settings")&&op==="status")
     return [{quota:4*1024**3,reserve:2*1024**3,free:35*1024**3,used:768*1024**2,items:[],
       additional:3328*1024**2,contacts:{},online:true}];
   if(op==="traffic"){
     if(value.ticket!==state.ticket)throw Error();
     ticks++;
     received+=Math.round((450+Math.sin(ticks*.39)*270+Math.cos(ticks*.98)*110)*1024);
     sent+=Math.round((130+Math.sin(ticks*.24)*75+Math.cos(ticks*.77)*30)*1024);
     return [{...state,call:false,incoming:received,outgoing:sent}];
   }
   if(op==="budget"){
     if(value.ticket!==state.ticket)throw Error();
     const b={...state.budget,...value.budget};
     b.blocked=!!b.limitMiB&&b.sent+b.received>=b.limitMiB*1024**2;
     b.serial++;
     state.budget=b;
   }
   if(op==="schedule"){
     if(value.ticket!==state.ticket)throw Error();
     state.schedule=value.schedule;
   }
   if(bucket==="site-transport"){
     if(select==="start")return [await fragment(sample)];
     await new Promise(resolve=>setTimeout(resolve,900));
     return [await fragment(await reader.get(CID.parse(select[0])))];
   }
   if(bucket==="altnet-ipfs-site-cache")return [];
   if(bucket!=="media-storage")throw Error();
   const idx=items.findIndex(i=>i.root===key);
   if(op==="forget")items.splice(idx,1);
   if(op==="control"){
     if(value.ticket!==state.ticket)throw Error();
     const {action,limit}=value;
     if(action==="limit")state.limit=limit;
     if(action==="pause-all"||action==="run-all")state.paused=action==="pause-all";
     if(action==="first")items.unshift(...items.splice(idx,1));
     if(action==="run"||action==="pause")items[idx].paused=action==="pause";
     if(action==="site")items.push({...items[0],root:key,done:0,total:0,count:0,present:0,title:"Сайт для чтения",stage:"b".repeat(32)});
   }
   return [structuredClone(state)];
 }};
 createRoot(document.querySelector("main")).render(<DownloadScope profile={window.profile} owner="test"><DownloadButton/></DownloadScope>);
})();
`,resolveDir:process.cwd(),loader:"tsx"},jsx:"automatic",bundle:true,platform:"browser",write:false,
plugins:[controlPlugin,{name:"isolated",setup(ctx){
 ctx.onLoad({filter:/nativeWorkspaceRecords\.ts$/},()=>({contents:"export const workspaceRecords=()=>window.mock;"}));
 ctx.onLoad({filter:/.*/},async a=>a.suffix==="?raw"?{loader:"text",contents:await readFile(a.path,"utf8")}:undefined);
}}],outdir:"test",define:{"process.env.NODE_ENV":'"production"'}});
const css=await readFile("src/workspaceAppearance.css","utf8");
for(const engine of [firefox,chromium]){
 const browser=await engine.launch(engine===chromium?{executablePath:process.env.DESIGN_BROWSER}:{});
 try{
  for(const [width,appearance,profile] of [[360,"pulse","anon"],[1280,"folio","fast"]]){
   const page=await browser.newPage({viewport:{width,height:820},locale:"ru-RU",reducedMotion:"reduce"});
   page.setDefaultTimeout(4500);
   const errors=[];
   page.on("pageerror",e=>errors.push(e.message));
   await page.route("**/*",route=>route.request().url()==="http://127.0.0.1/"?route.fulfill({
     contentType:"text/html",body:'<!doctype html><meta charset=utf-8><html data-appearance="'+appearance+'"><style>'+css+
       'body{background:var(--an-bg)}button{background:none;border:none}*{box-sizing:border-box}</style><main></main></html>'
    }):(errors.push("network"),route.abort()));
   await page.clock.install({time:new Date("2026-12-16T12:00Z")});
   await page.goto("http://127.0.0.1/");
   await page.evaluate(value=>{window.profile=value;},profile);
   await page.addStyleTag({content:bundle.outputFiles.find(f=>f.path.endsWith(".css")).text});
   await page.addScriptTag({content:bundle.outputFiles.find(f=>f.path.endsWith(".js")).text});
   const click=selector=>page.locator(selector).click();
   await click("[data-download-center]");
   await page.waitForSelector("[data-queue-job]");
   await page.evaluate(()=>window.changeSession());
   await page.waitForFunction(()=>document.querySelector("[data-queue-limit]")?.value==="128");
   await page.selectOption("[data-queue-limit]","1024");
   await click("[data-queue-apply]");
   await page.waitForSelector("[data-queue-apply]",{state:"detached"});
   const dialog=page.locator(".an-downloads");
   // Изолированный источник счётчиков. Воспроизводим минуту выборок, пока очередь на паузе.
   await page.clock.runFor(61000);
   await page.waitForSelector(".nc-plot path.nc-in[d*='L']",{state:"attached"});
   await page.waitForSelector(".nc-plot path.nc-out[d*='L']",{state:"attached"});
   const shot=async label=>{
     await dialog.evaluate(el=>el.scrollTop=0);
     assert.ok(await dialog.evaluate(el=>el.clientWidth>=el.scrollWidth&&el.getBoundingClientRect().right<=innerWidth));
     if(process.env.ALTNET_SHOTS)await dialog.screenshot({path:join(process.env.ALTNET_SHOTS,label+"-"+engine.name()+"-"+width+".png")});
   };
   await page.evaluate(()=>{
     window.metrics({cpu:91,battery:19,draining:true,free:2432,link:"stable",flags:["cpu","battery"],limit:256,hold:false,full:false});
   });
   await page.clock.runFor(1200);
   await page.waitForSelector("[data-resource-mode=eco]");
   await click("[data-resource-mode] summary");
   assert.equal(await page.locator("[data-resource-limit]").getAttribute("data-resource-limit"),"256");
   assert.match(await page.locator("[data-memory]").innerText(),/ГиБ/);
   assert.match(await page.locator("[data-temperature]").innerText(),/67[.,]5/);
   await shot("resources");
   await click("[data-eco-mode=normal]");
   await page.waitForSelector("[data-eco-mode=normal][aria-pressed=true]");
   await click("[data-eco-mode=auto]");
   await page.evaluate(()=>window.metrics({cpu:23,battery:null,draining:null,free:40,link:"slow",flags:["disk","link"],limit:256,hold:false,full:true}));
   await page.clock.runFor(1200);
   await page.waitForSelector("[data-resource-mode=pause]");
   await page.getByText("мало места · медленная связь").waitFor();
   await page.evaluate(()=>window.metrics({cpu:27,battery:null,draining:null,free:17000,link:"stable",flags:[],limit:0,hold:false,full:false}));
   await page.clock.runFor(1200);
   await page.waitForSelector("[data-resource-mode=normal]");
   assert.equal(await page.locator("[data-resource-limit]").getAttribute("data-resource-limit"),"1024");
   await click("[data-resource-mode] summary");
   await click(".nc-budget summary");
   await shot("month");
   await page.fill("[data-month-limit]","-2");
   assert.equal(await page.locator("[data-month-save]").isDisabled(),true);
   await page.fill("[data-month-limit]","2000");
   await click("[data-month-save]");
   await page.waitForSelector("[data-month-blocked=true]");
   await page.fill("[data-month-limit]","0");
   await click("[data-month-save]");
   await page.waitForSelector("[data-month-blocked=false]");
   await click(".nc-budget summary");
   await click("[data-net-tab=storage]");
   await page.waitForSelector("[data-network-storage="+profile+"] "+(profile==="fast"?"[data-fast-contacts]":"[data-copy-quota]"));
   await click("[data-net-share]");
   await page.waitForSelector("[data-net-share][aria-pressed=true]");
   await shot("storage");
   await click("[data-net-tab=hours]");
   await click("[data-net-enabled]");
   await page.fill("[data-net-time=start]","22:15");
   await page.fill("[data-net-time=end]","06:30");
   const weekday=await page.evaluate(()=>(new Date().getUTCDay()+6)%7);
   for(const i of [weekday,(weekday+6)%7])await click(".nc-days button:nth-child("+(i+1)+")");
   await click("[data-net-save]");
   await page.waitForSelector("[data-net-mode=outside]");
   await shot("hours");
   await click("[data-net-enabled]");
   await click("[data-net-save]");
   await page.waitForSelector("[data-net-mode=open]");
   assert.equal(await page.locator("[data-net-share]").getAttribute("aria-pressed"),"true");
   await click("[data-net-share]");
   await page.waitForSelector("[data-net-share][aria-pressed=false]");
   await click("[data-net-tab=downloads]");
   assert.ok(await dialog.evaluate(el=>el.clientWidth>=el.scrollWidth&&el.getBoundingClientRect().right<=innerWidth));
   if(process.env.ALTNET_SHOTS)await dialog.screenshot({path:join(process.env.ALTNET_SHOTS,"queue-"+engine.name()+"-"+width+".png")});
   await click("[data-queue-first]");
   const first=page.locator("[data-queue-job]").first();
   assert.match(await first.textContent(),/Алтаю/);
   await first.locator("[data-queue-toggle]").click();
   assert.equal(await first.locator("[data-queue-toggle]").innerText(),"Оставить на паузе");
   await first.locator("[data-queue-remove]").click();
   await click(".an-transfer-add summary");
   await page.fill("[data-queue-address]","https://example.invalid/");
   await click("[data-queue-site]");
   await page.getByText(/Проверьте ссылку/).waitFor();
   await page.fill("[data-queue-address]","ipfs://"+await page.evaluate(()=>window.site));
   await click("[data-queue-site]");
   await page.getByText("Добавлено в очередь").waitFor();
   await click("[aria-label='Закрыть загрузки']");
   await click("[data-download-center]");
   assert.equal(await page.inputValue("[data-queue-limit]"),"1024");
   assert.equal(await page.locator("[data-queue-job]").count(),2);
   await click("[data-queue-all]");
   await page.waitForSelector("[data-queue-state=waiting]");
   await page.waitForSelector('[data-queue-state=running][data-queue-present="2"]');
   const rate=Number(await page.locator("[data-queue-state=running]").getAttribute("data-queue-speed"));
   assert.ok(rate>0 && rate<=1024**2);
   await page.getByText("Атлас ночного неба").waitFor();
   if(process.env.ALTNET_SHOTS)await dialog.screenshot({path:join(process.env.ALTNET_SHOTS,"active-"+engine.name()+"-"+width+".png")});
   await click("[data-queue-all]");
   await page.keyboard.press("Escape");
   await dialog.waitFor({state:"hidden"});
   assert.deepEqual(errors,[]);
   console.log(engine.name(),width,appearance,"OK");
   await page.close();
  }
 }finally{await browser.close();}
}
