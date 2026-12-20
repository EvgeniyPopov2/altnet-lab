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
import QuickAccess from "./src/components/identity/QuickAccess";
import IdentityAccess,{BackupNotice} from "./src/components/identity/IdentityAccess";
import {setPrivacyProfile} from "./src/core/settings/profile";
import {SessionNotice} from "./src/components/identity/ReplicaSettings";
import {openMail} from "./src/core/mail/mailbox";
import {uid} from "./src/core/mail/organizer";
import {captureChannels,captureLink} from "./src/core/identity/deviceContent";
const root=createRoot(document.querySelector("#root"));
const me=()=>account.getSnapshot().profiles.fast;
const saved=kit=>root.render(<BackupNotice kit={kit} dismiss={()=>{}}/>);
window.lab={account,me,uid,captureChannels,captureLink,mail:()=>openMail('fast',me().id,me().deviceId,new AbortController().signal,()=>{}),open:async()=>{
 await setPrivacyProfile("fast");await account.initialize();
},devices:()=>root.render(<><SessionNotice persona={me()} profile="fast" open={()=>{}}/><IdentityDevices persona={me()} profile="fast"/></>),
 quick:()=>root.render(<QuickAccess setup closed={()=>root.render(<IdentityAccess locked saved={saved}/>)}/>),
 start:()=>root.render(<IdentityAccess locked={false} saved={saved}/>)};
