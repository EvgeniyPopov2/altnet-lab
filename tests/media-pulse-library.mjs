// В памяти только доставка CAR. Индекс, CID, выбор фрагментов, подписки и плеер настоящие.
import {createRequire} from "node:module";
import {resolve,join} from "node:path";
import {readFileSync,readdirSync,writeFileSync} from "node:fs";
import assert from "node:assert/strict";
import {rawFixture} from "./raw-fixture.mjs";
const root=resolve("ui/altnet-ui"),out=resolve(process.argv[2]);
const require=createRequire(join(root,"package.json"));
const {chromium,firefox}=require("playwright");
const {build}=require("esbuild");
const fixture=`
import {createRoot} from "react-dom/client";
import {AccountService,accountService} from "./src/core/identity/accountService";
import {videoSelection} from "./src/core/sites/movieShelf";
import {makeMovie} from "./src/core/sites/movieLibrary";
import {verifyFilmLink,volumeBlocks} from "./src/core/sites/film";
import VideoHub from "./src/screens/VideoHub";
import Travel from "./src/screens/Travel";
window.run=async bodies=>{
  window.packs=[];
  window.BroadcastChannel=undefined;
  const store=new Map(),items=[],ids=[];
  for(const [i,src] of bodies.entries()){
    const data=Uint8Array.from(atob(src),c=>c.charCodeAt(0));
    const file=new File([data],"test.webm",{type:i>=2?"video/webm":"audio/webm"});
    const plan=await makeMovie(["Полярный свет","Тёплый ветер","Горизонт","Большая экспедиция","Ночной поезд"][i],[file],()=>{},new AbortController().signal);
    store.set(plan.root,plan.car.buffer.slice(plan.car.byteOffset,plan.car.byteOffset+plan.car.byteLength));
    for(const [key,read] of plan.parts){
      const car=await read();
      store.set(key,car.buffer.slice(car.byteOffset,car.byteOffset+car.byteLength));
    }
    if(i!==1&&i!==4){
      const album={cid:plan.root,files:{}};
      window.packs.push(album);
      if(i===2)window.cinemaPack=album;
      for(const key of [plan.root,...plan.parts.keys()]){
        let s="";
        for(const byte of new Uint8Array(store.get(key)))s+=String.fromCharCode(byte);
        album.files[key]=btoa(s);
      }
    }
    ids.push(plan.root);
    items.push(videoSelection({cid:plan.root,title:plan.title,kind:i===3?"film":plan.tracks[0].height?"short":"music"},"altdev"));
  }
  window.reads=[];
  window.fixtureRecords={linuxSites:true,batch:async (bucket,[{cid,volume,proof,select}])=>{
    if(bucket!=="site-transport")throw Error(bucket);
    const bytes=store.get(volume??cid);
    if(!bytes)throw Error("Not found");
    window.reads.push({cid,volume,select});
    if(volume){
      await verifyFilmLink(new Uint8Array(proof),cid,volume);
      await volumeBlocks(new Uint8Array(bytes),volume,select);
    }
    return [bytes];
  }};
  function client(){
    let account=null;
    return new AccountService({read:async()=>structuredClone(account),write:async(revision,next,signal)=>{
      signal.throwIfAborted();if(revision!==(account?.revision??0))throw Error();account=structuredClone(next);
    }},undefined,()=>"fast");
  }
  const a=client(),b=client(),password=crypto.randomUUID();
  const opts={name:"Профиль",callsign:"T",fastName:"Орбита",fastCallsign:"Север",password,deviceName:"Стенд"};
  await a.register(opts);await b.register(opts);
  if(items.length===5)await a.rename("fast",{name:"Орбита",callsign:"Север",showcase:{glyph:"wave",palette:"frost",bio:"Тест",items:items.splice(3)}});
  await b.rename("fast",{name:"Полюс",callsign:"Зенит",showcase:{glyph:"wave",palette:"frost",bio:"Тест",items}});
  const id=b.getSnapshot().profiles.fast.id;
  await a.trustContact("fast",await b.exportCard("fast"),id);
  await a.movieShelf("fast",a.getSnapshot().profiles.fast.id,{op:"follow",id,value:true});
  for(const k of ["getSnapshot","movieShelf","subscribe","discovery","publicationRatings","getReputationSummary","setReputation"])accountService[k]=a[k].bind(a);
  document.documentElement.dataset.appearance="pulse";
  const mount=createRoot(document.querySelector("main"));
  window.lock=()=>a.lock();
  const hub={profile:"fast",ready:true,owner:a.getSnapshot().profiles.fast,channels:{},rows:[]};
  const travel=media=><Travel hub={hub} media={media} video={()=>window.surface(true)} open={()=>{}} profile={()=>{}}/>;
  window.surface=(visible,explore=false)=>mount.render(<VideoHub visible={visible} travel={explore?travel:undefined} servers={[]} initialTag="" initialTab="Музыка" profile="fast" back={()=>{}} openProfile={()=>{}}/>);
  window.surface(false,true);
  return ids;
};`;
const js=await build({stdin:{contents:fixture,loader:"tsx",resolveDir:root},platform:"browser",bundle:true,jsx:"automatic",
 // В медиатесте не загружаем стикеры чата, доступные через Vite.
 write:false,banner:{js:"const fixtureGlob=()=>({});"},define:{"import.meta.glob":"fixtureGlob","process.env.NODE_ENV":'"production"'},loader:{".css":"empty",".gif":"dataurl",".bin":"dataurl",".wasm":"dataurl"},plugins:[rawFixture,{
 name:"test-only",setup(b){
 b.onResolve({filter:/nativeWorkspaceRecords$/},args=>({path:args.path,namespace:"test"}));
 b.onLoad({filter:/.*/,namespace:"test"},()=>({contents:"export function workspaceRecords(){return window.fixtureRecords}"}));
 }}]});
