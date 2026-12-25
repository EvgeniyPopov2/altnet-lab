import {controlPlugin,mediaFixtureAssets} from "./qa-controls.mjs";
// Только синтетическая 48-секундная ALTVOD1-фикстура film из attachment-six-lab.py.
// Интерфейс, разбор, кэш и декодирование настоящие. Вместо сети и ClamAV здесь тестовые блоки.
import {build} from "esbuild";
import {readFile} from "node:fs/promises";
import {chromium,firefox} from "playwright";
import assert from "node:assert/strict";
const tracks=process.argv.includes("--tracks");
async function twoTracks(){
  const {execFileSync}=await import("node:child_process");
  const {mkdtemp,unlink,rmdir}=await import("node:fs/promises");
  const {join}=await import("node:path"),{tmpdir}=await import("node:os");
  const dir=await mkdtemp(join(tmpdir(),"altnet-tracks-")),file=join(dir,"test.webm");
  try{
    execFileSync(process.env.ALTNET_TEST_FFMPEG||"ffmpeg",["-nostdin","-loglevel","error",
      "-f","lavfi","-i","testsrc2=size=320x180:rate=24:duration=8",
      ...[440,880].flatMap(hz=>["-f","lavfi","-i","sine=frequency="+hz+":sample_rate=48000:duration=8"]),
      "-map","0:v","-map","1:a","-map","2:a","-c:v","libvpx","-g","48","-b:v","160k",
      "-deadline","realtime","-c:a","libopus","-b:a","48k",file],{windowsHide:true});
    const clip=await readFile(file);
    const subs=["<b>Первый</b>","Второй"].map(name=>Buffer.from("1\n00:00:00,000 --> 00:00:12,000\n"+name+"\n\n2\n00:00:12,000 --> 00:00:24,000\nФинал"));
    const index=Buffer.from(JSON.stringify({ms:24000,levels:[{height:180,sizes:Array(3).fill(clip.length)}],audio:2,subs:subs.map(s=>s.length)}));
    const prefix=Buffer.alloc(12);prefix.write("ALTVOD2\n");prefix.writeUInt32BE(index.length,8);
    return Buffer.concat([prefix,index,clip,clip,clip,...subs,Buffer.from([0])]);
  }finally{await unlink(file).catch(e=>{if(e.code!=="ENOENT")throw e;});await rmdir(dir);}
}
const fixture=tracks?await twoTracks():await readFile(process.env.ALTNET_TEST_FILM);
if(!tracks){
assert.equal(fixture.length,8400001);
assert.equal(fixture.toString("ascii",0,8),"ALTVOD1\n");
const header=JSON.parse(fixture.toString("utf8",12,12+fixture.readUInt32BE(8)));
assert.deepEqual(header.levels.map(l=>l.height),[120,180,240],"Use the three-quality 48 second test film");
}
const bundle=await build({stdin:{contents:`
import {createRoot} from "react-dom/client";
import {TransferList} from "./src/components/identity/ContactFiles";
import {privateFilm,previewSession} from "./src/core/identity/privateFilm";
import {PART} from "./src/core/identity/attachmentCrypto";
window.startFixture=(b64)=>{
  const raw=Uint8Array.from(atob(b64),s=>s.charCodeAt(0));
  window.reads=[]; window.parts=[]; window.stops=0;
  window.pendingIndex=false; window.early=false;
  window.opened=0; window.released=0; window.suspends=0;
  window.primes=0;
  window.stub=()=>({
    prepareVideoRoutes:async()=>{window.primes++;return [true,true]},
    list:async (kind,direct,offer)=>{
      if(kind!=="list")return [];
      const items=[{id:"fixture",size:raw.length,kind:"film",count:0}];
      if(innerWidth<800&&offer){
        window.pendingIndex=true;
        window.early=await offer(items.map(item=>({...item,partial:true})));
        window.pendingIndex=false;
      }
      return items;
    },
    watch:async item=>{
      if(window.pendingIndex||!!item.partial!==window.early)throw Error();
      const session=previewSession({
        async beginPreview(){window.opened++},
        async close(){window.released++}
      });
      const reader=privateFilm(raw.length,async(i,n)=>{
        window.reads.push([i,n]);
        await new Promise(resolve=>setTimeout(resolve,window.delay));
        return raw.slice(i*PART,n*PART).buffer;
      },async x=>x.slice(),()=>{},()=>{window.stops++;session.dispose()});
      return {...reader,suspend(){window.suspends++;session.suspend()},part:async(...a)=>{
        const part=await session.run(()=>reader.part(...a));
        window.parts.push([part.start,part.quality]);
        return part;
      }};
    }
  });
  createRoot(document.querySelector("#root")).render(
    <div className="cf cf-thread"><TransferList profile="fast" issuer="author" device="client" automatic thread /></div>);
};`,resolveDir:process.cwd(),loader:"tsx"},jsx:"automatic",platform:"browser",bundle:true,format:"iife",write:false,
  outdir:"test-output",loader:{".gif":"dataurl",".bin":"dataurl",".wasm":"dataurl"},plugins:[controlPlugin,mediaFixtureAssets,{name:"isolated-transfer",setup(b){
    b.onLoad({filter:/.*/},async a=>a.suffix==="?raw"?{loader:"text",contents:await readFile(a.path,"utf8")}:undefined);
    b.onResolve({filter:/\/fileTransfer$/},args=>args.importer.endsWith("ContactFiles.tsx")?{path:"stub",namespace:"fixture"}:undefined);
    b.onLoad({filter:/.*/,namespace:"fixture"},()=>({contents:"export const fileTransfer=(...a)=>window.stub(...a),helperDevices=()=>[];"}));
  }}]});
