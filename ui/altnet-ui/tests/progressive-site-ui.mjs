// Настоящая вкладка и изолированный iframe. Транспорт заменён выборкой из CAR в памяти.
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {readFile} from "node:fs/promises";
import {join} from "node:path";
import {build} from "esbuild";
import {CarReader,CarWriter} from "@ipld/car";
import {chromium,firefox} from "playwright";

const fixture=execFileSync(process.execPath,["tests/showcase-media.mjs"],{maxBuffer:4*1024**2,windowsHide:true});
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
for(const engine of [chromium,firefox]){
  const browser=await engine.launch(engine===chromium?{executablePath:process.env.DESIGN_BROWSER}:{});
  try{
    for(const [width,height] of [[1280,920],[360,740]]){
      const p=await browser.newPage({viewport:{width,height},locale:"ru-RU"});
      p.setDefaultTimeout(9000);
      const errors=[],sizes=[];
      const timer=setTimeout(()=>{console.error("timeout",width,sizes,errors);void p.close();},18500);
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
        if(sizes.length===2)data[data.length-1]^=1;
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
      assert.deepEqual(errors,[]);
      if(process.env.ALTNET_SHOTS)await p.screenshot({path:join(process.env.ALTNET_SHOTS,engine.name()+"-"+width+".png")});
      console.log(engine.name(),width,sizes);
      clearTimeout(timer);
      await p.close();
    }
  }finally{await browser.close();}
}
