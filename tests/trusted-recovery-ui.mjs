// Отдельный контекст браузера и штатное хранилище для каждого устройства.
// Письма и личные аккаунты не используются, секреты в протокол не попадают.
import {createRequire} from "node:module";
import {resolve,join} from "node:path";
import {readFileSync,readdirSync} from "node:fs";
import assert from "node:assert/strict";
import {randomBytes} from "node:crypto";
const root=resolve("ui/altnet-ui");
const require=createRequire(join(root,"package.json"));
const {chromium,firefox}=require("playwright");
const {build}=require("esbuild");
const out=resolve(process.argv[2]);
const assets=join(out,"dist","assets");
const css=readFileSync(join(assets,readdirSync(assets).find(n=>/^index-.*\.css$/.test(n))),"utf8");
const fixture=`
import {createRoot} from "react-dom/client";
import {accountService as account} from "./src/core/identity/accountService";
import IdentityDevices from "./src/components/identity/IdentityDevices";
import IdentityAccess,{BackupNotice} from "./src/components/identity/IdentityAccess";
import {setPrivacyProfile} from "./src/core/settings/profile";
const root=createRoot(document.querySelector("#root"));
const me=()=>account.getSnapshot().profiles.fast;
const saved=kit=>root.render(<BackupNotice kit={kit} dismiss={()=>{}}/>);
window.lab={account,me,open:async()=>{
 await setPrivacyProfile("fast");await account.initialize();
},devices:()=>root.render(<IdentityDevices persona={me()} profile="fast"/>),
 start:()=>root.render(<IdentityAccess locked={false} saved={saved}/>)};
`;
import {rawFixture} from "./raw-fixture.mjs";
const js=await build({stdin:{contents:fixture,loader:"tsx",resolveDir:root},platform:"browser",bundle:true,jsx:"automatic",
 write:false,define:{"process.env.NODE_ENV":'"production"'},loader:{".css":"empty"},plugins:[rawFixture]});
const secret=()=>randomBytes(18).toString("hex");
const field=(p,k)=>p.locator('[name="'+k+'"]');
const submit=(p,k)=>p.locator('[data-identity-action="rescue-'+k+'"]').click();
const output=(p,k)=>p.locator('[data-identity-value="'+k+'"]').inputValue();
async function fits(page){
  assert(await page.locator(".id-panel").evaluate(p=>p.scrollWidth<=p.clientWidth+1&&p.getBoundingClientRect().right<=window.innerWidth+1));
}
async function test(browser,width,theme){
 const errors=[];
 const page=async()=>{
  const p=await browser.newPage({viewport:{width,height:830}});
  p.setDefaultTimeout(10000);
  p.on("pageerror",()=>errors.push("pageerror"));
  await p.route("**/*",route=>route.request().url()==="https://recovery.test/"?
   route.fulfill({contentType:"text/html",body:'<!doctype html><html data-appearance="'+theme+'"><body class="altnet-client-layout" data-appearance="'+theme+'"><div id="root" style="height:100vh;overflow:auto;max-width:760px;margin:auto;padding:12px"></div></body></html>'}):route.abort());
  await p.goto("https://recovery.test/");
  await p.addStyleTag({content:css});
  await p.addScriptTag({content:js.outputFiles[0].text});
  await p.evaluate(()=>window.lab.open());
  return p;
 };
 const [a,b,c]=await Promise.all([page(),page(),page()]);
 const password=secret(),second=secret(),next=secret(),phrase=[secret(),secret(),secret(),secret()].join(" ");
 const start=await a.evaluate(async password=>{
    const {account,me}=window.lab;
    const {recoveryCode}=await account.register({name:"Север",fastName:"Лёд",callsign:"СК",fastCallsign:"ЛД",password,deviceName:"Компьютер"});
    await account.setMailName("fast","arctic");
    return {recoveryCode,id:me().id};
 },password);
 const {request,pairingCode}=await b.evaluate(async password=>{
   const r=await window.lab.account.createEnrollment({password,deviceName:"Ноутбук"});
   window.lab.pending=r.pending;return {request:r.request,pairingCode:r.pairingCode};
 },second);
 const answer=await a.evaluate(({request,pairingCode})=>window.lab.account.approveEnrollment(request,pairingCode),{request,pairingCode});
 await b.evaluate(async({second,answer,id})=>{
   const {account,devices,pending}=window.lab;
   await account.finishEnrollment(pending,second,answer,id);devices();
 },{second,answer,id:start.id});
 await a.evaluate(()=>window.lab.devices());
 const setup=a.locator("[data-rescue-setup]");
 await setup.locator("summary").first().click();
 await field(setup,"helper0").selectOption({index:1});
 await fits(a);
 await field(setup,"password").fill(password);
 await field(setup,"recoveryCode").fill(start.recoveryCode);
 await field(setup,"phrase").fill(phrase);await field(setup,"repeat").fill(phrase);
 await submit(setup,"create");
 const packet=await output(a,"part-0");
 await fits(a);
 await a.context().close();
 const shelf=b.locator("[data-rescue-shelf]");
 await shelf.locator("summary").first().click();
 await field(shelf,"packet").fill(packet);await submit(shelf,"import");
 const saved=shelf.locator("[data-rescue-saved]");
 await saved.locator("summary").first().click();
 const owner=await saved.locator("[data-rescue-owner]").innerText();
 assert(owner===start.id);
 await c.evaluate(()=>window.lab.start());
 await c.locator("[data-identity-open=help]").click();
 await c.locator("[data-rescue-mode=contacts]").click();
 await c.locator("[data-rescue-mode=own]").click();
 await fits(c);
 if(browser.browserType().name()==="chromium")await c.locator(".id-panel").screenshot({path:join(out,"help-"+width+".png")});
 await field(c,"password").fill(next);await field(c,"confirmPassword").fill(next);
 await submit(c,"request");
 const ask=await output(c,"helpRequest");
 const check=await c.locator("[data-rescue-check]").innerText();
 await fits(c);
 await field(saved,"request").fill(ask);await field(saved,"check").fill(check);
 const consent=saved.locator("form").first();
 await field(consent,"password").fill(second);
 await consent.locator("input[type=checkbox]").check();
 await submit(saved,"approve");
 const reply=await output(saved,"answer");
 assert(!(await field(consent,"password").inputValue()));
 await fits(b);
 await field(c,"first").fill(reply);
 await field(c,"owner").fill(owner);
 await field(c,"password").fill(next);await field(c,"phrase").fill(phrase);
 await field(c,"deviceName").fill("Новое устройство");
 await c.locator("input[type=checkbox]").check();
 await submit(c,"finish");
 await c.locator("[data-identity-action=backup-done]").waitFor();
 const ok=await c.evaluate(async({next,owner})=>{
    const {account,me}=window.lab;
    account.lock();await account.unlock(next);
    return me().id===owner&&me().primary&&me().mailName==="arctic"&&me().devices.filter(d=>d.revoked).length===2;
 },{next,owner});
 assert(ok);assert.equal(errors.length,0);
 await Promise.all([b.context().close(),c.context().close()]);
}
for(const engine of [chromium,firefox]){
 const browser=await engine.launch({headless:true});
 try{
  for(const [width,theme] of [[360,"pulse"],[760,"folio"],[1280,"pulse"]]){
    await test(browser,width,theme);
    console.log(engine.name(),width,"OK");
  }
 }finally{await browser.close();}
}
