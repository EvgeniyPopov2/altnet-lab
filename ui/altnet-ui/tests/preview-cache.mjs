// Run from ui/altnet-ui. A clean origin and real IndexedDB, no network requests.
import {build} from "esbuild";
import assert from "node:assert/strict";
import {firefox,chromium} from "playwright";
const bundle=await build({stdin:{resolveDir:process.cwd(),contents:`
import {createSitePackage} from "./src/core/sites/ipfsSitePackage";
import {cacheVerifiedSite,readCachedSite,sweepPreviews,deleteCachedSite} from "./src/core/sites/ipfsSiteCache";
import {PREVIEW,PREVIEW_AGE,previewBatch} from "./src/core/sites/previewStore";
window.verifyCache=async()=>{
  const expect=(ok,stage)=>{if(!ok)throw Error(stage);};
  const item=i=>createSitePackage("Запись "+i,[{path:"index.html",title:"Страница",html:"<p>"+i+"</p>"}]);
  const saved=await item(101),legacy=await item(102),first=await item(0);
  const add=(a,p="anon")=>cacheVerifiedSite(a.car,a.root,p,undefined,"preview");
  await cacheVerifiedSite(saved.car,saved.root,"anon");
  await cacheVerifiedSite(legacy.car,legacy.root);
  await add(first,"fast");
  await add(first);
  let now=Date.now();
  Date.now=()=>now;
  now+=2000;
  const more=await Promise.all(Array.from({length:32},(_,i)=>item(i+1)));
  await Promise.all(more.map(a=>add(a)));
  const stats=await sweepPreviews("anon");
  expect(stats.count===32 && !await readCachedSite(first.root,"anon"),"count");
  expect(await readCachedSite(first.root,"fast"),"isolation");
  const keep=more[3];
  await cacheVerifiedSite(keep.car,keep.root,"anon");
  now+=PREVIEW_AGE;
  expect(!await readCachedSite(more[1].root,"anon"),"expiry");
  expect((await sweepPreviews("anon")).count===0,"sweep");
  expect(await readCachedSite(keep.root,"anon") && await readCachedSite(saved.root,"anon") &&
    await readCachedSite(legacy.root),"manual records");
  await add(first);
  await deleteCachedSite(first.root,"anon");
  expect(!await readCachedSite(first.root,"anon"),"explicit delete");
  // Exercise byte pressure separately from CAR parsing, using actual large values.
  const db=await new Promise((ok,no)=>{
    const req=indexedDB.open(PREVIEW,1);
    req.onsuccess=()=>ok(req.result);
    req.onerror=()=>no(req.error);
  });
  const put=(root,bytes,abort=false)=>new Promise((resolve,reject)=>{
    const tx=db.transaction("cars","readwrite");
    tx.oncomplete=()=>resolve(true);
    tx.onabort=()=>abort?resolve(false):reject(tx.error);
    previewBatch(IDBKeyRange,tx.objectStore("cars"),{op:"preview",key:"profile:anon:"+root,value:new ArrayBuffer(bytes)},[]);
    if(abort)tx.abort();
  });
  await put(first.root,50*1024**2);
  now++;
  await put(more[0].root,49*1024**2);
  expect(!await put(first.root,54*1024**2,true),"rollback");
  db.close();
  const cap=await sweepPreviews("anon");
  expect(cap.count===1 && cap.bytes===49*1024**2,"byte cap");
  return true;
};
`},write:false,bundle:true,platform:"browser",format:"iife"});
for(const engine of [firefox,chromium]){
  const browser=await engine.launch(engine===chromium?{executablePath:process.env.DESIGN_BROWSER}:{});
  try{
    const page=await browser.newPage();
    await page.route("**/*",route=>route.fulfill({contentType:"text/html",body:"<!doctype html>"}));
    await page.goto("http://127.0.0.1/");
    await page.addScriptTag({content:bundle.outputFiles[0].text});
    assert.equal(await page.evaluate(()=>window.verifyCache()),true);
    console.log(engine.name(),"preview eviction, scope, expiry, rollback and durable copies OK");
  }finally{await browser.close();}
}
