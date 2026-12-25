// Real AltNet UI, verified CAR slices, MSE and decoder. Only the record transport is replaced.
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {parseArgs} from "node:util";
import {chromium,firefox} from "playwright";
import {register} from "./qa-accounts.mjs";
const {values:{url,hd,height,hardware,adaptive}}=parseArgs({options:{
  url:{type:"string"},hd:{type:"boolean"},height:{type:"string"},hardware:{type:"boolean"},adaptive:{type:"boolean"},
}});
const lines=Number(height??(hd?720:360));
assert.ok([360,720,1080,2160].includes(lines));
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
const files=(adaptive||height?["video"]:["music","video"]).map(kind=>{
  const mode=adaptive?"--adaptive":({720:"--hd",1080:"--full-hd",2160:"--uhd"})[lines];
  const params=kind==="music"?["--song"]:[...(adaptive||lines>720?["--vp9"]:[]),...(mode?[mode]:[])];
  const data=JSON.parse(execFileSync(process.execPath,["tests/movie-fixture.mjs","--continuity",...params],{windowsHide:true,maxBuffer:112000000}));
  return {kind,tracks:data.map(s=>Buffer.from(s,"base64"))};
});

async function play(browser,file){
  const p=await browser.newPage({viewport:{width:browser.browserType()===chromium?1440:390,height:900}});
  try{
    p.setDefaultTimeout(35000);
    const decoder={};
    const timeout=setTimeout(()=>void p.close().catch(()=>{}),155000);
    p.once("close",()=>clearTimeout(timeout));
    if(browser.browserType()===chromium){
      const session=await p.context().newCDPSession(p);
      session.on("Media.playerPropertiesChanged",({properties})=>{
        for(const {name,value} of properties){
          if(["kVideoDecoderName","kIsPlatformVideoDecoder","kIsVideoDecryptingDemuxerStream"].includes(name))decoder[name]=value;
        }
      });
      await session.send("Media.enable");
    }
    const errors=[];
    p.on("pageerror",e=>errors.push(e.message));
    await p.route(/^https?:/,async route=>{
      const location=new URL(route.request().url());
      if(location.origin!==new URL(url).origin){
        if(!/^(ff|gc)\.kis\.v2\.scr\.kaspersky-labs\.com$/.test(location.hostname))errors.push(location.hostname);
        return route.abort();
      }
      const fixture=location.pathname.match(/^\/tests\/controlled-track-(\d)\.webm$/);
      if(fixture)return route.fulfill({contentType:"video/webm",body:file.tracks[Number(fixture[1])]});
      if(!["/src/screens/VideoHub.tsx","/src/screens/OfflineMusic.tsx","/src/core/sites/movieLibrary.ts","/src/components/DownloadCenter.tsx","/src/core/sites/downloadQueue.ts"].includes(location.pathname))return route.continue();
      const response=await route.fetch();
      return route.fulfill({response,body:(await response.text()).replaceAll("workspaceRecords()","window.testRecords")});
    });
    await p.addInitScript(()=>window===window.top&&localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]'));
    if(browser.browserType()===firefox&&file.kind==="music")await p.addInitScript(()=>{
      document.addEventListener("loadstart",event=>{
        const v=event.target;
        if(v.mozCaptureStream&&v.classList.contains("an-stage"))window.musicOutput=v.mozCaptureStream();
      },true);
    });
    await p.goto(url+"admin#section/profile");
    await p.locator("[data-identity-state=absent]").waitFor();
    await p.evaluate(()=>{
      window.testRecords={linuxSites:true,batch:async()=>[{profile:"anon",ticket:1,limit:0,incoming:0,outgoing:0,paused:false,call:false,items:[],
        resources:{cpu:10,battery:80,draining:false,free:2**30,link:"stable",flags:[],limit:0,hold:false,full:false}}]};
    });
    await register(p,[]);
    await p.locator("[data-identity-state=unlocked]").waitFor();
    // Cross a real 256 KiB boundary in both media formats, even after prefetch.
    const cutAt=file.kind==="music"?7:adaptive?15:14;
    const address=await p.evaluate(async({size,kind,cutAt})=>{
      const {makeMovie}=await import("/src/core/sites/movieLibrary.ts");
      const {mergeVolumes}=await import("/src/core/sites/film.ts");
      const media=await Promise.all(Array.from({length:size},async(_,i)=>{
        const raw=await fetch("/tests/controlled-track-"+i+".webm");
        return new File([await raw.blob()],"test"+i+".webm",{type:kind==="music"?"audio/webm":"video/webm"});
      }));
      const plan=await makeMovie("Проверка потока",media,()=>{},new AbortController().signal);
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
    },{kind:file.kind,size:file.tracks.length,cutAt});
    await p.locator("[data-video-link]").click();
    await p.locator("[data-video-address]").fill(address);
    await p.locator("[data-video-address]").press("Enter");
    await p.locator('.deck-main[aria-label="Пауза"]').waitFor();
    const player=p.frameLocator(".cinema-deck iframe").locator("video");
    // Пользовательская активация в том же документе для измерителя Web Audio.
    const menu=p.frameLocator(".cinema-deck iframe").getByRole("combobox",{name:"Скорость"});
    if(browser.browserType()===chromium)await menu.evaluate(el=>el.addEventListener("pointerdown",()=>{
      window.meterContext=new AudioContext();
      void window.meterContext.resume();
    },{once:true}));
    await menu.click();
    await menu.press("Escape");
    const result=await player.evaluate(async (v,{cutAt,adaptive})=>{
      const ctx=window.meterContext,meter=ctx?.createAnalyser();
      // Tap the decoded track. Redirecting playback through AudioContext changes
      // the media clock and dropped-frame counters on headless Windows.
      const copy=window.musicOutput||(v.captureStream||v.mozCaptureStream).call(v);
      // Firefox на стенде без аудиоустройства не запускает граф AudioContext.
      // Проверяем ту же дорожку после декодирования в памяти, без вывода на диск.
      const recorder=!ctx?new MediaRecorder(new MediaStream(copy.getAudioTracks()),{mimeType:"audio/ogg;codecs=opus"}):null;
      const chunks=[];
      if(recorder){
        recorder.ondataavailable=e=>chunks.push(e.data);
        recorder.start();
      }else{
        ctx.createMediaStreamSource(copy).connect(meter);
        await Promise.race([ctx.resume(),new Promise((_,reject)=>setTimeout(()=>reject(Error("Измеритель звука не запустился")),5000))]);
      }
      const samples=new Float32Array(meter?.fftSize??0);
      const start=performance.now();
      let audio=0,clock=0,frame=0,last=0,prev=0;
      const changes=[];
      const resize=()=>changes.push({time:+v.currentTime.toFixed(2),height:v.videoHeight});
      resize();
      v.addEventListener("resize",resize);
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
      while(v.currentTime<(adaptive?72:52) && performance.now()-start<85000){
        await new Promise(r=>setTimeout(r,100));
        const now=performance.now(),at=v.currentTime;
        if(at<2)continue;
        if(!stats.reserve&&at>=cutAt)stats.reserve=+(v.buffered.end(0)-at).toFixed(2);
        if(!recorder){
          meter.getFloatTimeDomainData(samples);
          const rms=Math.sqrt(samples.reduce((s,n)=>s+n*n,0)/samples.length);
          if(rms>.003)stats.signal++;
          if(!audio||rms>.003)audio=now;
          stats.silence=Math.max(stats.silence,Math.round(now-audio));
        }
        if(!clock||at>prev)clock=now;
        stats.stall=Math.max(stats.stall,Math.round(now-clock));
        prev=at;last=now;
      }
      const {totalVideoFrames:frames,droppedVideoFrames:dropped}=v.getVideoPlaybackQuality();
      if(recorder){
        const stopped=new Promise(resolve=>recorder.onstop=resolve);
        recorder.stop();await stopped;
        const decoded=await new OfflineAudioContext(1,1,16000).decodeAudioData(await new Blob(chunks).arrayBuffer());
        const pcm=decoded.getChannelData(0);
        if(decoded.duration<(last-start)/1000-.5)throw Error("Неполная звуковая дорожка");
        let gap=0;
        for(let i=0;i+1600<=pcm.length;i+=1600){
          const rms=Math.sqrt(pcm.subarray(i,i+1600).reduce((s,n)=>s+n*n,0)/1600);
          if(rms>.003){stats.signal++;gap=0;}else gap+=100;
          stats.silence=Math.max(stats.silence,gap);
        }
      }
      copy.getTracks().forEach(track=>track.stop());
      await ctx?.close();
      if(!frames)delete stats.frozen;
      return {...stats,changes,height:v.videoHeight,frames,dropped,time:+prev.toFixed(2),elapsed:Math.round(last-start)};
    },{cutAt,adaptive},{timeout:95000});
    const stats=await p.evaluate(()=>window.stats);
    console.log(JSON.stringify({engine:browser.browserType().name(),kind:file.kind,decoder,...stats,...result,errors}));
    assert.deepEqual(errors,[]);
    assert.equal(stats.invalid,0);
    assert.ok(stats.failures>0&&stats.after>0);
    assert.ok(result.time>=(adaptive?72:52)&&result.signal>(adaptive?600:400)&&result.silence<500&&result.stall<500&&result.waits===0);
    if(file.kind==="video"){
      if(!adaptive)assert.equal(result.height,lines);
      else {
        const heights=result.changes.map(c=>c.height);
        assert.ok(heights.includes(1080)&&heights.slice(heights.indexOf(1080)+1).includes(360)&&heights.at(-1)===1080);
      }
      assert.ok(result.frames-result.dropped>(adaptive?1600:1150)&&result.presented>(adaptive?1550:1100)&&result.frozen<500);
    }
  }finally{await p.context().close();}
}
const runs=await Promise.all([chromium,firefox].map(async engine=>{
  const browser=await engine.launch(hardware&&engine===chromium?{channel:"chromium"}:{});
  try{
    const results=[];
    for(const file of files)results.push(...await Promise.allSettled([play(browser,file)]));
    return results;
  }
  finally{await browser.close();}
}));
for(const result of runs.flat())if(result.status==="rejected"){console.error(result.reason);process.exitCode=1;}
