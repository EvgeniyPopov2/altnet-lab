import {controlPlugin,mediaFixtureAssets} from "./qa-controls.mjs";
// Синтетический ALTVOD1. Настоящие ключи, подпись, расшифровка и плеер.
// Запросы к хранилищу и проверяющему процессу заменены локальной фикстурой.
import {build} from "esbuild";
import {readFile} from "node:fs/promises";
import {chromium,firefox} from "playwright";
import assert from "node:assert/strict";
const cold=process.argv.includes("--cold");
const fixture=await readFile(process.env.ALTNET_TEST_FILM);
assert.equal(fixture.length,8400001);
assert.equal(fixture.toString("ascii",0,8),"ALTVOD1\n");
const bundle=await build({stdin:{contents:`
import {createRoot} from "react-dom/client";
import {CustodyAgent} from "./src/components/AttachmentStorage";
import {TransferList} from "./src/components/identity/ContactFiles";
import {QueueContext} from "./src/components/downloadContext";
import {accountService} from "./src/core/identity/accountService";
import {keeperAvailability} from "./src/core/identity/keeperAvailability";
import {keypair} from "./src/core/identity/accountCrypto";
import {device} from "./src/core/identity/accountRoster";
import {attachmentCrypto,PART} from "./src/core/identity/attachmentCrypto";
window.startFixture=async({b64,profile,cold})=>{
  const raw=Uint8Array.from(atob(b64),s=>s.charCodeAt(0));
  const ctrl=new AbortController(),check=()=>ctrl.signal.throwIfAborted();
  const identity=async name=>{
    const secret=await keypair(),local=await device(secret.x,name);
    const person={name,profile,callsign:name,fingerprint:local.id,id:local.id,revision:1,devices:[local]};
    return {secret,person,device:local.id};
  };
  const [a,b,c]=await Promise.all(["a","b","c"].map(identity));
  const box=attachmentCrypto(b.secret,b,a,check);
  const {id,header,bytes}=await attachmentCrypto(a.secret,a,b,check).encode(raw,"film",{scope:"dm",caption:"Тест",note:false});
  const holders=cold?[c,...await Promise.all(["d","e","f","g"].map(identity))]:[c];
  const me={id:b.person.id,deviceId:b.device,contacts:[a.person,...holders.map(p=>p.person)]};
  const peer={id:c.person.id,device:c.device};
  accountService.getSnapshot=()=>({profiles:{[profile]:me},reputation:{[profile]:holders.map(p=>({id:p.person.id,kind:"person",mark:"trusted"}))}});
  accountService.fileContact=()=>({owner:me.id,check,signal:ctrl.signal,box});
  accountService.keeperGroups=async()=>({strict:false,devices:{}});
  window.log=[];
  const data=v=>[new TextEncoder().encode(JSON.stringify(v)).buffer];
  const pending=[];
  window.records={linuxSites:true,batch:async(_,[{key,value}])=>{
    window.log.push(key);
    const known=holders.some(p=>p.device===value.device&&p.person.id===value.issuer);
    if(key==="index"&&known&&Object.keys(value).length===3)return data([{id,header}]);
    if(key==="usage")return data({mode:0,enabled:false});
    if(key==="inbox"||key==="outbox")return data([]);
    if(key==="pull"&&value.id===id&&known){
      const size=PART+16;
      return [bytes.slice(size*value.part,size*(value.part+(value.span??1)))];
    }
    if(key==="flow"){
      if(value.phase==="write")pending.push(value.bytes);
      if(value.phase==="poll")return [{size:pending.reduce((n,x)=>n+x.byteLength,0)}];
      if(value.phase==="read")return [pending.shift()];
      return [true];
    }
    window.log.push("denied");
    throw Error();
  }};
  const queue={profile,snapshot:()=>({online:true})};
  const root=createRoot(document.getElementById("panel"));
  window.cached=()=>!!keeperAvailability(ctrl.signal,profile).fresh(peer);
  window.mount=show=>root.render(<QueueContext.Provider value={queue}>
    <CustodyAgent profile={profile}/>
    {show&&<div className="cf cf-thread"><TransferList profile={profile} issuer={a.person.id} device={a.device} automatic thread/></div>}
  </QueueContext.Provider>);
  window.mount(false);
};`,resolveDir:process.cwd(),loader:"tsx"},jsx:"automatic",platform:"browser",bundle:true,format:"iife",
  outdir:"test-output",write:false,loader:{".gif":"dataurl",".bin":"dataurl",".wasm":"dataurl"},plugins:[controlPlugin,mediaFixtureAssets,{name:"fixture",setup(b){
    b.onLoad({filter:/.*/},async a=>a.suffix==="?raw"?{loader:"text",contents:await readFile(a.path,"utf8")}:undefined);
    b.onResolve({filter:/\/nativeWorkspaceRecords$/},()=>({path:"api",namespace:"test"}));
    b.onLoad({filter:/.*/,namespace:"test"},()=>({contents:"export const workspaceRecords=()=>window.records;"}));
  }}]});
