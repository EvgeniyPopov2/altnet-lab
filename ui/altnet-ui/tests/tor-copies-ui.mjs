import {controlPlugin} from "./qa-controls.mjs";
// Отдельная проверка диалога с имитацией хранилища. Реальные файлы и Tor
// проверяются сценарием verify-mailbox-3vm.py --offline-replica.
import assert from "node:assert/strict";
import {mkdir} from "node:fs/promises";
import {join} from "node:path";
import {build} from "esbuild";
import {chromium,firefox} from "playwright";

const useFirefox=process.argv.includes("--firefox");
const pack=await build({entryPoints:["src/core/sites/ipfsSitePackage.ts"],bundle:true,format:"esm",platform:"node",write:false});
const {createSitePackage}=await import("data:text/javascript;base64,"+Buffer.from(pack.outputFiles[0].contents).toString("base64"));
const {root:cid,car}=await createSitePackage("Test",[{path:"index.html",title:"Test",html:"<p>Test</p>"}]);
const bundle=await build({stdin:{contents:`
  import {createRoot} from "react-dom/client";
  import "./src/workspaceAppearance.css";
  import TorCopies from "./src/components/TorCopies";
  import NetworkStorage from "./src/components/NetworkStorage";
  const root=createRoot(document.querySelector("main"));
  window.renderFast=()=>root.render(<NetworkStorage panic={false}/>);
  window.render=(enabled,cid)=>{
    window.altNetRecords.linuxSites=enabled;
    root.render(<><TorCopies/><div className="browser-reader"><TorCopies cid={cid}/></div></>);
  };
`,resolveDir:process.cwd(),loader:"tsx"},jsx:"automatic",bundle:true,platform:"browser",write:false,
  plugins:[controlPlugin,{name:"mock-native",setup(ctx){
    ctx.onLoad({filter:/settings[\\/]profile\.ts$/},()=>({contents:"export const getPrivacyProfile=()=>'fast',usePrivacyProfile=()=>[getPrivacyProfile()];"}));
    ctx.onLoad({filter:/nativeWorkspaceRecords\.ts$/},()=>({contents:"export const workspaceRecords=()=>window.altNetRecords;"}));
  }}],outdir:"test",define:{"process.env.NODE_ENV":'"production"'}});
