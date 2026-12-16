// Настоящая вкладка и изолированный iframe. Транспорт заменён выборкой из CAR в памяти.
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {readFile} from "node:fs/promises";
import {join} from "node:path";
import {build} from "esbuild";
import {CarReader,CarWriter} from "@ipld/car";
import {chromium,firefox} from "playwright";

const movie=process.argv.includes("--mp4")?"--mp4":process.argv.includes("--stream")?"--stream":"";
const fixture=execFileSync(process.execPath,["tests/showcase-media.mjs",movie],{maxBuffer:4*1024**2,windowsHide:true});
const cid=fixture.subarray(0,59).toString();
const reader=await CarReader.fromBytes(fixture.subarray(60));
const blocks=[];
for await(const block of reader.blocks())blocks.push(block);
const bundle=await build({stdin:{contents:`
  import {createRoot} from "react-dom/client";
  import {createRef} from "react";
  import LocalSiteFrame from "./src/components/LocalSiteFrame";
  import {openSitePage} from "./src/core/sites/ipfsSitePackage";
  const root=createRoot(document.querySelector("main"));
  window.start=async cid=>{
    const view=await openSitePage(cid,"index.html",async select=>{
      const bytes=atob(await window.readSlice(select));
      return Uint8Array.from(bytes,c=>c.charCodeAt(0));
    });
    const page=view.pages[0];
    const html=page.html+'<img data-alt-src="0" src="https://invalid.invalid/track"><script>document.body.innerText="BAD"<\\/script>';
    root.render(<LocalSiteFrame frameRef={createRef()} title={page.title} html={html}
      loadMedia={view.loadMedia} assetCount={view.assetCount} paths={[page.path]} fragment=""/>);
  };
`,resolveDir:process.cwd(),loader:"tsx"},jsx:"automatic",bundle:true,platform:"browser",write:false,
  plugins:[{name:"raw",setup(ctx){
    ctx.onLoad({filter:/.*/},async args=>args.suffix==="?raw"?{loader:"text",contents:await readFile(args.path,"utf8")}:undefined);
  }}],outdir:"test",define:{"process.env.NODE_ENV":'"production"'}});