for(const engine of [firefox,chromium]){
  const browser=await engine.launch({args:engine===chromium?["--autoplay-policy=no-user-gesture-required"]:[],
    ...(engine===firefox?{firefoxUserPrefs:{"media.autoplay.default":0}}:{})});
  try{
    await Promise.all([["anon",390],["fast",1280]].map(async([profile,width])=>{
      const page=await browser.newPage({viewport:{width,height:820}});
      const errors=[];
      page.on("pageerror",e=>errors.push(String(e)));
      await page.route("**/*",route=>{
        if(route.request().url()==="http://127.0.0.1/")return route.fulfill({contentType:"text/html",body:
          '<!doctype html><meta charset="utf-8"><div id="panel"></div>'});
        errors.push("external request");return route.abort();
      });
      try{
        await page.goto("http://127.0.0.1/");
        for(const file of bundle.outputFiles){
          if(file.path.endsWith(".css"))await page.addStyleTag({content:file.text});
          else await page.addScriptTag({content:file.text});
        }
        await page.evaluate(data=>window.startFixture(data),{profile,cold,b64:fixture.toString("base64")});
        if(cold)assert.deepEqual(await page.evaluate(()=>[window.cached(),window.log.includes("index")]),[false,false]);
        else await page.waitForFunction(()=>window.cached(),undefined,{timeout:16000});
        const expected=cold&&profile==="fast"?4:1;
        await page.evaluate(()=>window.mount(true));
        const watch=page.locator("[data-film-watch]");
        await watch.waitFor({timeout:4000});
        const before=await page.evaluate(()=>window.log);
        assert.equal(before.filter(k=>k==="index").length,expected);
        assert(!before.includes("pull")&&!before.includes("flow"));
        await watch.click();
        const video=page.frameLocator(".cf-movie").locator("video");
        await video.waitFor({timeout:5000});
        await video.evaluate(v=>new Promise((resolve,reject)=>{
          const timer=setTimeout(()=>reject(Error("Нет воспроизведения")),12000);
          const check=()=>{if(v.currentTime>0.6){clearTimeout(timer);v.removeEventListener("timeupdate",check);resolve();}};
          v.addEventListener("timeupdate",check);check();
        }));
        const decoded=await video.evaluate(v=>v.getVideoPlaybackQuality().totalVideoFrames);
        const log=await page.evaluate(()=>window.log);
        assert(decoded>0&&log.includes("pull")&&log.includes("flow"));
        assert.equal(log.filter(k=>k==="index").length,expected);
        assert(!log.includes("primeIndex")&&!log.includes("denied"));
        assert.deepEqual(errors,[]);
        console.log(JSON.stringify({profile,width,engine:engine.name(),decoded,background:cold?0:1,foreground:cold?expected:0}));
      }catch(e){console.error(profile,errors,await page.evaluate(()=>window.log?.slice(-18)));throw e;}
      finally{await page.close();}
    }));
  }finally{await browser.close();}
}
