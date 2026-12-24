import {controlPlugin} from "./qa-controls.mjs";
// Локальная проверка планировщика и настройки. В сеть уходить нельзя.
import {build} from "esbuild";
import {chromium,firefox} from "playwright";
import assert from "node:assert/strict";
const view=await build({stdin:{contents:`
import {createRoot} from "react-dom/client";
import {CustodyAgent,AttachmentStorage} from "./src/components/AttachmentStorage";
import {QueueContext} from "./src/components/downloadContext";
import {accountService} from "./src/core/identity/accountService";
import {keeperAvailability} from "./src/core/identity/keeperAvailability";
const contacts=Array.from("12345",s=>({id:s.repeat(64),devices:[{id:s.repeat(64),label:s}],callsign:s}));
const root=createRoot(document.getElementById("panel"));
window.mount=profile=>{
  const ctrl=new AbortController();
  const me={id:"a".repeat(64),deviceId:"b".repeat(64),contacts};
  const groups={strict:false,devices:{[contacts[0].id]:{metered:true}}};
  window.state={online:true};
  window.log=[];
  window.groups=groups;
  accountService.getSnapshot=()=>({profiles:{[profile]:me},reputation:{[profile]:contacts.map(c=>({id:c.id,kind:"person",mark:"trusted"}))}});
  accountService.keeperGroups=async(p,id,next)=>{if(next)window.groups=next;return window.groups;};
  accountService.fileContact=()=>({owner:me.id,signal:ctrl.signal,check:()=>ctrl.signal.throwIfAborted()});
  window.save=()=>window.groups.refresh;
  window.cached=()=>contacts.filter(c=>keeperAvailability(ctrl.signal,profile).fresh({id:c.id,device:c.id})).length;
  window.stop=()=>root.unmount();
  window.records={linuxSites:true,batch:async(_,[{key,value}])=>{
    if(key==="index")window.log.push(value);
    else if(key!=="usage")throw Error("unexpected request");
    return [new TextEncoder().encode(JSON.stringify(key==="index"?[]:{mode:0,used:0,quota:128,count:0,done:0})).buffer];
  }};
  root.render(<QueueContext.Provider value={{profile,snapshot:()=>window.state}}>
    <CustodyAgent profile={profile}/><AttachmentStorage profile={profile}/>
  </QueueContext.Provider>);
};`,resolveDir:process.cwd(),loader:"tsx"},jsx:"automatic",platform:"browser",bundle:true,format:"iife",
  write:false,plugins:[controlPlugin,{name:"fixture",setup(b){
    b.onResolve({filter:/\/nativeWorkspaceRecords$/},()=>({path:"api",namespace:"test"}));
    b.onLoad({filter:/.*/,namespace:"test"},()=>({contents:"export const workspaceRecords=()=>window.records;"}));
  }}]});
for(const engine of [firefox,chromium]){
  const browser=await engine.launch();
  try{
    for(const [profile,width] of [["anon",390],["fast",1280]]){
      const page=await browser.newPage({viewport:{width,height:820}});
      const errors=[];
      page.on("pageerror",e=>errors.push(String(e)));
      await page.route("**/*",route=>route.request().url()==="http://127.0.0.1/"?
        route.fulfill({contentType:"text/html",body:'<!doctype html><div id="panel"></div>'}):route.abort());
      await page.clock.install();
      await page.goto("http://127.0.0.1/");
      page.on("request",r=>errors.push(r.url()));
      await page.addScriptTag({content:view.outputFiles[0].text});
      await page.evaluate(p=>window.mount(p),profile);
      await page.locator("[data-custody-plan] > summary").click();
      await page.locator("[data-keeper-networks] > summary").click();
      const toggle=page.locator("[data-keeper-refresh]");
      assert(await toggle.isChecked());
      const restart=async changes=>{
        await page.evaluate(v=>{window.state={online:true,...v};window.dispatchEvent(new Event("online"));},changes);
        await page.clock.fastForward(6200);
      };
      for(const state of [{call:true},{outside:true},{budget:{blocked:true}},{resources:{weak:true}},{active:{}},{limit:64}])
        await restart(state);
      assert.equal(await page.evaluate(()=>window.log.length),0);
      await restart({});
      const log=await page.evaluate(()=>window.log);
      assert.equal(log.length,profile==="anon"?1:2);
      for(const row of log){
        assert.deepEqual(Object.keys(row).sort(),["device","issuer","profile"]);
        assert(row.profile===profile&&!row.device.startsWith("1"));
      }
      assert.equal(await page.evaluate(()=>window.cached()),log.length);
      await toggle.uncheck();
      await page.locator("[data-keeper-save]").click();
      await page.waitForFunction(()=>window.save()===false);
      await page.clock.fastForward(61000);
      assert.deepEqual(await page.evaluate(()=>[window.cached(),window.log.length]),[0,log.length]);
      await toggle.check();
      await page.locator("[data-keeper-save]").click();
      await page.waitForFunction(()=>window.save()===true);
      await page.clock.fastForward(6200);
      assert.equal(await page.evaluate(()=>window.log.length),2*log.length);
      assert.equal(await page.evaluate(()=>{window.stop();return window.cached()}),0);
      assert.deepEqual(errors,[]);
      console.log(JSON.stringify({profile,width,engine:engine.name(),parallel:log.length,limits:true,optOut:true,cleanup:true}));
      await page.close();
    }
  }finally{await browser.close();}
}
