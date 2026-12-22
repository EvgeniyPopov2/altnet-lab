import assert from "node:assert/strict";
import {build} from "esbuild";
import {chromium} from "playwright";

// Никакого доступа к реальным устройствам и запущенному профилю браузера.
const bundle=await build({stdin:{contents:`
  import {createRoot} from "react-dom/client";
  import Modal from "./src/components/settings/VoiceVideoSettingsModal";
  localStorage.setItem("altnet.settings.voiceVideo.v1.anon",JSON.stringify({allowVideoInAnon:true}));
  const root=createRoot(document.getElementById("app"));
  window.show = profile=>root.render(<Modal open profile={profile} onClose={()=>{}}/>);
  window.requests=[];
  Object.defineProperty(navigator,"mediaDevices",{value:{
    enumerateDevices:async()=>[],addEventListener(){},removeEventListener(){},
    async getUserMedia(opts) {
      if(opts.audio || !opts.video) throw new Error("unexpected capture");
      const stream=document.createElement("canvas").captureStream(5);
      window.requests.push(stream);
      return stream;
    }
  }});
  window.show("anon");`,resolveDir:process.cwd(),loader:"tsx"},
  jsx:"automatic",bundle:true,write:false,outdir:"output",define:{"process.env.NODE_ENV":'"production"'}});
const browser=await chromium.launch(process.env.DESIGN_BROWSER?{executablePath:process.env.DESIGN_BROWSER}:{});
try {
  for(const [width,height] of [[1440,900],[390,844]]) {
    const page=await browser.newPage({viewport:{width,height}});
    page.setDefaultTimeout(5000);
    await page.route("**/*",route=>route.fulfill({contentType:"text/html",body:'<div id="app"></div>'}));
    await page.goto("http://127.0.0.1/");
    await page.addStyleTag({content:bundle.outputFiles.find(f=>f.path.endsWith(".css")).text});
    await page.addScriptTag({content:bundle.outputFiles.find(f=>f.path.endsWith(".js")).text});
    const button=name=>page.getByRole("button",{name,exact:true});
    await button("Видео").click();
    const hint=page.getByText("Через Tor доступен голосовой звонок по приглашению");
    await hint.waitFor();
    assert.equal(await page.locator("video").count(),0);
    assert.equal(await page.evaluate(()=>window.requests.length),0);
    await page.evaluate(()=>window.show("fast"));
    await button("Давайте проверим").click();
    await page.waitForFunction(()=>window.requests[0]?.active);
    await page.evaluate(()=>window.show("anon"));
    await hint.waitFor();
    await page.waitForFunction(()=>!window.requests[0].active);
    await page.evaluate(()=>window.show("fast"));
    await button("Давайте проверим").waitFor();
    assert.equal(await page.evaluate(()=>window.requests.length),1);
    await page.close();
    console.log("OK",width,height);
  }
} finally { await browser.close(); }