const browser=await (useFirefox?firefox:chromium).launch(useFirefox?{}:{executablePath:process.env.DESIGN_BROWSER});
const shots=process.env.ALTNET_VM_TEST;
if(shots)await mkdir(shots,{recursive:true});
try{
  for(const [width,height,theme] of [[1280,920,"pulse"],[360,740,"folio"]]){
    const p=await browser.newPage({viewport:{width,height},locale:"ru-RU"});
    p.setDefaultTimeout(5000);
    const errors=[];
    p.on("pageerror",err=>errors.push(err.message));
    await p.route("**/*",route=>route.request().url()==="https://altnet.test/"?
      route.fulfill({contentType:"text/html",body:'<!doctype html><html data-appearance="'+theme+'"><body style="background:var(--an-bg);margin:0"><main></main></body></html>'}):route.abort());
    await p.goto("https://altnet.test/");
    const file=ext=>bundle.outputFiles.find(f=>f.path.endsWith(ext)).text;
    await p.addStyleTag({content:file(".css")});
    await p.addScriptTag({content:file(".js")});
    await p.evaluate(([cid,bytes])=>{
      const mib=2**20;
      const s={online:true,free:11*2**30,suggestedMiB:window.innerWidth===1280?5120:512,used:0,additional:0,quota:0,reserve:512*mib,items:[]};
      window.ops=[];
      window.storageFixture=s;
      window.altNetRecords={batch:async(bucket,[action])=>{
        if(bucket==="altnet-ipfs-site-cache"&&action.op==="read")return [new Uint8Array(bytes).buffer];
        if(bucket!=="tor-replica-settings")throw Error();
        const {op,key,value}=action;
        window.ops.push(op);
        if(op==="configure"){s.quota=value.quota*mib;s.reserve=value.reserve*mib;s.automatic=value.automatic;s.distribute=value.distribute;s.striped=value.striped;s.custodians=value.striped?2:0;s.repair=value.repair;
          s.balance=value.balance;
          Object.assign(s,{assist:value.assist,accept:value.accept,extend:value.extend});
          s.publication={cid,bytes:1406147};
          if(value.extend)s.custodians=1;
          s.health=value.extend?{owners:1,groups:[0,0,0],full:1,available:true,tolerated:0,stable:true,stableFull:1,stableGroups:0,relief:0,indirect:true,validUntil:Date.now()+140000}:{owners:2,groups:[1,0,1],available:true,full:0,tolerated:0,relief:1,stable:false,stableGroups:1,stableFull:0,validUntil:Date.now()+140000};
        }
        if(op==="status")s.inspected=key?{cid:key,health:s.health}:undefined;
        if(op==="pin"){
          if(key!==cid||value!==undefined||!s.quota||!(action.archive instanceof ArrayBuffer)||action.archive.byteLength!==bytes.length)throw Error();
          s.items=[{cid,bytes:1056}];s.used=1056;
        }
        if(op==="unpin"){
          if(key!==cid)throw Error();
          s.items=[];s.used=0;
        }
        s.additional=Math.max(0,s.quota-s.used);
        return [structuredClone(s)];
      }};
      window.render(false,cid);
    },[cid,[...car]]);
    await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true)))));
    assert.equal(await p.locator("[data-tor-copies]").count(),0);
    await p.evaluate(cid=>window.render(true,cid),cid);
    const dialog=p.locator("dialog[open]");
    const control=key=>dialog.locator("[data-copy-"+key+"]");
    await p.locator(".browser-reader [data-tor-copies]").click();
    assert.equal(await control("quota").inputValue(),"0");
    assert.ok(await control("pin").isDisabled());
    assert.ok(!await control("auto").isChecked()&&!await control("distribute").isChecked());
    assert.equal(await control("repair").count(),0);
    await control("auto").check();
    assert.equal(await control("quota").inputValue(),width===1280?"5120":"512");
    assert.ok(await control("suggestion").isVisible());
    if(shots){
      await control("apply").scrollIntoViewIfNeeded();
      await p.screenshot({path:join(shots,"quota-"+(useFirefox?"firefox":"chromium")+"-"+width+".png")});
    }
    assert.ok(await control("apply").isEnabled());
    await control("auto").uncheck();
    assert.equal(await control("quota").inputValue(),"0");
    assert.ok(await control("apply").isDisabled());
    await control("auto").check();
    assert.ok(!await control("repair").isChecked());
    await control("repair").check();
    for(const n of [1024,5120,10240]){
      await dialog.locator('[data-copy-preset="'+n+'"]').click();
      assert.equal(await control("quota").inputValue(),String(n));
    }
    await control("auto").uncheck();
    await control("auto").check();
    assert.equal(await control("quota").inputValue(),"10240");
    await control("repair").check();
    assert.ok(!await control("balance").isChecked());
    await control("balance").check();
    await control("distribute").check();
    assert.ok(!await control("striped").isChecked());
    assert.ok(!await control("extend").isChecked());
    await control("extend").check();
    await control("striped").check();
    assert.equal(await control("extend").count(),0);
    await control("reserve").fill("-1");
    await dialog.locator('[data-copy-preset="128"]').click();
    assert.ok(await control("apply").isDisabled());
    await control("reserve").fill("256");
    await control("apply").click();
    await dialog.getByText("Лимит сохранён.").waitFor();
    assert.deepEqual(await p.evaluate(()=>window.ops),["status","configure"]);
    assert.ok(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth));
    await dialog.getByText("4 из 6 частей").waitFor();
    assert.equal(await dialog.locator(".tc-present").count(),2);
    assert.deepEqual(await dialog.locator(".tc-present").allTextContents(),["1 + 2","5 + 6"]);
    await dialog.locator('[data-copy-health="0"]').waitFor();
    await dialog.locator('[data-copy-relief-count="1"]').waitFor();
    assert.ok(await control("balance").isChecked());
    await dialog.evaluate(el=>{el.scrollTop=0;});
    if(shots)await p.screenshot({path:join(shots,"copies-"+(useFirefox?"firefox":"chromium")+"-"+width+".png")});
    await control("pin").click();
    await dialog.locator('[data-copy-count="1"]').waitFor();
    await control("close").click();
    await p.locator("[data-tor-copies]").first().click();
    assert.ok(await control("auto").isChecked()&&await control("distribute").isChecked());
    assert.equal(await control("quota").inputValue(),"128");
    assert.ok(await control("striped").isChecked());
    assert.ok(await control("repair").isChecked());
    await control("check").click();
    await dialog.locator(".tc-item [data-copy-health]").waitFor();
    await dialog.locator("select").selectOption("parts");
    await dialog.getByText("По этим условиям нет копий.").waitFor();
    await dialog.locator("select").selectOption("whole");
    await dialog.getByRole("searchbox").fill("нет");
    await dialog.getByText("По этим условиям нет копий.").waitFor();
    await dialog.getByRole("searchbox").fill(cid.slice(0,12));
    await control("remove").waitFor();
    await dialog.getByRole("searchbox").clear();
    await dialog.locator("select").selectOption("size");
    await control("reserve").fill("321");
    await p.evaluate(()=>document.dispatchEvent(new Event("visibilitychange")));
    await p.waitForFunction(()=>window.ops.length===6);
    assert.equal(await control("reserve").inputValue(),"321");
    assert.ok(await control("refresh").isDisabled());
    await control("reserve").fill("256");
    await control("pause").click();
    await dialog.getByText("Раздача копий выключена").waitFor();
    assert.ok(!await control("auto").isChecked()&&await control("distribute").isChecked());
    assert.equal(await control("quota").inputValue(),"0");
    assert.equal(await control("repair").count(),0);
    await control("remove").click();
    await dialog.getByRole("button",{name:"Отмена"}).click();
    await control("remove").click();
    await control("confirm").click();
    await dialog.locator('[data-copy-count="0"]').waitFor();
    await control("close").click();
    assert.deepEqual(await p.evaluate(()=>window.ops),["status","configure","pin","status","status","status","configure","unpin"]);
    await p.evaluate(cid=>{
      const s=window.storageFixture,mib=2**20;
      const item=(n,bytes,group)=>({cid:cid.slice(0,-2)+n,bytes:bytes*mib,group});
      s.items=[item("aa",32),item("ab",16),item("ac",16,1),item("ad",8,0)];
      Object.assign(s,{used:72*mib,quota:128*mib,automatic:true,balance:true,repair:true});
      s.health={owners:3,groups:[1,1,1],available:true,full:0,tolerated:1,relief:0,stable:true,stableGroups:3,validUntil:Date.now()+145000};
      s.custodians=3;
    },cid);
    await p.locator("[data-tor-copies]").first().click();
    await dialog.locator('[data-copy-health="1"]').waitFor();
    assert.equal(await dialog.locator(".tc-present").count(),3);
    assert.equal(await control("available").innerText(),"56 МиБ");
    assert.ok(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth));
    await dialog.evaluate(el=>{el.scrollTop=0;});
    if(shots)await p.screenshot({animations:"disabled",path:join(shots,"storage-"+(useFirefox?"firefox":"chromium")+"-"+width+".png")});
    await control("striped").uncheck();
    for(const k of ["extend","assist","accept"]){
      assert.ok(!await control(k).isChecked());
      await control(k).check();
    }
    await control("apply").click();
    await dialog.locator('[data-copy-indirect="yes"]').waitFor();
    await control("close").click();
    await p.locator("[data-tor-copies]").first().click();
    for(const k of ["extend","assist","accept"])assert.ok(await control(k).isChecked());
    await dialog.locator('[data-copy-target="2"]').getByText("Полные копии · 1").waitFor();
    assert.ok(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth));
    await control("indirect").evaluate(el=>el.scrollIntoView({block:"center"}));
    if(shots)await p.screenshot({animations:"disabled",path:join(shots,"tor-relay-"+(useFirefox?"firefox":"chromium")+"-"+width+".png")});
    await p.evaluate(()=>{
      const s=window.storageFixture;
      s.custodians=3;
      Object.assign(s.health,{target:3,full:3,owners:3,stableFull:2,tolerated:2,relief:1,indirect:false});
    });
    await control("refresh").click();
    const demand=dialog.locator('[data-copy-target="3"]');
    await demand.getByText(/Повышенный спрос/).waitFor();
    assert.equal(await demand.locator(".ready").count(),2);
    assert.ok(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth));
    await demand.evaluate(el=>el.scrollIntoView({block:"center"}));
    if(shots)await p.screenshot({animations:"disabled",path:join(shots,"demand-"+(useFirefox?"firefox":"chromium")+"-"+width+".png")});
    await control("auto").uncheck();
    await control("auto").check();
    for(const k of ["assist","accept"])assert.ok(!await control(k).isChecked());
    await control("close").click();
    await p.evaluate(cid=>{
      window.fastOps=[];
      const s={contacts:{distribute:false,automatic:false},stats:{published:true,copies:2,target:3,relief:1,received:1056,stored:1,indirect:true,viaStored:1},online:true,directory:"/mnt/alt",quota:2**30,free:2**32,reserve:2**30,used:1056,additional:2**30-1056,items:[{cid,bytes:1056}],count:1};
      window.altNetRecords.batch=async(bucket,[action])=>{
        if(bucket!=="replica-settings")throw Error("profile");
        window.fastOps.push(action.op);
        if(action.op==="contacts"){
          if(!action.value.automatic&&(action.value.assist||action.value.accept))throw Error("stale consent");
          s.contacts=action.value;
        }
        if(action.op==="unpin"){
          if(action.key!==cid)throw Error("cid");
          s.items=[];s.count=0;s.used=0;s.additional=s.quota;
        }
        return [structuredClone(s)];
      };
      window.renderFast();
    },cid);
    await p.locator("[data-fast-store] > summary").click();
    const storage=p.locator("[data-fast-store]");
    const neighbors=storage.locator("[data-fast-neighbors]");
    await neighbors.locator("summary").click();
    for(const key of ["extend","assist","accept"]){
      const option=neighbors.locator("[data-fast-"+key+"]");
      assert.ok(await option.isDisabled());
      assert.ok(!await option.isChecked());
    }
    await storage.locator("[data-fast-publish]").check();
    await storage.locator("[data-fast-auto]").check();
    for(const key of ["extend","assist","accept"])await neighbors.locator("[data-fast-"+key+"]").check();
    await neighbors.evaluate(el=>el.scrollIntoView({block:"center"}));
    assert.ok(await storage.evaluate(el=>el.scrollWidth<=el.clientWidth));
    if(shots)await storage.screenshot({animations:"disabled",path:join(shots,"neighbors-"+(useFirefox?"firefox":"chromium")+"-"+width+".png")});
    await neighbors.locator("summary").click();
    await storage.locator("[data-fast-apply]").click();
    await storage.locator('[data-fast-report="2"]').waitFor();
    assert.equal(await storage.locator('[data-copy-target="3"] .ready').count(),1);
    await storage.locator('[data-fast-indirect="yes"]').waitFor();
    assert.match(await storage.locator("[data-fast-received]").innerText(),/за сеанс · 1/);
    assert.match(await storage.locator("[data-fast-traffic]").innerText(),/Принято за сеанс · 1/);
    assert.ok(await storage.evaluate(el=>el.scrollWidth<=el.clientWidth));
    if(shots)await p.screenshot({animations:"disabled",path:join(shots,"mesh-"+(useFirefox?"firefox":"chromium")+"-"+width+".png")});
    const report=storage.locator("[data-fast-report]");
    await report.evaluate(el=>el.scrollIntoView({block:"end"}));
    assert.ok(await report.evaluate(el=>{
      const r=el.getBoundingClientRect();
      return el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
    }));
    if(shots)await storage.screenshot({animations:"disabled",path:join(shots,"keepers-"+(useFirefox?"firefox":"chromium")+"-"+width+".png")});
    await storage.locator("[data-fast-auto]").uncheck();
    await storage.locator("[data-fast-apply]").click();
    await storage.locator("[data-fast-traffic]").waitFor({state:"detached"});
    await p.getByText("Копий на диске",{exact:false}).click();
    await p.getByRole("button",{name:/Выбрать ·/}).click();
    await p.getByText("Удалить копию по CID").click();
    await p.getByText("Отмена").click();
    assert.ok(!(await p.evaluate(()=>window.fastOps)).includes("unpin"));
    await p.getByText("Удалить копию по CID").click();
    await p.getByText("Удалить с диска").click();
    await p.getByText("Публичная копия удалена.").waitFor();
    assert.deepEqual((await p.evaluate(()=>window.fastOps)).filter(s=>s!=="status"),["contacts","contacts","unpin"]);
    assert.deepEqual(errors,[]);
    await p.close();
    console.log("OK",width,theme);
  }
}finally{await browser.close();}