const slow=process.argv.includes("--slow");
const engine=process.argv.includes("--firefox")?firefox:chromium;
const browser=await engine.launch({args:engine===chromium?["--autoplay-policy=no-user-gesture-required"]:[],
  ...(engine===firefox?{firefoxUserPrefs:{"media.autoplay.default":0}}:{})});
try{
  for(const [width,height] of slow?[[390,844]]:[[390,844],[1280,800]]){
    const page=await browser.newPage({viewport:{width,height}});
    const errors=[],requests=[];
    page.on("pageerror",e=>errors.push(e.message));
    await page.route("**/*",route=>{
      if(route.request().url()==="http://127.0.0.1/")return route.fulfill({contentType:"text/html",body:
        '<!doctype html><meta charset="utf-8"><style>body{background:#12181e;color:#eef;font:14px system-ui;--an-ink:white;--an-line:#3d4d59;--an-accent:#caf87b}</style><div id="root"></div>'});
      requests.push(route.request().url().slice(0,40));return route.abort();
    });
    try{
      await page.goto("http://127.0.0.1/");
      for(const file of bundle.outputFiles){
        if(file.path.endsWith(".css"))await page.addStyleTag({content:file.text});
        else await page.addScriptTag({content:file.text});
      }
      await page.evaluate(delay=>{window.delay=delay;},slow?15000:80);
      await page.evaluate(b=>window.startFixture(b),fixture.toString("base64"));
      const watch=page.locator("[data-film-watch]");
      await watch.waitFor({timeout:8000});
      assert.equal(await page.evaluate(()=>window.primes),1);
      assert.deepEqual(await page.evaluate(()=>window.reads),[]);
      await watch.click();
      const f=page.frameLocator(".cf-movie"),video=f.locator("video"),menu=f.locator('select:has(option[value="-1"])');
      await video.waitFor({timeout:5000});
      const wait=async test=>{
        const until=Date.now()+(slow?75000:26000);
        while(Date.now()<until){
          const state=await video.evaluate(v=>({time:v.currentTime,decoded:v.getVideoPlaybackQuality().totalVideoFrames,
            ranges:Array.from({length:v.buffered.length},(_,i)=>[v.buffered.start(i),v.buffered.end(i)]),
            height:v.videoHeight,error:v.error?.message,paused:v.paused,seeking:v.seeking,ended:v.ended}));
          assert.equal(state.error,undefined);
          if(test(state))return state;
          await page.waitForTimeout(100);
        }
        throw Error("Нет ожидаемого воспроизведения");
      };
      if(tracks){
        const sound=f.getByRole("combobox",{name:"Звуковая дорожка"}),subs=f.getByRole("combobox",{name:"Субтитры"});
        const tone=()=>video.evaluate(async v=>{
          if(v.mozCaptureStream){
            const stream=v.mozCaptureStream(),data=[];
            try{
              const rec=new MediaRecorder(new MediaStream(stream.getAudioTracks()),{mimeType:"audio/ogg;codecs=opus"});
              rec.ondataavailable=e=>data.push(e.data);
              const ended=new Promise(resolve=>rec.onstop=resolve);
              rec.start();await new Promise(r=>setTimeout(r,900));rec.stop();await ended;
              const decoded=await new OfflineAudioContext(1,1,16000).decodeAudioData(await new Blob(data).arrayBuffer());
              const pcm=decoded.getChannelData(0);
              const tones=[];
              for(let i=0;i+1600<=pcm.length;i+=1600){
                const part=pcm.subarray(i,i+1600);
                if(Math.sqrt(part.reduce((s,n)=>s+n*n,0)/1600)<.01)continue;
                let count=0;
                for(let j=1;j<part.length;j++)if(part[j-1]<0&&part[j]>=0)count++;
                tones.push(10*count);
              }
              if(tones.length<5)throw Error("Недостаточно сигнала: "+tones.join(","));
              return tones.sort((a,b)=>a-b)[Math.floor(tones.length/2)];
            }finally{stream.getTracks().forEach(t=>t.stop());}
          }
          const ctx=new AudioContext(),meter=ctx.createAnalyser();
          const stream=(v.captureStream||v.mozCaptureStream).call(v);
          try{
            ctx.createMediaStreamSource(stream).connect(meter);
            const data=new Float32Array(meter.frequencyBinCount);
            for(let i=0;i<30;i++){
              await new Promise(resolve=>setTimeout(resolve,80));
              meter.getFloatFrequencyData(data);
              const peak=Math.max(...data);
              if(peak>-60)return Math.round(ctx.sampleRate*data.indexOf(peak)/meter.fftSize);
            }
            throw Error("Нет звука: "+ctx.state);
          }finally{stream.getTracks().forEach(t=>t.stop());await ctx.close();}
        });
        await wait(s=>s.time>1&&s.decoded>12);
        const first=await tone();assert(Math.abs(first-440)<25,"Дорожка 1: "+first);
        const at=await video.evaluate(v=>{v.pause();return v.currentTime;});
        const held=async()=>{
          await wait(s=>s.paused&&!s.seeking&&s.height===180&&Math.abs(s.time-at)<.2&&s.ranges.length>0);
          await page.waitForTimeout(300);
          assert(await video.evaluate(v=>v.paused));
        };
        await sound.selectOption("1");await held();
        const cue=async name=>{
          for(let i=0;i<50;i++){
            const active=await video.evaluate(v=>Array.from(v.textTracks[0].activeCues??[],c=>c.text));
            if(JSON.stringify(active)===JSON.stringify(name?[name]:[]))return;
            await page.waitForTimeout(100);
          }
          throw Error("Неверные субтитры: "+name);
        };
        await subs.selectOption("0");await held();await cue("Первый");
        await subs.selectOption("1");await held();await cue("Второй");
        await video.evaluate(v=>v.play());
        await wait(s=>s.time>at+.5);
        const second=await tone();assert(Math.abs(second-880)<25,"Дорожка 2: "+second);
        await video.evaluate(v=>{v.currentTime=16.5;});
        await wait(s=>s.time>17&&s.decoded>12);await cue("Финал");
        await subs.selectOption("-1");await cue("");
        await wait(s=>s.time>18&&!s.paused);
        assert(await video.evaluate(v=>v.clientHeight>70&&document.body.scrollWidth<=innerWidth));
        await page.getByText("Закрыть просмотр").click();
        await page.waitForFunction(()=>window.stops===1);
        assert.deepEqual(errors,[]);assert.deepEqual(requests,[]);
        console.log(JSON.stringify({engine:engine.name(),width,first,second,paused:true,subtitles:true,seek:true}));
        continue;
      }
      if(slow){
        // 15 с на один запрос. После старта считаем голодание буфера на всём ролике.
        await video.evaluate(v=>{
          window.starved=0;
          v.addEventListener("waiting",()=>{if(v.currentTime>.1&&!v.ended)window.starved++;});
        });
        const end=await wait(s=>s.ended);
        const stalls=await video.evaluate(()=>window.starved);
        const stats=await page.evaluate(()=>({reads:window.reads,parts:window.parts}));
        assert(end.time>=47.9&&end.decoded>=550&&end.height===120);
        assert.equal(stalls,0);
        assert.deepEqual(stats.parts,[0,8,16,24,32,40].map(n=>[n,0]));
        assert.deepEqual(stats.reads,[[0,1],[1,2]]);
        await page.getByText("Закрыть просмотр").click();
        await page.waitForFunction(()=>window.stops===1);
        assert.deepEqual(errors,[]);
        assert.deepEqual(requests,[]);
        console.log(JSON.stringify({engine:engine.name(),width,end,stalls,...stats,closed:true}));
        continue;
      }
      const first=await wait(s=>s.time>.2&&s.decoded>0&&s.ranges[0]?.[1]>15);
      assert(first.time<8&&first.height===180);
      assert.equal(await page.evaluate(()=>window.early),width<800);
      // Чужое сообщение не должно прерывать проверку. Пауза самого
      // проигрывателя завершает проверку сразу после текущего запроса.
      await page.evaluate(()=>window.postMessage({type:"altnet.private-idle",id:0},"*"));
      await page.waitForTimeout(100);
      assert.equal(await page.evaluate(()=>window.suspends),0);
      await video.evaluate(v=>v.pause());
      await page.waitForFunction(()=>window.suspends===1&&window.opened===window.released);
      await video.evaluate(v=>v.play());
      await wait(s=>s.time>first.time+.15&&!s.paused);
      // На широком экране проходим две границы непрерывно, в режиме «Авто».
      const auto=width>800?await wait(s=>s.time>16.5&&s.time<23&&s.height===240&&s.decoded>first.decoded):null;
      assert.deepEqual(await menu.locator("option").allTextContents().then(x=>x.slice(1)),["120p","180p","240p"]);
      await menu.selectOption("2");
      const at=auto?41:33;
      await video.evaluate((v,t)=>{v.currentTime=t;},at);
      // Each quality change replaces MediaSource, resetting its decoded-frame
      // counter. Require advancing frames AND time on that same new track.
      async function playingAt(time,height){
        const moving=s=>s.time>time+.2&&s.time<time+4&&!s.seeking&&!s.paused&&!s.ended&&s.height===height&&s.decoded>0;
        const start=await wait(moving);
        return wait(s=>moving(s)&&s.time>start.time&&s.decoded>start.decoded);
      }
      const forward=await playingAt(at,240);
      await menu.selectOption("-1");
      await video.evaluate(v=>{v.currentTime=4;});
      const back=await playingAt(4,180);
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      await page.getByText("Закрыть просмотр").click();
      await page.waitForFunction(()=>window.stops===1);
      const stats=await page.evaluate(()=>({reads:window.reads,parts:window.parts,
        early:window.early,opened:window.opened,released:window.released,suspends:window.suspends}));
      assert(stats.opened>=2&&stats.opened===stats.released&&stats.suspends>=1);
      assert(stats.parts.some(([at,q])=>at===(auto?40:32)&&q===2));
      assert(stats.reads.every(([a,b])=>a>=0&&b<43));
      assert.equal(await page.locator("iframe").count(),0);
      assert.deepEqual(errors,[]);
      assert.deepEqual(requests,[]);
      console.log(JSON.stringify({engine:engine.name(),width,first,auto,forward,back,...stats,closed:true}));
    }catch(e){
      console.error(errors,requests,await page.evaluate(()=>[window.reads,window.parts,document.body.innerText.slice(-280)]));
      for(const f of page.frames().slice(1)) console.error(await f.evaluate(()=>{const v=document.querySelector("video");return [document.body.innerText,v?.currentTime,v?.videoHeight,v?.paused,v?.error?.message];}));
      throw e;
    }finally{await page.close();}
  }
}finally{await browser.close();}
