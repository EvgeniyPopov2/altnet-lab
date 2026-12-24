import assert from "node:assert/strict";
import {chromium,firefox} from "playwright";
import {mkdir} from "node:fs/promises";
import {join} from "node:path";
import {build} from "esbuild";

const base=process.env.ALTNET_TEST_URL || "http://127.0.0.1:5189";
const engine=process.argv.includes("--firefox")?"firefox":"chromium";
const shots=process.env.ALTNET_SHOTS?join(process.env.ALTNET_SHOTS,engine):null;
if(shots)await mkdir(shots,{recursive:true});
const bundled=await build({entryPoints:["src/core/sites/ipfsSitePackage.ts"],bundle:true,platform:"node",format:"esm",write:false});
const pack=await import("data:text/javascript;base64,"+Buffer.from(bundled.outputFiles[0].contents).toString("base64"));
const site=await pack.createSitePackage("Архив неба",[{path:"index.html",title:"Обсерватория",html:"<!doctype html><p>Карта северного неба</p>"}]);
const other=await pack.createSitePackage("Атлас",[{path:"index.html",title:"Карта",html:"<!doctype html><p>Карта</p>"}]);
const browser=await (engine==="firefox"?firefox:chromium).launch(engine==="firefox"?{}:{executablePath:process.env.DESIGN_BROWSER});
const pass="Two isolated cards 9812",bio="Собираю карты звёздного неба и веду полевые дневники.",errors=[],outbound=[],startup=[];
const action=(p,n)=>p.locator('[data-identity-action="'+n+'"]:visible').click();
const open=(p,n)=>p.locator('[data-identity-open="'+n+'"]:visible').click();
const field=(p,n)=>p.locator('[data-identity-field="'+n+'"]:visible');
const button=(p,name)=>p.getByRole("button",{name,exact:true});
const value=(p,n)=>p.locator('[data-identity-value="'+n+'"]:visible');
const tab=(p,n)=>p.locator('[data-card-tab="'+n+'"]').click();
const self=p=>p.locator('[data-profile-card="self"]');
const contact=p=>p.locator('[data-profile-card="contact"]');
const switchMode=(p,n)=>p.locator('[data-identity-mode="'+n+'"]').click();
async function participant(name,callsign,mode){
  let loading=true;
  const ctx=await browser.newContext({viewport:{width:1440,height:1000},locale:"ru-RU",reducedMotion:"no-preference"});
  await ctx.route("**/*",route=>{
    const url=new URL(route.request().url());
    if(["https:","http:"].includes(url.protocol)&&url.origin!==new URL(base).origin){
      // Блокируем все внешние обращения. Отдельно учитываем известное
      // внедрение скрипта антивируса до появления формы регистрации.
      if(loading && route.request().resourceType()==="script" &&
        /^http:\/\/(?:ff|me)\.kis\.v2\.scr\.kaspersky-labs\.com$/.test(url.origin))startup.push(url.origin);
      else outbound.push([url.origin,route.request().resourceType()]);
      return route.abort();
    }
    return route.continue();
  });
  const p=await ctx.newPage();p.setDefaultTimeout(13000);
  p.on("pageerror",e=>errors.push(e.message));
  await p.addInitScript(theme=>{
    if(window.top!==window)return;
    localStorage.setItem("altnet.appearance.v1",theme);
    localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');
    if(theme==="folio")localStorage.setItem("altnet.accent.v1","blue");
  },mode);
  await p.goto(base+"/admin#section/profile");
  await p.locator('[data-identity-state="absent"]').waitFor();loading=false;
  await open(p,"register");
  for(const [key,v] of Object.entries({name,callsign,fastName:"Лада",fastCallsign:"Тайга",deviceName:"Станция",password:pass,confirmPassword:pass}))await field(p,key).fill(v);
  await action(p,"register");
  await p.getByText("Показать код восстановления",{exact:true}).click();
  await p.getByRole("checkbox",{name:"Я сохранил копию и код отдельно"}).check();
  await action(p,"backup-done");await self(p).waitFor();
  return p;
}
async function capture(p,name){
  await p.evaluate(()=>document.fonts.ready);
  await p.waitForTimeout(140);
  if(shots)await p.screenshot({path:join(shots,name+".png"),animations:"disabled"});
}
// Только шапка искусственного профиля, без приглашений и экрана восстановления.
async function sampleBanner(p){
  if(!shots || engine!=="chromium" || !process.env.ALTNET_MOTION_FRAMES)return;
  const dir=join(shots,"motion");
  await mkdir(dir,{recursive:true});
  const banner=self(p).locator(".pc-banner");
  await banner.scrollIntoViewIfNeeded();
  await p.emulateMedia({reducedMotion:"no-preference"});
  const animations=await banner.evaluateHandle(el=>el.getAnimations({subtree:true}).map(a=>{
    a.pause();a.currentTime=0;return a;
  }));
  const names=await animations.evaluate(list=>list.map(a=>a.animationName));
  assert.ok(names.includes("pc-arc") && names.includes("bm-spark"));
  const signatures=new Set();
  for(let n=0;n<60;n++){
    await animations.evaluate((list,time)=>{for(const a of list)a.currentTime=time;},n*1000/30);
    const bytes=await banner.screenshot({path:join(dir,String(n).padStart(3,"0")+".jpg"),type:"jpeg",quality:98,animations:"allow"});
    signatures.add(bytes.toString("base64"));
  }
  assert.ok(signatures.size>=40);
  console.log("Различимых кадров шапки",signatures.size);
  await animations.dispose();
  await p.emulateMedia({reducedMotion:"reduce"});
}
async function check(p,n){
  const failures=await p.locator(".pc-card,.pc-toolbar,.pc-editor,.pc-cid,.pc-choices,.pc-banner,.pc-tabs,.pc-fingerprint,.pc-edit-item,.pc-view,.id-workspace,.rep-summary,.id-contact-list").evaluateAll(nodes=>nodes.filter(el=>el.clientWidth && el.scrollWidth>el.clientWidth+1).map(el=>[el.className,el.clientWidth,el.scrollWidth]));
  assert.deepEqual(failures,[],n+" "+JSON.stringify(failures));
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
}
async function sizes(p,prefix,editor=false){
  for(const width of [1440,1024,768,390,320]){
    await p.setViewportSize({width,height:width<600?880:1020});
    await p.waitForTimeout(160);
    await check(p,prefix+width);
    await p.locator(".id-workspace").evaluate(el=>{
      for(let box=el;box;box=box.parentElement)if(box.scrollHeight>box.clientHeight&&["auto","scroll"].includes(getComputedStyle(box).overflowY))box.scrollTop=0;
      window.scrollTo({top:0,behavior:"instant"});
    });
    if(prefix==="contact")await p.locator("section[data-identity-contact]").evaluate(el=>el.scrollIntoView({block:"start",behavior:"instant"}));
    if([1440,390].includes(width))await capture(p,prefix+"-"+width);
    if(editor)assert.equal(await p.locator(".pc-choices button").count(),12);
  }
  await p.setViewportSize({width:1440,height:1020});
}
async function exportCard(p,plain){
  await open(p,"invite");
  if(plain)await p.locator("[data-plain-card]").check();
  await action(p,"invite");const token=await value(p,"invite").inputValue();
  await button(p,"К контактам").click();
  return token;
}
async function preview(p,token){
  await open(p,"receive");await field(p,"card").fill(token);await action(p,"preview");
  await p.locator('[data-profile-card="preview"]').waitFor();
  assert.equal(await p.locator("[data-card-open]").count(),0);
}
try {
  const a=await participant("Северная станция","Полюс","pulse");
  const b=await participant("Вера Соколова","Кассиопея","folio");
  const id=await value(a,"fingerprint").getAttribute("title");
  await button(a,"Изменить карточку").click();await a.locator("[data-showcase]").check();
  await button(a,"Комета").click();await button(a,"Лёд").click();
  await a.locator("[data-card-bio]").fill(bio);
  const mark=a.locator(".pc-badge .bm-mark");
  assert.equal(await mark.getAttribute("data-glyph"),"comet");
  const motion=await mark.locator(".bm-reflection").evaluate(e=>getComputedStyle(e).animationName);
  assert.match(motion,/bm-spark/);
  const orbit=a.locator(".pc-orbit");
  const seen=await orbit.evaluate(async el=>{
    const [anim]=el.getAnimations();anim.currentTime=100;anim.play();
    const at=getComputedStyle(el).transform;await new Promise(r=>setTimeout(r,190));
    return at!==getComputedStyle(el).transform;
  });
  assert.equal(seen,true);
  await a.emulateMedia({reducedMotion:"reduce"});await a.waitForTimeout(140);
  assert.equal(await a.locator(".pc-banner").evaluate(el=>el.getAnimations({subtree:true}).length),0);
  await button(a,"Добавить материал").click();
  const inputs=a.locator(".pc-edit-item input");
  await inputs.nth(0).fill("Полевой атлас");await inputs.nth(1).fill("https://example.test");
  await action(a,"rename");await a.locator(".pc-editor [role=alert]").waitFor();
  await inputs.nth(1).fill(other.root);await button(a,"Добавить материал").click();
  await inputs.nth(2).fill("Архив неба");await inputs.nth(3).fill(other.root);
  await action(a,"rename");await a.getByText("В подборке уже есть этот материал.").waitFor();
  await inputs.nth(3).fill(site.root);await button(a,"Поднять материал 2").click();
  assert.equal(await inputs.first().inputValue(),"Архив неба");
  await button(a,"Добавить материал").click();assert.equal(await button(a,"Добавить материал").count(),0);
  await button(a,"Удалить материал 3").click();
  await sizes(a,"editor",true);
  await action(a,"rename");await a.getByText(bio,{exact:true}).waitFor();
  assert.equal(await value(a,"fingerprint").getAttribute("title"),id);
  await switchMode(a,"fast");assert.equal(await a.getByText(bio,{exact:true}).count(),0);
  await switchMode(a,"anon");
  await action(a,"lock");await field(a,"password").fill(pass);await action(a,"unlock");
  await a.getByText(bio,{exact:true}).waitFor();
  await tab(self(a),"visibility");await a.getByText(/Адресная книга и личные оценки/).waitFor();
  await tab(self(a),"opinions");await self(a).locator(".rep-summary").waitFor();
  await tab(self(a),"materials");await sizes(a,"profile");
  await sampleBanner(a);
  const plain=await exportCard(a,true),full=await exportCard(a,false);
  assert.notEqual(full,plain);
  await preview(b,plain);assert.equal(await b.locator(".id-preview .pc-bio").count(),0);
  await button(b,"К контактам").click();
  await preview(b,full);await b.locator(".id-preview").getByText(bio).waitFor();
  await field(b,"expectedFingerprint").fill(id);await action(b,"trust");
  await b.locator(".id-contact-list button").click();
  const peer=contact(b);await peer.waitFor();
  assert.equal(await peer.locator(".pc-badge .bm-mark").getAttribute("data-palette"),"frost");
  await peer.locator('[data-reputation-control="person"] select').selectOption("trusted");
  await b.waitForFunction(()=>document.querySelector('[data-reputation-control="person"] select')?.value==="trusted");
  await tab(peer,"opinions");await peer.locator(".rep-summary").waitFor();
  assert.equal(await peer.locator('[data-reputation-count="trusted"] dd').innerText(),"0");
  await tab(peer,"materials");await peer.locator("[data-card-material]").first().click();
  await peer.locator(".rep-summary").waitFor();
  await peer.locator('[data-reputation-control="content"] select').selectOption("caution");
  await b.waitForFunction(()=>document.querySelector('[data-reputation-control="content"] select')?.value==="caution");
  await sizes(b,"contact");
  await peer.locator("[data-card-open]").first().click();
  await b.getByText("Локальная копия IPFS не найдена",{exact:true}).waitFor();
  const received=b.locator(".browser-profile-import");
  assert.equal(await received.locator("code").innerText(),site.root);
  await b.setViewportSize({width:390,height:880});await check(b,"IPFS");
  await capture(b,"ipfs-390");
  const file=car=>b.getByLabel("Файл CAR").setInputFiles({name:"atlas.car",mimeType:"application/vnd.ipld.car",buffer:Buffer.from(car)});
  await file(other.car);
  await button(b,"Проверить и открыть").click();
  await received.locator("[role=alert]").filter({hasText:"не совпадает"}).waitFor();
  await capture(b,"ipfs-error-390");
  assert.equal(await b.locator("iframe[title=Карта]").count(),0);
  await file(site.car);
  await button(b,"Проверить и открыть").click();
  await b.frameLocator("iframe[title=Обсерватория]").getByText("Карта северного неба").waitFor();
  assert.equal(await b.evaluate(async()=>{
    const records=async(database,store)=>new Promise((resolve,reject)=>{
      const req=indexedDB.open(database);
      req.onerror=()=>reject(req.error);
      req.onsuccess=()=>{
        const db=req.result;
        if(!db.objectStoreNames.contains(store)){db.close();reject(Error("Нет ожидаемого хранилища"));return;}
        const items=db.transaction(store).objectStore(store).getAllKeys();
        items.onsuccess=()=>{db.close();resolve(items.result);};
        items.onerror=()=>{db.close();reject(items.error);};
      };
    });
    const keys=await records("altnet-ipfs-site-cache","cars");
    const sites=await records("altnet-published-sites","records");
    return keys.length===1 && keys[0]==="profile:anon:"+document.querySelector(".browser-address-input").value.slice(7) && sites.length===0;
  }),true);
  await b.setViewportSize({width:1440,height:1020});
  await b.locator(".browser-return").click();await peer.waitFor();
  await peer.locator("[data-card-open]").first().click();
  await b.frameLocator("iframe[title=Обсерватория]").getByText("Карта северного неба").waitFor();
  const sandbox=await b.locator("iframe[title=Обсерватория]").getAttribute("sandbox");
  // В изолированной странице разрешены только встроенные сценарии AltNet с точными хешами.
  assert.equal(sandbox,"allow-scripts");
  const policy=await b.frameLocator("iframe[title=Обсерватория]").locator('meta[http-equiv="Content-Security-Policy"]').getAttribute("content");
  const hashes=await b.evaluate(async()=>[
    (await import("/src/builder/siteRuntime.ts")).SITE_RUNTIME_HASH,
    (await import("/src/core/sites/localPreview.ts")).LOCAL_NAV_HASH,
    (await import("/src/builder/lottieRenderer.ts")).LOTTIE_HASH,
    (await import("/src/core/sites/mediaRuntime.ts")).MEDIA_HASH,
  ]);
  assert.equal(new Set(hashes).size,4);
  assert.ok(hashes.every(h=>/^[a-zA-Z0-9+/]{43}=$/.test(h)));
  assert.equal(policy.split(";")[1].trim(),"script-src "+hashes.map(h=>"'sha256-"+h+"'").join(" "));
  assert.equal(policy.split(";")[0],"default-src 'none'");
  assert.equal(policy.split(";")[2].trim(),"script-src-attr 'none'");
  assert.match(policy,/connect-src 'none'; object-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'$/);
  const frame=b.frames().find(f=>f.url()==="about:srcdoc");
  assert.equal(await frame.evaluate(()=>window.origin),"null");
  assert.equal(await frame.evaluate(()=>{try{void parent.document;return true;}catch{return false;}}),false);
  assert.equal(await b.getByRole("textbox",{name:"Адрес сайта"}).inputValue(),"ipfs://"+site.root);
  await b.locator(".browser-return").click();await peer.waitFor();
  await button(a,"Изменить карточку").click();await a.locator("[data-showcase]").uncheck();await action(a,"rename");
  await self(a).waitFor();assert.equal(await a.locator(".pc-bio").count(),0);
  const removed=await exportCard(a,false);
  await button(b,"К контактам").click();await preview(b,removed);
  await field(b,"expectedFingerprint").fill(id);await action(b,"trust");
  await b.locator(".id-contact-list button").click();await peer.waitFor();
  assert.equal(await peer.locator(".pc-bio").count(),0);
  assert.equal(await peer.locator('[data-reputation-control="person"] select').inputValue(),"trusted");
  await action(b,"lock");await field(b,"password").waitFor();
  assert.equal(await b.locator("[data-profile-card]").count(),0);
  assert.deepEqual(errors,[]);assert.deepEqual(outbound,[]);
  console.log(engine,"Два участника, редактирование, движение, пять ширин, приглашения, оценки, CAR, обновление и блокировка прошли. Запросов наружу при работе с карточками нет.");
  console.log("Заблокированных подключений скрипта антивируса при начальной загрузке",startup.length);
} finally {await browser.close();}
