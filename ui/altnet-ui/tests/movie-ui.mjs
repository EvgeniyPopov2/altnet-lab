import {controlPlugin} from "./qa-controls.mjs";
// Рендер настоящий. Ответы двух хранителей и задержка сети воспроизводятся в памяти.
import {build} from "esbuild";
import {execFileSync} from "node:child_process";
import {join} from "node:path";
import {readFile} from "node:fs/promises";
import {chromium,firefox} from "playwright";
import assert from "node:assert/strict";
const builder=process.argv.includes("--builder");
const autoHD=process.argv.includes("--auto-hd");
const encoded=process.env.ALTNET_TEST_WEBM_DIR;
const cold=process.argv.includes("--start-guard");
if(cold)assert(autoHD&&encoded);

const files=encoded?await Promise.all([360,720,1080].map(async h=>({
  name:h+".webm",mimeType:"video/webm",buffer:await readFile(join(encoded,h+".webm")),
}))):JSON.parse(execFileSync(process.execPath,["tests/movie-fixture.mjs","--buffer",...(autoHD?["--auto-hd"]:[])],{maxBuffer:(autoHD?84:12)*1024**2})).map((s,i)=>({
  name:i+".webm",mimeType:"video/webm",buffer:Buffer.from(s,"base64"),
}));
const bundle=await build({stdin:{contents:`
import {createRoot} from "react-dom/client";
import {createRef} from "react";
import MovieLibrary from "./src/components/MovieLibrary";
import LocalSiteFrame from "./src/components/LocalSiteFrame";
import {createSitePackage,openSitePage,filmIndex} from "./src/core/sites/ipfsSitePackage";
import {bindLibraryVideo} from "./src/core/sites/builderFilm";
import {adaptFromSiteBuilderDoc,exportSingleHtml} from "./src/builder/exporter";
import {verifyFilmLink,volumeBlocks} from "./src/core/sites/film";
const store=new Map();
let info,partial;
window.transferReads=[];
window.mock={async batch(bucket,[{op,key,value,cid,volume,proof}]){
  if(bucket==="site-transport") {
    if(volume){
      await verifyFilmLink(new Uint8Array(proof),cid,volume);
      if(partial && volume===partial.parts[1]){
        if(!partial.stored)throw Error("saved first part missing");
        throw Error("simulated network loss after first volume");
      }
      window.transferReads.push(volume);
    }
    return [store.get(volume??cid)];
  }
  if(bucket==="altnet-ipfs-site-cache" && op==="put" && key==="profile:anon:"+[...store.keys()].at(-1)){
    await filmIndex(new Uint8Array(value),key.split(":").at(-1));
    window.cachedIndex=value;
    return [true];
  }
  if(bucket==="altnet-ipfs-site-cache" && op==="read" && key==="profile:anon:"+[...store.keys()].at(-1)){
    return [window.cachedIndex];
  }
  if(bucket!=="media-storage")throw Error("unexpected access");
  if(op==="pending")return [partial?[{root:partial.key,total:partial.parts.length,present:1,remote:true}]:[]];
  if(op==="forget"&&partial?.key===key&&partial.stored){
    window.savedPart=store.has(partial.parts[0]);partial=null;return [true];
  }
  if(op==="resume"){
    if(!partial?.stored||key!==partial.key)throw Error();
    const result={index:partial.index,missing:partial.parts.slice(1)};
    partial=null;
    return [result];
  }
  if(op==="plan"){
    info=await filmIndex(new Uint8Array(value.index),key);
    const parts=[...new Set(info.tracks.flatMap(t=>t.parts.map(c=>c.toString())))];
    if(value.remote){
      partial={key,parts,index:value.index,stored:false};
    }
    return [{missing:parts}];
  }
  if(op==="store"){
    if(partial && key===partial.parts[0])partial.stored=true;
    store.set(key,value);
    return [true];
  }
  if(op!=="cancel") throw Error("not allowed");
}};
const app=createRoot(document.querySelector("main"));
app.render(<MovieLibrary profile="anon" available={1024**3} refresh={()=>{}}/>);
window.playMovie=async ([cid,builder])=>{
  let car=store.get(cid);
  if(builder){
    const model=adaptFromSiteBuilderDoc({title:"Медиатека",blocks:[{type:"video",src:"ipfs://"+cid}]});
    const blob=await exportSingleHtml(model,{bundleAssets:true,restrictExternalMedia:true,deterministic:true});
    const {html,tracks}=await bindLibraryVideo(await blob.text(),"anon");
    if(!tracks)throw Error("missing player");
    const page=await createSitePackage("Медиатека",[{path:"index.html",title:"Мой ролик",html}],new Map([["index.html",tracks]]));
    cid=page.root;
    car=page.car;
  }
  const site=await openSitePage(cid,"index.html",async(ids,ctx)=>{
    if(!ctx)return new Uint8Array(car);
    if(!Array.isArray(ids)||ids.length>2)throw Error("Превышен размер запроса нативного клиента");
    await verifyFilmLink(new Uint8Array(ctx.proof),cid,ctx.volume);
    (window.videoReads??=[]).push(ids.map(id=>info.tracks[0].chunks.findIndex(c=>String(c)===id)));
    const bytes=new Uint8Array(store.get(ctx.volume));
    await volumeBlocks(bytes,ctx.volume,ids);
    if(window.guard){
      // При 256 КиБ/с первая пара занимает две секунды. Первый переход
      // на HD требует отдельного открытия и чтения на позиции просмотра.
      if(window.videoReads.length===1)await new Promise(r=>setTimeout(r,2000));
      if(!window.upgrade && info.tracks[1].parts.some(p=>p.toString()===ctx.volume)){
        window.upgrade=window.reserve;
        await new Promise(r=>setTimeout(r,4500));
      }
    }
    if(window.slow && info.tracks.at(-1).parts.some(p=>p.toString()===ctx.volume)){
      const delay=window.slow,started=performance.now();
      window.slow=0;
      await new Promise(r=>setTimeout(r,delay));
      window.didSlow=performance.now()-started>=delay-10;
    }
    return bytes;
  });
  document.querySelector("main").style.maxWidth="none";
  app.render(<LocalSiteFrame frameRef={createRef()} title="Просмотр" html={site.pages[0].html} paths={["index.html"]} fragment=""
    loadMedia={site.loadMedia} assetCount={site.assetCount}/>);
};
`,resolveDir:process.cwd(),loader:"tsx"},jsx:"automatic",bundle:true,platform:"browser",write:false,
plugins:[controlPlugin,{name:"isolated",setup(ctx){
  ctx.onLoad({filter:/nativeWorkspaceRecords\.ts$/},()=>({contents:"export const workspaceRecords=()=>window.mock;"}));
  ctx.onLoad({filter:/.*/},async a=>a.suffix==="?raw"?{loader:"text",contents:await readFile(a.path,"utf8")}:undefined);
}}],outdir:"test",define:{"process.env.NODE_ENV":'"production"'}});
const css=await readFile("./src/components/torCopies.css","utf8");
for(const engine of [firefox,chromium]){
 const browser=await engine.launch(engine===chromium?{executablePath:process.env.DESIGN_BROWSER}:{});
 try{
  const width=(engine===firefox)!==builder?360:1280;
  const page=await browser.newPage({viewport:{width,height:780},locale:"ru-RU"});
  const errors=[];
  page.on("pageerror",e=>errors.push(e.message));
  await page.route("**/*",route=>{
    if(route.request().url()==="http://127.0.0.1/")return route.fulfill({contentType:"text/html",body:
      '<!doctype html><meta charset=utf-8><style>body{background:#171c21;color:#eee}main{max-width:440px;margin:auto}iframe{width:100%;height:calc(100vh - 20px);border:0}'+css+'</style><main class="tor-copies"></main>'});
    errors.push("network");return route.abort();
  });
  await page.goto("http://127.0.0.1/");
  await page.addScriptTag({content:bundle.outputFiles[0].text});
  await page.locator("summary").click();
  await page.locator("[data-film-title]").fill("Северная обсерватория");
  await page.locator("[data-film-files]").setInputFiles(files[0]);
  const encoding=page.locator("[data-film-encoding]");
  assert.equal(await encoding.inputValue(),"auto");
  assert(await page.evaluate(()=>document.body.scrollWidth<=innerWidth));
  if(process.env.ALTNET_SHOTS && !builder)
    await page.screenshot({path:join(process.env.ALTNET_SHOTS,"encode-"+width+".png")});
  for(const mode of ["720","360","source"]){
    await encoding.selectOption(mode);
    assert.equal(await encoding.inputValue(),mode);
  }
  assert(await page.getByText(/Удалим теги, главы и дополнительные дорожки/).isVisible());
  await page.locator("[data-film-files]").setInputFiles(files);
  assert.equal(await encoding.count(),0);
  assert(await page.getByText(/Очистим каждую версию/).isVisible());
  await page.locator("[data-film-prepare]").click();
  const address=await page.locator("[data-film-root]").innerText({timeout:8000});
  assert.equal(address.length,66);
  assert(await page.evaluate(()=>document.body.scrollWidth<=innerWidth));
  const shot=async n=>{if(process.env.ALTNET_SHOTS)await page.screenshot({path:join(process.env.ALTNET_SHOTS,(builder?"builder-":"")+n+"-"+width+".png")});};
  await shot("library");
  await page.locator("[data-film-store]").click();
  await page.locator("[data-film-result=saved]").waitFor({timeout:8000});
  // Подтверждение закрепления и запись проверенного индекса в кэш асинхронны.
  await page.waitForFunction(()=>window.cachedIndex?.byteLength>0,undefined,{timeout:8000});
  await page.evaluate(()=>Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{window.qaClipboard=text;}}}));
  await page.getByRole("button",{name:"Скопировать ссылку"}).click();
  await page.getByText("Ссылка скопирована.").waitFor();
  assert.equal(await page.evaluate(()=>window.qaClipboard),address);
  await page.getByText("Хранить по ссылке").click();
  await page.locator("[data-film-address]").waitFor();
  await page.getByRole("button",{name:"Мой ролик"}).click();
  await page.locator("[data-film-title]").waitFor();
  await page.getByText("Хранить по ссылке").click();
  await page.locator("[data-film-address]").fill(address);
  await page.locator("[data-film-prepare]").click();
  await page.locator("[data-film-store]").click({timeout:7000});
  await page.locator("[data-film-resume]").waitFor({timeout:5000});
  assert.equal(await page.locator("[data-film-pending]").getAttribute("data-film-pending"),address.slice(7));
  assert(await page.evaluate(()=>document.body.scrollWidth<=innerWidth));
  assert.match(await page.getByRole("alert").innerText(),/хранитель/);
  const completed=await page.evaluate(()=>window.transferReads);
  assert.equal(completed.length,1);
  await shot("pending");
  await page.locator("[data-film-resume]").click();
  await page.locator("[data-film-result=saved]").waitFor({timeout:8000});
  assert.equal(await page.locator("[data-film-skipped]").getAttribute("data-film-skipped"),"1");
  const reads=await page.evaluate(()=>window.transferReads);
  assert.equal(reads.length,files.reduce((n,f)=>n+Math.ceil(f.buffer.length/8388608),0));
  assert.equal(new Set(reads).size,reads.length);
  assert.equal(await page.locator("[data-film-resume]").count(),0);
  await page.getByText("Хранить по ссылке").click();
  await page.locator("[data-film-prepare]").click();
  await page.locator("[data-film-store]").click({timeout:7000});
  await page.locator("[data-film-forget]").click({timeout:5000});
  await page.locator("[data-film-pending]").waitFor({state:"detached"});
  assert.equal(await page.evaluate(()=>window.savedPart),true);
  await page.evaluate(input=>window.playMovie(input),[address.slice(7),builder]);
  const frame=page.frameLocator("iframe");
  const v=frame.locator("video");
  await v.evaluate(el=>{el.muted=true;});
  if(cold){
    await v.evaluate(el=>{
      el.dataset.waits="0";
      el.addEventListener("waiting",()=>{if(el.currentTime>0&&!el.seeking)el.dataset.waits=String(+el.dataset.waits+1);});
    });
    await page.evaluate(()=>{
      window.guard=true;
      window.addEventListener("message",e=>{
        if(e.source===document.querySelector("iframe").contentWindow && e.data?.type==="altnet.media")
          window.reserve=e.data.reserve;
      });
    });
  }
  await frame.getByText("Включить видео").click();
  await frame.locator("video[src]").waitFor({timeout:8000});
  await v.evaluate(el=>el.play());
  const levels=[];
  async function see(h,buffered=0){
    // Уже принятые фрагменты должны доиграть в прежнем качестве.
    for(let i=0;i<130+Math.ceil(buffered*10);i++){
      const ok=await v.evaluate((el,h)=>!el.error && el.videoHeight===h && el.currentTime>0.1 && el.src.startsWith("blob:"),h);
      if(ok){levels.push(h);return;}
      await page.waitForTimeout(100);
    }
    throw Error(JSON.stringify({wanted:h,state:await v.evaluate(el=>[el.currentTime,el.videoHeight,el.error?.message]),errors}));
  }
  if(autoHD){
    const select=frame.locator("select");
    await see(360);
    if(encoded && process.env.ALTNET_EXPECT_FRONT)assert.deepEqual(await page.evaluate(()=>window.videoReads[0]),[0,1]);
    await see(720,cold?10:0);
    if(cold){
      const seconds=await page.evaluate(()=>window.upgrade);
      assert(seconds>=6,JSON.stringify({seconds,levels}));
      assert.equal(await v.getAttribute("data-waits"),"0");
      assert.deepEqual(errors,[]);
      console.log(engine.name(),width,"cold HD",JSON.stringify(levels),"reserve",seconds.toFixed(2));
      continue;
    }
    await see(1080);
    assert.equal(await select.inputValue(),"-1");
    // Событие resize доставляется после обновления videoHeight.
    await frame.locator("select option").first().evaluate(async option=>{
      for(let i=0;i<20&&option.textContent!=="Авто · 1080p";i++)await new Promise(r=>setTimeout(r,25));
    });
    assert.equal(await select.locator("option").first().innerText(),"Авто · 1080p");
    const reserve=await v.evaluate(el=>el.buffered.end(0)-el.currentTime);
    assert(reserve>4&&reserve<=32.1);
    await shot("full-hd");
    await page.evaluate(()=>window.slow=3800);
    await see(720,reserve);
    assert(await page.evaluate(()=>window.didSlow));
    await see(1080,12);
    assert.equal(await select.inputValue(),"-1");
    assert.deepEqual(errors,[]);
    assert(await v.evaluate(el=>!el.paused && !el.error && el.ownerDocument.documentElement.scrollWidth<=el.ownerDocument.documentElement.clientWidth));
    console.log(engine.name(),width,"auto HD",JSON.stringify(levels),"buffered",reserve.toFixed(2));
    continue;
  }
  if(encoded){
    await see(360);
    const select=frame.locator("select");
    assert.equal(await select.locator("option").count(),4);
    await select.selectOption("2");
    await v.evaluate(el=>{el.currentTime=12.1;});
    await see(1080);
    await v.evaluate(el=>el.pause());
    assert(await v.evaluate(el=>el.currentTime>=12.1&&!el.seeking&&el.buffered.length>1));
    await shot("full-hd");
    assert.deepEqual(errors,[]);
    console.log(engine.name(),width,"seek",JSON.stringify(levels));
    continue;
  }
  await see(180);
  await see(360);
  const bounds=await v.evaluate(el=>[el.clientWidth,el.ownerDocument.documentElement.scrollWidth,el.ownerDocument.documentElement.clientWidth]);
  assert(bounds[0]>width*0.55 && bounds[1]<=bounds[2],JSON.stringify(bounds));
  await shot("adaptive");
  const reserve=await v.evaluate(el=>el.buffered.end(0)-el.currentTime);
  assert(reserve>1 && reserve<30);
  await page.evaluate(()=>window.slow=1950);
  await see(180,reserve);
  assert(await page.evaluate(()=>window.didSlow));
  await see(360);
  assert.deepEqual(errors,[]);
  console.log(engine.name(),width,"auto",JSON.stringify(levels),"buffered",reserve.toFixed(2));
 }finally{await browser.close();}
}