const assets=join(out,"dist","assets");
const css=readdirSync(assets).filter(n=>n.endsWith(".css")).map(n=>readFileSync(join(assets,n),"utf8")).join("\n");
const bodies=["media-fixture3/public-mp3-0.webm","media-fixture1/public-flac-0.webm","media-fixture1/public-mkv-2160.webm"].map(n=>readFileSync(join(out,n)).toString("base64"));
if(process.argv.includes("--long"))bodies[2]=readFileSync(join(out,"long-test.webm")).toString("base64");
if(process.argv.includes("--travel"))bodies.push(readFileSync(join(out,"feature.webm")).toString("base64"),bodies[2]);
const report=[];
for(const engine of [chromium,firefox]){
 const browser=await engine.launch({headless:true});
 const page=await browser.newPage({viewport:{width:1024,height:900}});
 try{
  page.setDefaultTimeout(16000);
  page.on("pageerror",e=>console.error(e.message));
  await page.route("**/*",route=>route.request().url()==="https://video.test/"?
    route.fulfill({contentType:"text/html",body:'<!doctype html><html><body class="altnet-client-layout"><main style="width:94%;margin:12px auto"></main></body></html>'}):route.abort());
  await page.goto("https://video.test/");
  await page.addStyleTag({content:css});
  await page.addScriptTag({content:js.outputFiles[0].text});
  const ids=await page.evaluate(b=>window.run(b),bodies);
  if(engine===chromium)writeFileSync(join(out,"screening.json"),JSON.stringify(await page.evaluate(()=>window.cinemaPack)));
  if(engine===chromium&&bodies.length===5)writeFileSync(join(out,"travel-media.json"),JSON.stringify(await page.evaluate(()=>window.packs)));
  await page.locator("[data-tr-feature]").waitFor();
  await page.locator("[data-tr-tab=music]").click();
  await page.locator("[data-tr-all]").waitFor();
  assert.equal(await page.locator("[data-tr-play]").count(),2);
  assert.equal(await page.evaluate(()=>window.reads.length),0);
  await page.locator("[data-tr-all]").click();
  const inner=page.frameLocator("iframe"), video=inner.locator("video");
  const ready=async()=>{
    await inner.locator('video[src^="blob:"]').waitFor();
    await video.evaluate(async el=>{el.muted=true;await el.play()});
    for(let i=0;i<100;i++){
      if(await video.evaluate(v=>v.currentTime>.25&&v.readyState>=2))return;
      await page.waitForTimeout(100);
    }
    throw Error("Нет воспроизведения");
  };
  await ready();
  const start=await video.evaluate(v=>{v.dataset.first="yes";return v.currentTime});
  await page.getByLabel("Свернуть плеер").click();
  await page.evaluate(()=>window.surface(false));
  await page.waitForTimeout(700);
  assert(await video.evaluate((v,t)=>v.currentTime>t+.2&&v.dataset.first==="yes",start));
  await page.locator('.deck-main[aria-label="Пауза"]').click();
  await page.locator('.deck-main[aria-label="Воспроизвести"]').waitFor();
  assert(await video.evaluate(v=>v.paused));
  await page.locator(".deck-main").click();
  await page.locator('.deck-main[aria-label="Пауза"]').waitFor();
  await video.evaluate(v=>{v.currentTime=17.3});
  await page.locator('[data-video-player="'+ids[1]+'"]').waitFor();
  await ready();
  await page.locator('[data-media-mode="mini"]').waitFor();
  await page.evaluate(()=>window.surface(true));
  await page.setViewportSize({width:390,height:844});
  await page.waitForTimeout(300);
  if(engine===chromium)await page.screenshot({path:join(out,"mini-mobile.png")});
  await page.getByLabel("Развернуть плеер").click();
  await page.locator('[data-media-mode="expanded"]').waitFor();
  assert(await video.evaluate(v=>!v.paused));
  await page.locator("[data-video-close]").click();
  await page.setViewportSize({width:1200,height:800});
  await page.evaluate(()=>window.surface(false,true));
  if(bodies.length===5){
    await page.locator("[data-tr-tab=music]").click();
    await page.getByRole("button",{name:"Включить радио"}).click();
    await ready();
    await page.getByText("ALT / РАДИО",{exact:true}).last().waitFor();
    const first=await page.locator("[data-video-player]").getAttribute("data-video-player");
    assert([ids[0],ids[1]].includes(first));
    const second=ids[0]===first?ids[1]:ids[0];
    await page.locator('.deck-buttons [aria-label="Дальше"]').click();
    await page.locator('[data-video-player="'+second+'"]').waitFor();await ready();
    await video.evaluate(v=>{v.currentTime=v.duration-.4;});
    await page.locator('[data-video-player="'+first+'"]').waitFor();await ready();
    await page.locator("[data-video-close]").click();
    await page.evaluate(()=>window.surface(false,true));
    await page.locator("[data-tr-tab=film]").click();
    await page.locator("[data-tr-play]").click();
    await ready();
    assert(await video.evaluate(v=>v.videoHeight===720&&v.duration>90));
    await video.evaluate(v=>{v.currentTime=47;});
    await video.evaluate(async v=>{if(v.seeking)await new Promise(r=>v.onseeked=r)});
    assert(await video.evaluate(v=>v.currentTime>=47&&!v.paused));
    await page.locator("[data-video-close]").click();
    await page.evaluate(()=>window.surface(false,true));
  }
  await page.locator("[data-tr-tab=short]").click();
  await page.locator("[data-tr-play]").first().click();
  await ready();
  assert.equal(await video.evaluate(v=>v.videoHeight),2160);
  if(bodies.length===5){
    const gesture=page.locator(".ds-gesture");
    const now=()=>page.locator("[data-video-player]").getAttribute("data-video-player");
    const current=await now();
    const other=ids[2]===current?ids[4]:ids[2];
    await gesture.waitFor();
    if(engine===chromium)await page.screenshot({path:join(out,"playing-reel.png")});
    await gesture.dispatchEvent("wheel",{deltaY:125});
    await page.locator('[data-video-player="'+other+'"]').waitFor();
    await ready();
    await page.keyboard.press("ArrowUp");
    await page.locator('[data-video-player="'+current+'"]').waitFor();
    await ready();
    await page.setViewportSize({width:390,height:844});
    const area=await gesture.boundingBox();
    assert(area&&area.height>140&&area.width<390);
    if(engine===chromium)await page.screenshot({path:join(out,"playing-reel-mobile.png")});
    const x=area.x+area.width/2,y=area.y+area.height/2;
    await page.mouse.move(x,y+60);
    await page.mouse.down();
    await page.mouse.move(x,y-60,{steps:8});
    await page.mouse.up();
    await page.locator('[data-video-player="'+other+'"]').waitFor();
    await ready();
    await page.setViewportSize({width:1200,height:800});
  }
  const reads=await page.evaluate(()=>window.reads);
  assert(ids.every(cid=>reads.some(r=>r.cid===cid&&r.volume)));
  await page.getByLabel("Свернуть плеер").click();
  await page.locator('[data-media-mode="mini"]').waitFor();
  await page.waitForTimeout(330);
  if(engine===chromium)await page.screenshot({path:join(out,"mini-video.png")});
  await page.evaluate(()=>window.lock());
  await page.locator("iframe").waitFor({state:"detached"});
  report.push({engine:engine.name(),travel:true,radio:bodies.length===5,reels:bodies.length===5,filmSeek:bodies.length===5,noPreload:true,lock:true,background:true,mini:true,verified:ids.length,requests:reads.length,queue:true,height:2160});
  console.log(report.at(-1));
 }catch(e){
  console.log(await page.evaluate(()=>[window.reads,document.querySelector('[role="alert"]')?.textContent]));
  throw e;
 }finally{await browser.close();}
}
writeFileSync(join(out,"public-play.json"),JSON.stringify(report,null,2));
