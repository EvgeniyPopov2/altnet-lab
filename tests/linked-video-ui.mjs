// Disposable browser. Real keys, sealed device sync and playback. In-memory transport,
// preview replies keyed by the exact input digest from linked-video-fixture.py.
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
import {captureLink} from "./src/core/identity/deviceContent";
import {PART,fileDigest} from "./src/core/identity/attachmentCrypto";
import LinkedDownload from "./src/components/identity/LinkedDownload";
function client(){
 let account=null;
 return new AccountService({read:async()=>structuredClone(account),write:async(revision,next,signal)=>{
   signal.throwIfAborted();if(revision!==(account?.revision??0))throw Error();account=structuredClone(next);
 }},undefined,()=>"fast");
}
window.run=async(source,clips)=>{
 window.BroadcastChannel=undefined;
 const a=client(),b=client(),peer=client();
 const password=crypto.randomUUID();
 const opts={name:"Profile",callsign:"T",fastName:"Reader",fastCallsign:"N",password,deviceName:"Source"};
 const me=c=>c.getSnapshot().profiles.fast;
 const id=c=>me(c).deviceId;
 await a.register(opts);await peer.register(opts);
 const q=await b.createEnrollment({password,deviceName:"Second"});
 const reply=await a.approveEnrollment(q.request,q.pairingCode);
 await b.finishEnrollment(q.pending,password,reply,me(a).id);
 await peer.trustContact("fast",await a.exportCard("fast"),me(a).id);
 for(const c of [a,b]){
   await c.trustContact("fast",await peer.exportCard("fast"),me(peer).id);
   await c.deviceSpace("fast",s=>{s.media=s.enabled=true;});
 }
 const data=Uint8Array.from(atob(source),c=>c.charCodeAt(0));
 const box=peer.fileContact("fast",me(a).id,id(a)).box;
 const writer=await box.writer(data.length,await fileDigest(data),"film");
 const parts=[];
 for(let i=0;i<data.length;i+=8*PART){
   const buf=await writer.encrypt(data.slice(i,i+8*PART));
   for(let j=0;j<buf.byteLength;j+=PART+16)parts.push(buf.slice(j,j+PART+16));
 }
 const {meta,contentKey}=await a.fileContact("fast",me(peer).id,id(peer)).box.link(writer.id,writer.header,false);
 await a.deviceSpace("fast",(s,by)=>captureLink(s,by,{...meta,sent:false,device:id(peer),contact:me(peer).id,scope:"dm",caption:"Тест"},contentKey));
 for(const [x,y] of [[b,a],[a,b]])await y.receiveOwnDevicePacket("fast",id(x),await x.prepareOwnDevicePacket("fast",id(y)));
 const f=(await b.deviceSpace("fast")).files[0];
 if(!f.linked||f.parts||f.contentKey||f.grant)throw Error();
 for(const k of ["getSnapshot","linkedRead","fileContact"])accountService[k]=b[k].bind(b);
 const stats=window.stats={total:parts.length,pulls:[],scans:0};
 let buffers=[],clean;
 window.fixtureRecords={linuxSites:true,batch:async (bucket,[{key,value:v}])=>{
   if(bucket!=="contact-attachments")throw Error();
   if(key==="pull"&&v.grant&&!v.keeper&&v.id===f.id&&v.device===id(peer)){
     const arr=parts.slice(v.part,v.part+(v.span??1));
     for(let i=0;i<arr.length;i++)stats.pulls.push(v.part+i);
     return [await new Blob(arr).arrayBuffer()];
   }
   if(key!=="flow")throw Error();
   switch(v.phase){
    case "open":case "close":return [true];
    case "write":buffers.push(v.bytes);return [true];
    case "poll":{
      const hash=await fileDigest(new Uint8Array(await new Blob(buffers).arrayBuffer()));
      buffers=[];
      const body=clips[hash.slice(13)];
      if(!body)throw Error("Unchecked clip");
      clean=Uint8Array.from(atob(body),c=>c.charCodeAt(0));stats.scans++;
      return [{size:clean.length}];
    }
    case "read":{const buf=clean.slice(0,8*PART);clean=clean.slice(buf.length);return [buf.buffer];}
    default:throw Error();
   }
 }};
 createRoot(document.querySelector("main")).render(<LinkedDownload file={f} profile="fast"/>);
};`;
const js=await build({stdin:{contents:fixture,loader:"tsx",resolveDir:root},platform:"browser",bundle:true,jsx:"automatic",
 write:false,define:{"process.env.NODE_ENV":'"production"'},loader:{".css":"empty"},plugins:[rawFixture,{
 name:"test-only",setup(b){
 b.onResolve({filter:/nativeWorkspaceRecords$/},args=>({path:args.path,namespace:"test"}));
 b.onLoad({filter:/.*/,namespace:"test"},()=>({contents:"export function workspaceRecords(){return window.fixtureRecords}"}));
 }}]});
const assets=join(out,"dist","assets");
const css=readFileSync(join(assets,readdirSync(assets).find(n=>/^index-.*\.css$/.test(n))),"utf8");
const mode=process.argv[3]??"test";
const folder=join(out,({mkv:"media-fixture1",avi:"media-fixture2",mp3:"media-fixture3"})[mode]??"fixture");
const clips=Object.fromEntries(readdirSync(folder).filter(n=>n.endsWith(".webm")).map(n=>
 [n.slice(0,64),readFileSync(join(folder,n)).toString("base64")]));
const film=readFileSync(join(folder,mode+".film")).toString("base64");
const report=[];
for(const engine of [chromium,firefox]){
 const browser=await engine.launch({headless:true});
 const page=await browser.newPage({viewport:{width:engine===chromium?412:970,height:760}});
 try{
  page.setDefaultTimeout(16000);
  await page.route("**/*",route=>route.request().url()==="https://video.test/"?
    route.fulfill({contentType:"text/html",body:'<!doctype html><html><body class="altnet-client-layout"><main style="width:94%;margin:12px auto"></main></body></html>'}):route.abort());
  if(mode==="mkv")await page.addInitScript(()=>{
    if(typeof SourceBuffer==="undefined")return;
    const append=SourceBuffer.prototype.appendBuffer;
    SourceBuffer.prototype.appendBuffer=function(bytes){
      const result=append.call(this,bytes);
      if(bytes.byteLength)window.lastTestSegment=new Uint8Array(bytes).slice();
      return result;
    };
  });
  await page.goto("https://video.test/");
  await page.addStyleTag({content:css});
  await page.addScriptTag({content:js.outputFiles[0].text});
  await page.evaluate(([src,clips])=>window.run(src,clips),[film,clips]);
  await page.getByRole("button",{name:"Смотреть"}).click();
  const inner=page.frameLocator("iframe");
  await page.waitForFunction(()=>window.stats.scans>0);
  const video=inner.locator("video");
  await video.evaluate(async el=>{el.muted=true;await el.play()},{},{timeout:20000});
  const ready=async t=>{
   for(let n=0;n<100;n++){
    if(await video.evaluate((v,t)=>v.currentTime>t&&v.readyState>=2&&(v.videoWidth>0||document.body.classList.contains("music")),t))return;
    await page.waitForTimeout(120);
   }
   throw Error("No decoded frames");
  };
  await ready(.1);
  if(mode==="mkv"||mode==="avi"){
    const quality=inner.getByLabel("Качество видео");
    if(mode==="mkv"){
      // Снимаем реальные фрагменты на входе декодера, чтобы сверить звук до и после выбора.
      const capture=async()=>Buffer.from(await video.evaluate(()=>{
        let raw="";
        const a=window.lastTestSegment;
        for(let i=0;i<a.length;i+=16000)raw+=String.fromCharCode(...a.subarray(i,i+16000));
        return btoa(raw);
      }),"base64");
      const first=await capture();
      await inner.getByLabel("Звуковая дорожка").selectOption("1");
      await page.waitForFunction(()=>window.stats.scans>=2);
      await ready(.25);
      const second=await capture();
      assert(first.length&&second.length&&!first.equals(second));
      for(const [i,sample] of [first,second].entries())
        writeFileSync(join(out,"tone-"+engine.name()+"-"+i+".webm"),sample);
      await inner.getByLabel("Субтитры").selectOption("0");
      await page.waitForFunction(()=>window.stats.scans>=4);
      await ready(.4);
      assert(await video.evaluate(v=>Array.from(v.textTracks).some(t=>t.mode==="showing"&&Array.from(t.cues).some(c=>c.text.includes("Эфир AltNet")))));
    }
    await quality.selectOption(mode==="mkv"?"4":"3");
    await page.waitForFunction(n=>window.stats.scans>=n,mode==="mkv"?5:2);
    await ready(.5);
    const height=mode==="mkv"?2160:1080;
    for(let i=0;i<80&&await video.evaluate(el=>el.videoHeight)!==height;i++)await page.waitForTimeout(120);
    assert.equal(await video.evaluate(v=>v.videoHeight),height);
    await inner.getByLabel("Скорость").selectOption("3");
    assert.equal(await video.evaluate(v=>v.playbackRate),1.25);
  }else{
    await video.evaluate(el=>{el.currentTime=16.2;});
    await ready(16.3);
  }
  const state=await video.evaluate(el=>({width:el.videoWidth,height:el.videoHeight,time:el.currentTime,duration:el.duration}));
  await page.locator("[data-linked-file]").screenshot({path:join(out,"playing-"+mode+"-"+engine.name()+".png")});
  const stats=await page.evaluate(()=>window.stats);
  assert(stats.scans>=2&&(mode!=="test"||new Set(stats.pulls).size<stats.total));
  await page.getByRole("button",{name:"Закрыть просмотр"}).click();
  await page.locator("iframe").waitFor({state:"detached"});
  report.push({engine:engine.name(),state,stats});
  console.log(report.at(-1));
 }catch(e){
  await page.screenshot({path:join(out,mode+"-failure.png")});
  console.log(await page.evaluate(()=>[window.stats,document.querySelector('[role="status"]')?.textContent]));
  throw e;
 }finally{await browser.close();}
}
writeFileSync(join(out,mode==="test"?"linked-video.json":mode+"-play.json"),JSON.stringify(report,null,2));
