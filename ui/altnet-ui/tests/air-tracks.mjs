import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {createInterface} from "node:readline";
import {fileURLToPath} from "node:url";
import {chromium} from "playwright";
import {createServer} from "vite";

const server=await createServer({server:{host:"127.0.0.1",port:0},logLevel:"error"});
let browser;
try {
  await server.listen();
  browser=await chromium.launch({executablePath:process.env.DESIGN_BROWSER || undefined,
    args:["--autoplay-policy=no-user-gesture-required","--disable-background-timer-throttling"]});
  for(const [format,limit] of [["720p30"],["720p60"],["1080p30"],["1080p60"],["1080p60","720p30"]]){
    const python=spawn(process.env.PYTHON || "python",["-B",fileURLToPath(new URL("../../../tests/air-track-loopback.py",import.meta.url)),...(limit?["--limit-720"]:[])],
      {stdio:["pipe","pipe","inherit"]});
    const responses=[];
    const lines=createInterface({input:python.stdout});
    lines.on("line",line=>responses.shift()?.resolve(JSON.parse(line)));
    python.on("close",()=>responses.splice(0).forEach(r=>r.reject(Error("native fixture closed"))));
    const page=await browser.newPage();
    try{
      await page.exposeFunction("trackRPC",(op,arg)=>new Promise((resolve,reject)=>{
        responses.push({resolve,reject});python.stdin.write(JSON.stringify([op,arg])+"\n");
      }));
      await page.goto(`http://127.0.0.1:${server.httpServer.address().port}/tests/fixtures/native-voice.html`);
      const measured=await page.evaluate(async format=>{
        const {captureTrack,receiverFormats,TrackDisplay,trackFormats}=await import("/src/core/rtc/airTrackMedia.ts");
        if(!(await receiverFormats()).includes(format)) throw Error("VP8 decoder unavailable");
        const [w,h,fps]=trackFormats[format];
        const canvas=document.createElement("canvas");
        canvas.width=w;canvas.height=h;
        const ctx=canvas.getContext("2d");
        let index=0;
        function paint(){ctx.fillStyle=index++%2?"#ff0000":"#0000ff";ctx.fillRect(0,0,w,h);}
        paint();
        const timer=setInterval(paint,1000/fps);
        const source=canvas.captureStream(fps);
        const kind=format.endsWith("60")?"screen":"camera";
        const media=navigator.mediaDevices;
        Object.defineProperty(media,kind==="screen"?"getDisplayMedia":"getUserMedia",{value:async()=>source,configurable:true});
        // Единые часы тестовой страницы позволяют сравнить все этапы за одно окно.
        const stages={source:[],submitted:[],sent:[],received:[],displayed:[]};
        const record=(stage,count=1)=>{
          const now=performance.now();
          for(let i=0;i<count;i++) stages[stage].push(now);
        };
        window.altNetVoice={air:(op,json)=>{
          const arg=JSON.parse(json);
          if(op==="airTrackPush") record("sent",arg.frames.length);
          return window.trackRPC(op,arg);
        }};
        let failure="",display,frames=0;
        const collect=new Set();
        const presented=stages.displayed;
        const request=HTMLVideoElement.prototype.requestVideoFrameCallback;
        HTMLVideoElement.prototype.requestVideoFrameCallback=function(callback){
          return request.call(this,(now,metadata)=>{record("source");callback(now,metadata);});
        };
        const encode=VideoEncoder.prototype.encode;
        VideoEncoder.prototype.encode=function(...args){
          const result=encode.apply(this,args);
          record("submitted");return result;
        };
        const draw=CanvasRenderingContext2D.prototype.drawImage;
        CanvasRenderingContext2D.prototype.drawImage=function(image,...args){
          const result=draw.call(this,image,...args);
          if(image instanceof VideoFrame) record("displayed");
          return result;
        };
        const capture=captureTrack("room",kind,format,s=>failure=s);
        try{
          await capture.ready;
          const until=performance.now()+10000;
          while(performance.now()<until && !failure){
            const {tracks}=await window.trackRPC("airTrackPoll",{});
            const batch=tracks.a;
            if(batch){
              display??=new TrackDisplay(batch.track,()=>failure="decode failed");
              record("received",batch.frames.length);
              frames+=batch.frames.length;display.append(batch.frames);
              const pixel=display.canvas.getContext("2d").getImageData(0,0,1,1).data;
              if(pixel[0]>160 || pixel[2]>160) collect.add(pixel[0]>pixel[2]?"red":"blue");
            }
            if(presented.length>=8 && presented.at(-1)-presented[0]>=2500 && collect.size===2)break;
            await new Promise(r=>setTimeout(r,12));
          }
          if(failure) throw Error(failure);
          const duration=(presented.at(-1)-presented[0])/1000;
          const start=presented[0],end=presented.at(-1);
          // Полуоткрытое окно исключает повторный подсчёт кадра на границе.
          const stageFps=Object.fromEntries(Object.entries(stages).map(([name,times])=>[
            name,Math.round(times.filter(t=>t>start && t<=end).length/duration*10)/10
          ]));
          return {stageFps,width:display?.canvas.width,height:display?.canvas.height,frames,colors:collect.size,
            duration,format:display?.info.format,displayed:presented.length,fps:Math.round((presented.length-1)/duration*10)/10};
        }finally{
          capture.stop();display?.close();clearInterval(timer);source.getTracks().forEach(t=>t.stop());
          HTMLVideoElement.prototype.requestVideoFrameCallback=request;
          VideoEncoder.prototype.encode=encode;
          CanvasRenderingContext2D.prototype.drawImage=draw;
        }
      },format);
      assert.equal(measured.format,limit??format);
      assert.equal(measured.height,(limit??format).startsWith("1080")?1080:720);
      assert.equal(measured.width,measured.height===1080?1920:1280);
      assert.ok(measured.duration>=2.5 && measured.displayed>=8);assert.equal(measured.colors,2);
      assert.ok(Object.values(measured.stageFps).every(fps=>Number.isFinite(fps) && fps>0));
      console.log(format,JSON.stringify(measured));
    }finally{await page.close();python.stdin.end();lines.close();}
  }
}finally{await browser?.close();await server.close();}

