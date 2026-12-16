import {execFileSync} from "node:child_process";
import {mkdtempSync,existsSync,unlinkSync,rmdirSync,openAsBlob} from "node:fs";
import {join} from "node:path";
import {tmpdir} from "node:os";
import {build} from "esbuild";
import assert from "node:assert/strict";
const bundle=await build({stdin:{contents:`
  export {makeMovie} from "./src/core/sites/movieLibrary";
  export {openSitePage} from "./src/core/sites/ipfsSitePackage";
  export {adaptiveReader} from "./src/core/sites/videoReader";
`,resolveDir:process.cwd()},bundle:true,format:"esm",platform:"node",write:false});
const {makeMovie,openSitePage,adaptiveReader}=await import("data:text/javascript;base64,"+Buffer.from(bundle.outputFiles[0].contents).toString("base64"));
const dir=mkdtempSync(join(tmpdir(),"altnet-long-"));
const path=join(dir,"test.mp4");
try {
  execFileSync(process.env.ALTNET_TEST_FFMPEG||"ffmpeg",[
    "-nostdin","-loglevel","error","-f","lavfi","-i","testsrc2=size=1280x720:rate=24:duration=66",
    "-f","lavfi","-i","sine=frequency=440:sample_rate=48000:duration=66",
    "-c:v","libx264","-preset","ultrafast","-g","48","-threads","2","-b:v","9400k",
    "-c:a","aac","-b:a","96k","-movflags","+faststart",path
  ],{windowsHide:true});
  const file=await openAsBlob(path);
  Object.defineProperty(file,"name",{value:"test.mp4"});
  assert(file.size>64*1024**2 && file.size<150*1024**2);
  const movie=await makeMovie("Проверка 720p",[file],()=>{},new AbortController().signal);
  const keys=[...movie.parts.keys()], seen=new Set();
  const page=await openSitePage(movie.root,"index.html",async(select,ctx)=>{
    if(!ctx)return movie.car;
    seen.add(keys.indexOf(ctx.volume));
    return movie.parts.get(ctx.volume)();
  });
  const reader=await adaptiveReader(page.loadMedia.film,()=>true);
  assert.equal(reader.height,720);
  const first=await reader.part(0);
  const last=await reader.part(62.1);
  assert(first.end<4&&last.start>60&&last.end>62.1);
  assert(seen.size<keys.length/2 && !seen.has(4));
  console.log(JSON.stringify({size:file.size,index:movie.car.length,parts:keys.length,read:[...seen],height:reader.height,duration:reader.duration}));
  reader.dispose();
}finally{if(existsSync(path))unlinkSync(path);rmdirSync(dir);}
