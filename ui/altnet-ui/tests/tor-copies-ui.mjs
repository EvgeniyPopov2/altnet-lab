// Отдельная проверка диалога с имитацией хранилища. Реальные файлы и Tor
// проверяются сценарием verify-mailbox-3vm.py --offline-replica.
import assert from "node:assert/strict";
import {mkdir} from "node:fs/promises";
import {join} from "node:path";
import {build} from "esbuild";
import {chromium,firefox} from "playwright";

const useFirefox=process.argv.includes("--firefox");
const cid="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq";
const bundle=await build({stdin:{contents:`
  import {createRoot} from "react-dom/client";
  import "./src/workspaceAppearance.css";
  import TorCopies from "./src/components/TorCopies";
  const root=createRoot(document.querySelector("main"));
  window.render=(enabled,cid)=>{
    window.altNetRecords.linuxSites=enabled;
    root.render(<><TorCopies/><div className="browser-reader"><TorCopies cid={cid}/></div></>);
  };
`,resolveDir:process.cwd(),loader:"tsx"},jsx:"automatic",bundle:true,platform:"browser",write:false,
  plugins:[{name:"mock-native",setup(ctx){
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
    await p.route("**/*",route=>route.abort());
    await p.setContent('<!doctype html><html data-appearance="'+theme+'"><body style="background:var(--an-bg);margin:0"><main></main></body></html>');
    const file=ext=>bundle.outputFiles.find(f=>f.path.endsWith(ext)).text;
    await p.addStyleTag({content:file(".css")});
    await p.addScriptTag({content:file(".js")});
    await p.evaluate(cid=>{
      const mib=2**20;
      const s={online:true,suggestedMiB:window.innerWidth===1280?5120:512,used:0,additional:0,quota:0,reserve:512*mib,items:[]};
      window.ops=[];
      window.altNetRecords={batch:async(bucket,[action])=>{
        if(bucket!=="tor-replica-settings")throw Error();
        const {op,key,value}=action;
        window.ops.push(op);
        if(op==="configure"){s.quota=value.quota*mib;s.reserve=value.reserve*mib;s.automatic=value.automatic;s.distribute=value.distribute;s.striped=value.striped;s.custodians=value.striped?2:0;s.repair=value.repair;}
        if(op==="pin"){
          if(key!==cid||value!==undefined||!s.quota)throw Error();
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
    },cid);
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
    await control("distribute").check();
    assert.ok(!await control("striped").isChecked());
    await control("striped").check();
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
    assert.deepEqual(await p.evaluate(()=>window.ops),["status","configure","pin","status","configure","unpin"]);
    assert.deepEqual(errors,[]);
    await p.close();
    console.log("OK",width,theme);
  }
}finally{await browser.close();}