`;
import {rawFixture} from "./raw-fixture.mjs";
const js=await build({stdin:{contents:fixture,loader:"tsx",resolveDir:root},platform:"browser",bundle:true,jsx:"automatic",
 write:false,define:{"process.env.NODE_ENV":'"production"'},loader:{".css":"empty"},plugins:[rawFixture]});
const secret=()=>randomBytes(18).toString("hex");
const field=(p,k)=>p.locator('[name="'+k+'"]');
const submit=(p,k)=>p.locator('[data-identity-action="enroll-'+k+'"]').click();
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
 const [a,b]=await Promise.all([page(),page()]);
 const password=secret();
 const owner=await a.evaluate(async password=>{
    const {account,me,devices}=window.lab;
    await account.register({name:"Север",fastName:"Лёд",callsign:"СК",fastCallsign:"ЛД",password,deviceName:"Компьютер"});
    devices();return me().id;
 },password);
 await b.evaluate(()=>window.lab.start());
 await b.locator("[data-identity-open=enroll]").click();
 await field(b,"deviceName").fill("Ноутбук");
 for(const name of ["password","confirmPassword"])await field(b,name).fill(password);
 await submit(b,"create");
 await a.locator("summary").filter({hasText:"Подтвердить новое устройство"}).click();
 const camera=browser.browserType().name()==="chromium"&&width===360;
 async function frames(p,step){
  const area=p.locator("[data-device-qr="+step+"]");
  await area.locator("summary").click();
  const data=[];
  for(let i=1;;i++){
    const img=area.locator('img[data-part="'+i+'"]');
    await img.waitFor();
    data.push(await img.getAttribute("src"));
    if(i===Number(await img.getAttribute("data-count")))break;
    await area.locator("[data-qr-next]").click();
  }
  await fits(p);await area.locator("summary").click();return data.reverse();
 }
 async function scan(p,button,images){
  await p.evaluate(images=>{
    const canvas=document.createElement("canvas");
    const ctx=canvas.getContext("2d");
    let timer;
    navigator.mediaDevices.getUserMedia=async req=>{
      if(req.audio)throw Error();
      const parts=await Promise.all(images.map(async src=>{const img=new Image();img.src=src;await img.decode();return img;}));
      canvas.width=Math.max(...parts.map(p=>p.width));canvas.height=canvas.width;
      const stream=canvas.captureStream(12);
      window.track=stream.getVideoTracks()[0];let i=0;
      timer=setInterval(()=>{
        if(window.track.readyState==="ended"){clearInterval(timer);return;}
        ctx.fillStyle="#fff";ctx.fillRect(0,0,canvas.width,canvas.height);ctx.drawImage(parts[i++%parts.length],0,0);
      },450);
      return stream;
    };
  },images);
  await button.click();
  try{await p.waitForFunction(()=>window.track?.readyState==="ended",undefined,{timeout:35000});}
  catch(e){console.error(await p.evaluate(()=>[window.track?.readyState,document.querySelector("video")?.videoWidth,document.querySelector("[data-device-reader] [role=status]")?.textContent,document.querySelector(".id-camera [role=alert]")?.textContent]));throw e;}
 }
 async function transfer(from,to,step,key,manual){
  const data=await frames(from,step);
  const target=to.locator("[data-device-reader="+step+"]");
  if(camera)await scan(to,target.getByText("Сканировать камерой"),data);
  else await target.locator("input").setInputFiles(data.map((src,i)=>({name:i+".png",mimeType:"image/png",buffer:Buffer.from(src.split(",")[1],"base64")})));
  await target.getByText("QR-код прочитан.",{exact:true}).waitFor();
  if(camera){
    if(step==="request")await from.getByText("Показать секретный код",{exact:true}).click();
    await from.getByText("Показать отдельный QR для сверки").click();
    const img=from.locator('img[alt="Личная сверка"]');
    await img.waitFor();
    const area=field(to,key).locator("../..");
    await scan(to,area.getByText("Сканировать камерой"),[await img.getAttribute("src")]);
    await area.locator('input[type="checkbox"]').check();
    await from.getByText("Скрыть",{exact:true}).last().click();
  }else await field(to,key).fill(manual);
  return data.length;
 }
 const req=await transfer(b,a,"request","secretCode",await output(b,"pairingCode"));
 await submit(a,"preview");
 await a.locator('form:has([data-identity-action=enroll-approve]) input[type=checkbox]').check();
 await submit(a,"approve");
 await b.getByText("У меня есть ответ",{exact:true}).click();
 const res=await transfer(a,b,"response","expectedFastFingerprint",owner);
 await field(b,"password").fill(password);
 await submit(b,"finish");
 await b.waitForFunction(()=>!!window.lab.account.getSnapshot().profiles);
 for(const p of [a,b]){
  await p.evaluate(()=>window.lab.devices());
  await p.locator("[data-space-switch]").click();
  await p.locator("[data-space-switch]:checked").waitFor();
  await p.waitForFunction(async()=>(await window.lab.account.deviceSpace("fast")).enabled);
  await p.locator("[data-media-switch]").click();
  await p.locator("[data-media-switch]:checked").waitFor();
  await p.waitForFunction(async()=>(await window.lab.account.deviceSpace("fast")).media);
  await fits(p);
 }
 const [aId,bId]=await Promise.all([a,b].map(p=>p.evaluate(()=>window.lab.me().deviceId)));
 assert(aId!==bId&&await b.evaluate(owner=>window.lab.me().id===owner,owner));
 await a.evaluate(async()=>{
   const mail=await window.lab.mail();
   await window.lab.account.deviceSpace("fast",(s,d)=>window.lab.captureChannels(s,d,{hosted:[{
     tag:"c1234567890abcde",channels:[{id:1,name:"Анонсы",min:"reader"}],
     posts:[{id:1,author:"Север",channel:1,text:"Утром встреча в студии"},{id:2,author:"Юг",channel:1,text:"Буду"}]}],inbox:[]},
     window.lab.me().id,()=>"Радиостанция"));
   await window.lab.account.deviceSpace("fast",(s,d)=>window.lab.captureLink(s,d,{
     id:"a".repeat(64),contact:"c".repeat(64),device:"b".repeat(64),sent:false,kind:"film",
     cid:"cidv1-sha256-"+"d".repeat(64),scope:["c1234567890abcde",window.lab.me().id,d,1,1,1].join(":"),
     caption:"Утром в студии",size:2*1024**3,expires:Date.now()+86400000},"A".repeat(43)));
   await mail.saveDraft({key:window.lab.uid(),updated:Date.now(),address:"",device:"",subject:"Проект",text:"Во вторник"});
   await mail.configure({...mail.snapshot().settings,snippets:false});
 });
 async function pass(from,to,by,id){
   const pkt=await from.evaluate(id=>window.lab.account.prepareOwnDevicePacket("fast",id),id);
   await to.evaluate(({by,pkt})=>window.lab.account.receiveOwnDevicePacket("fast",by,pkt),{by,pkt});
 }
 await pass(b,a,bId,aId);await pass(a,b,aId,bId);
 assert(await b.evaluate(async()=>{
   const mail=await window.lab.mail();
   await mail.syncDevices();
   const s=mail.snapshot();return s.drafts[0]?.text==="Во вторник"&&!s.settings.snippets;
 }));
 const rooms=b.locator("[data-copied-channels]");
 await rooms.locator("summary").first().click();
 await rooms.locator("input").fill("утром");
 await rooms.getByText(/Утром встреча/).waitFor();
 assert.equal(await rooms.getByText("Буду").count(),0);
 await rooms.getByRole("button",{name:"Смотреть"}).waitFor();
 await rooms.getByRole("button",{name:"Сохранить"}).waitFor();
 await fits(b);
 assert(await rooms.locator("[data-linked-file]").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
 if(browser.browserType().name()==="chromium")await rooms.screenshot({path:join(out,"channels-"+width+".png")});
 await a.locator("[data-login-alert]").getByText("Понятно").click();
 await a.locator("[data-login-alert]").waitFor({state:"detached"});
 await a.locator("[data-exchange-options]").click();
 await a.locator(".id-device-sync[open]").waitFor();
 await a.getByRole("button",{name:"Отозвать Ноутбук"}).click();
 await a.locator("form:has([data-identity-action=revoke-pair]) input[type=checkbox]").check();
 await a.locator("[data-identity-action=revoke-pair]").click();
 await a.waitForFunction(id=>window.lab.me().devices.find(d=>d.id===id).revoked,bId);
 await b.evaluate(()=>window.lab.quick());
 const pin=String(100000+randomBytes(4).readUInt32LE()%900000);
 const form=b.locator('[data-quick-method="pin"]');
 await field(form,"password").fill(password);
 for(const name of ["pin","repeat"])await field(form,name).fill(pin);
 await form.locator("button").click();
 await b.locator("[data-screen-lock]").waitFor();
 await fits(b);
 await b.locator("[data-screen-lock]").click();
 if(browser.browserType().name()==="chromium")await b.locator(".id-panel").screenshot({path:join(out,"quick-"+width+".png")});
 await field(form,"pin").fill(pin+"1");
 await form.locator("button").click();
 await b.getByText(/Осталось попыток/).waitFor();
 await field(form,"pin").fill(pin);await form.locator("button").click();
 await b.waitForFunction(()=>window.lab.account.getSnapshot().status==="unlocked");
 assert.equal(await b.evaluate(()=>window.lab.me().deviceId),bId);
 if(camera){
   const cdp=await b.context().newCDPSession(b);
   await cdp.send("WebAuthn.enable");
   await cdp.send("WebAuthn.addVirtualAuthenticator",{options:{protocol:"ctap2",ctap2Version:"ctap2_1",
     transport:"internal",hasResidentKey:true,hasUserVerification:true,isUserVerified:true,hasPrf:true,hasHmacSecret:true,
     automaticPresenceSimulation:true}});
   await b.evaluate(()=>window.lab.quick());
   await b.locator(".id-quick summary").click();
   const bio=b.locator('[data-quick-method="bio"]');
   await field(bio,"password").fill(password);await bio.locator("button").click();
   await b.waitForFunction(()=>window.lab.account.quickStatus().bio);
   await b.locator("[data-screen-lock]").click();
   await bio.locator("button").click();
   await b.waitForFunction(()=>window.lab.account.getSnapshot().status==="unlocked");
   console.log("Virtual platform authenticator PRF OK");
 }
 assert.equal(errors.length,0);
 await Promise.all([a.context().close(),b.context().close()]);
 console.log(camera?"video frames":"PNG",req,res);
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
