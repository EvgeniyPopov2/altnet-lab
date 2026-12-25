// Real AltNet UI, verified CAR slices, MSE and decoder. Only the record transport is replaced.
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {parseArgs} from "node:util";
import {chromium,firefox} from "playwright";
import {register} from "./qa-accounts.mjs";
const {values:{url,hd}}=parseArgs({options:{url:{type:"string"},hd:{type:"boolean"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
const files=["music","video"].map(kind=>{
  const [data]=JSON.parse(execFileSync(process.execPath,["tests/movie-fixture.mjs","--continuity",...(kind==="music"?["--song"]:hd?["--hd"]:[])],{windowsHide:true,maxBuffer:32000000}));
  return {kind,data};
});

async function play(browser,file){
  const p=await browser.newPage({viewport:{width:browser.browserType()===chromium?1440:390,height:900}});
  try{
    p.setDefaultTimeout(16000);
    const errors=[];
    p.on("pageerror",e=>errors.push(e.message));
    await p.route(/^https?:/,async route=>{
      const location=new URL(route.request().url());
      if(location.origin!==new URL(url).origin){
        if(!/^(ff|gc)\.kis\.v2\.scr\.kaspersky-labs\.com$/.test(location.hostname))errors.push(location.hostname);
        return route.abort();
      }
      if(!["/src/screens/VideoHub.tsx","/src/screens/OfflineMusic.tsx","/src/core/sites/movieLibrary.ts","/src/components/DownloadCenter.tsx","/src/core/sites/downloadQueue.ts"].includes(location.pathname))return route.continue();
      const response=await route.fetch();
      return route.fulfill({response,body:(await response.text()).replaceAll("workspaceRecords()","window.testRecords")});
    });
    await p.addInitScript(()=>window===window.top&&localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]'));
    await p.goto(url+"admin#section/profile");
    await p.locator("[data-identity-state=absent]").waitFor();
    await p.evaluate(()=>{
      window.testRecords={linuxSites:true,batch:async()=>[{profile:"anon",ticket:1,limit:0,incoming:0,outgoing:0,paused:false,call:false,items:[],
        resources:{cpu:10,battery:80,draining:false,free:2**30,link:"stable",flags:[],limit:0,hold:false,full:false}}]};
    });
    await register(p,[]);
    await p.locator("[data-identity-state=unlocked]").waitFor();
    // Cross a real 256 KiB boundary in both media formats, even after prefetch.
    const cutAt=file.kind==="music"?7:14;
    const address=await p.evaluate(async({data,kind,cutAt})=>{
      const {makeMovie}=await import("/src/core/sites/movieLibrary.ts");
      const {mergeVolumes}=await import("/src/core/sites/film.ts");
      const file=new File([Uint8Array.from(atob(data),x=>x.charCodeAt(0))],"test.webm",{type:kind==="music"?"audio/webm":"video/webm"});
      const plan=await makeMovie("Проверка потока",[file],()=>{},new AbortController().signal);
      const store=new Map();
      for(const [key,read] of plan.parts)store.set(key,(await read()).slice().buffer);
      const stats=window.stats={requests:[],failures:0,after:0,invalid:0};
      let cut,position=0;
      addEventListener("message",e=>{
        if(e.data?.type!=="altnet.stage-state")return;
        position=e.data.at;
        if(!cut&&position>=cutAt){cut=performance.now();stats.cutAt=+position.toFixed(2);}
      });
      const status=window.testRecords.batch;
      window.testRecords.batch=async(bucket,[{cid,volume,profile,select}])=>{
        if(bucket==="media-storage")return status();
        if(bucket!=="site-transport"||profile!=="anon"||cid!==plan.root||
          (volume&&(!store.has(volume)||!select?.length||select.length>2))){stats.invalid++;throw Error("Запрос вне записи или профиля");}
        if(!volume)return [plan.car.slice().buffer];
        stats.requests.push(+position.toFixed(1));
        if(cut&&performance.now()-cut<16000){stats.failures++;throw Error("Нет связи");}
        if(cut)stats.after++;
        return [await mergeVolumes([store.get(volume)],volume,select)];
      };
      location.hash="#section/"+kind;
      return "ipfs://"+plan.root;
    },{...file,cutAt});
    await p.locator("[data-video-link]").click();
    await p.locator("[data-video-address]").fill(address);
    await p.locator("[data-video-address]").press("Enter");
    await p.locator('.deck-main[aria-label="Пауза"]').waitFor();
    const player=p.frameLocator(".cinema-deck iframe").locator("video");
    const result=await player.evaluate(async (v,cutAt)=>{
      const ctx=new AudioContext(),meter=ctx.createAnalyser();
      // Tap the decoded track. Redirecting playback through AudioContext changes
      // the media clock and dropped-frame counters on headless Windows.
      const copy=(v.captureStream||v.mozCaptureStream).call(v);
      ctx.createMediaStreamSource(copy).connect(meter);
      await ctx.resume();
      const samples=new Float32Array(meter.fftSize);
      const start=performance.now();
      let audio=0,clock=0,frame=0,last=0,prev=0;
      const stats={silence:0,stall:0,frozen:0,signal:0,reserve:0,waits:0,presented:0};
      const tick=(now,meta)=>{
        if(meta.mediaTime>=2){
          if(frame)stats.frozen=Math.max(stats.frozen,Math.round(now-frame));
          frame=now;
          stats.presented=meta.presentedFrames;
        }
        v.requestVideoFrameCallback(tick);
      };
      if(v.videoHeight)v.requestVideoFrameCallback(tick);
      v.addEventListener("waiting",()=>stats.waits++);
      while(v.currentTime<52 && performance.now()-start<65000){
        await new Promise(r=>setTimeout(r,100));
        const now=performance.now(),at=v.currentTime;
        if(at<2)continue;
        if(!stats.reserve&&at>=cutAt)stats.reserve=+(v.buffered.end(0)-at).toFixed(2);
        meter.getFloatTimeDomainData(samples);
        const rms=Math.sqrt(samples.reduce((s,n)=>s+n*n,0)/samples.length);
        if(rms>.003)stats.signal++;
        if(!audio||rms>.003)audio=now;
        if(!clock||at>prev)clock=now;
        stats.silence=Math.max(stats.silence,Math.round(now-audio));
        stats.stall=Math.max(stats.stall,Math.round(now-clock));
        prev=at;last=now;
      }
      const {totalVideoFrames:frames,droppedVideoFrames:dropped}=v.getVideoPlaybackQuality();
      copy.getTracks().forEach(track=>track.stop());
      await ctx.close();
      if(!frames)delete stats.frozen;
      return {...stats,height:v.videoHeight,frames,dropped,time:+prev.toFixed(2),elapsed:Math.round(last-start)};
    },cutAt,{timeout:75000});
    const stats=await p.evaluate(()=>window.stats);
    console.log(JSON.stringify({engine:browser.browserType().name(),kind:file.kind,...stats,...result,errors}));
    assert.deepEqual(errors,[]);
    assert.equal(stats.invalid,0);
    assert.ok(stats.failures>0&&stats.after>0);
    assert.ok(result.time>=52&&result.signal>400&&result.silence<500&&result.stall<500&&result.waits===0);
    if(file.kind==="video"){
      assert.equal(result.height,hd?720:360);
      assert.ok(result.frames-result.dropped>1150&&result.presented>1100&&result.frozen<500);
    }
  }finally{await p.context().close();}
}
const runs=await Promise.all([chromium,firefox].map(async engine=>{
  const browser=await engine.launch();
  try{
    const results=[];
    for(const file of files)results.push(...await Promise.allSettled([play(browser,file)]));
    return results;
  }
  finally{await browser.close();}
}));
for(const result of runs.flat())if(result.status==="rejected"){console.error(result.reason);process.exitCode=1;}