for(const engine of (movie==="--mp4"?[chromium]:[chromium,firefox])){
  const browser=await engine.launch(engine===chromium?{executablePath:process.env.DESIGN_BROWSER}:{});
  try{
    for(const [width,height] of [[1280,920],[360,740]]){
      const p=await browser.newPage({viewport:{width,height},locale:"ru-RU"});
      p.setDefaultTimeout(9000);
      const errors=[],sizes=[];
      let corruptNext=false;
      const timer=setTimeout(()=>{console.error("timeout",width,sizes,errors);void p.close();},54000);
      p.on("pageerror",err=>errors.push(err.message));
      await p.route("**/*",route=>{
        if(route.request().url()==="http://127.0.0.1/")return route.fulfill({contentType:"text/html",body:
          '<!doctype html><style>body{margin:0}iframe{width:100%;height:100vh;border:0}</style><main></main>'});
        errors.push(route.request().resourceType());
        return route.abort();
      });
      await p.exposeFunction("readSlice",async select=>{
        const {writer,out}=CarWriter.create(await reader.getRoots());
        const done=(async()=>{const parts=[];for await(const part of out)parts.push(part);return Buffer.concat(parts);})();
        for(const [i,block] of blocks.entries())if(i===0||(select==="start"?i===1:select.includes(block.cid.toString())))await writer.put(block);
        await writer.close();
        const data=await done;
        sizes.push(data.length);
        if(sizes.length===2||corruptNext){
          data[data.length-1]^=1;
          corruptNext=false;
        }
        return data.toString("base64");
      });
      await p.goto("http://127.0.0.1/");
      await p.addScriptTag({content:bundle.outputFiles.find(f=>f.path.endsWith(".js")).text});
      await p.evaluate(cid=>window.start(cid),cid);
      const f=p.frameLocator("iframe");
      await f.getByText("Северная обсерватория").waitFor();
      assert.equal(await p.locator("iframe").getAttribute("sandbox"),"allow-scripts");
      await f.getByText("Повторить загрузку").click();
      const ready=i=>f.locator("img").nth(i).evaluate(img=>img.decode().then(()=>img.naturalWidth>100),undefined,{timeout:5500});
      await f.locator("img[src]").first().waitFor();
      assert(await ready(0));
      assert.equal(sizes.length,3);
      assert.equal(await f.locator("video[src]").count(),0);
      assert.equal(await f.locator("img[src]").count(),1);
      await f.locator("img").nth(2).scrollIntoViewIfNeeded();
      await f.locator("img[src]").nth(2).waitFor();
      assert(await ready(1)&&await ready(2));
      assert.equal(await f.locator("video[src]").count(),0);
      await f.getByText("Включить видео").click();
      await f.locator("video[src]").waitFor();
      assert(await f.locator("video").evaluate(async v=>{v.muted=true;await v.play();return v.videoWidth===640;},undefined,{timeout:5500}));
      if(movie){
        const video=f.locator("video");
        const status=()=>video.evaluate(v=>({stream:v.src.startsWith("blob:"),time:v.currentTime,duration:v.duration,
          ranges:Array.from({length:v.buffered.length},(_,i)=>[v.buffered.start(i),v.buffered.end(i)]),error:v.error?.code}));
        async function advancing(t) {
          for(let i=0;i<60;i++){
            const st=await status();
            if(st.time>=t&&!st.error&&st.ranges.some(([a,b])=>a<=st.time&&b>=st.time))return st;
            await p.waitForTimeout(70);
          }
          throw Error(JSON.stringify({stall:await status(),sizes}));
        }
        const start=await advancing(.25);
        console.log(movie,engine.name(),width,"start",start,sizes.slice(4));
        assert(start.stream && start.duration>17 && start.ranges.at(-1)[1]<12);
        assert(sizes.slice(4).reduce((a,b)=>a+b,0)<(fixture.length-60)/3);
        await video.evaluate(v=>v.pause());
        const paused=sizes.length;
        await p.waitForTimeout(500);
        assert.equal(sizes.length,paused);
        corruptNext=width===360;
        await video.evaluate(v=>{v.currentTime=14.1;});
        if(width===360){
          const retry=f.getByText("Повторить загрузку");
          await retry.waitFor();
          const failed=await status();
          assert(!corruptNext&&failed.stream&&!failed.error&&failed.ranges.at(-1)[1]<12);
          await retry.click();
        }
        await video.evaluate(v=>v.play(),undefined,{timeout:5500});
        const later=await advancing(14.4);
        console.log("seek",later,sizes.slice(4));
        assert(later.stream&&later.ranges.length>=2&&later.ranges[0][1]<10&&later.ranges.at(-1)[0]>11);
        await video.evaluate(v=>{v.currentTime=.5;});
        await advancing(2.4);
        const back=await status();
        assert(back.time<8 && back.stream);
        if(width===1280){
          await video.evaluate(v=>{v.currentTime=16.5;v.playbackRate=2;});
          await advancing(17);
          await video.evaluate(v=>v.ended || new Promise(resolve=>v.addEventListener("ended",resolve,{once:true})),undefined,{timeout:3500});
          await video.evaluate(v=>{v.currentTime=8.1;return v.play();});
          const afterEnd=await advancing(8.35);
          assert(afterEnd.stream && afterEnd.time<11);
        }else{
          const playback=await video.evaluate(async v=>{
            v.currentTime=0;
            v.playbackRate=1;
            await v.play();
            let frames=0,last=0,largestGap=0;
            const sample=(_,frame)=>{
              const t=frame.mediaTime;
              largestGap=Math.max(largestGap,t-last);
              last=t;
              frames++;
              if(!v.ended)v.requestVideoFrameCallback(sample);
            };
            v.requestVideoFrameCallback(sample);
            await new Promise(resolve=>v.addEventListener("ended",resolve,{once:true}));
            return {frames,last,largestGap,stream:v.src.startsWith("blob:"),error:v.error?.code};
          },undefined,{timeout:27000});
          console.log("playback",engine.name(),movie,JSON.stringify(playback));
          assert(playback.stream&&!playback.error&&playback.last>17.5&&playback.frames>180&&playback.largestGap<1);
        }
      }
      assert.deepEqual(errors,[]);
      if(process.env.ALTNET_SHOTS)await p.screenshot({path:join(process.env.ALTNET_SHOTS,engine.name()+movie+"-"+width+".png")});
      console.log(engine.name(),width,sizes);
      clearTimeout(timer);
      await p.close();
    }
  }finally{await browser.close();}
}
