// Сравнение чтения начала ролика в штатном плеере. Без сети, с проверкой CID.
import {build} from "esbuild";
import assert from "node:assert/strict";
import {mkdtemp,readFile,writeFile,unlink,rmdir} from "node:fs/promises";
import {execFileSync} from "node:child_process";
import {tmpdir} from "node:os";
import {join} from "node:path";
const bundle=await build({stdin:{contents:`
  export {makeMovie} from "./src/core/sites/movieLibrary";
  export {openSitePage,filmIndex} from "./src/core/sites/ipfsSitePackage";
  export {verifyFilmLink,mergeVolumes} from "./src/core/sites/film";
  export {adaptiveReader} from "./src/core/sites/videoReader";
`,resolveDir:process.cwd()},bundle:true,format:"esm",platform:"node",write:false});
const {makeMovie,filmIndex,openSitePage,verifyFilmLink,mergeVolumes,adaptiveReader}=await import("data:text/javascript;base64,"+Buffer.from(bundle.outputFiles[0].contents).toString("base64"));

async function playback(folder) {
  const files=await Promise.all([360,720,1080].map(async h=>new File([await readFile(join(folder,h+".webm"))],h+".webm")));
  const movie=await makeMovie("Проверка",files,()=>{},new AbortController().signal);
  const {startBlocks,tracks}=await filmIndex(movie.car,movie.root);
  const requests=[];
  let bytes=0;
  const site=await openSitePage(movie.root,"index.html",async(ids,ctx)=>{
    if(!ctx)return movie.car;
    assert(ids.length>0 && ids.length<=2);
    await verifyFilmLink(new Uint8Array(ctx.proof),movie.root,ctx.volume,ids);
    const car=await movie.parts.get(ctx.volume)();
    const response=new Uint8Array(await mergeVolumes([car.slice().buffer],ctx.volume,ids));
    requests.push(ids.map(id=>tracks[0].chunks.findIndex(c=>c.toString()===id)));
    bytes+=response.length;
    return response;
  });
  const reader=await adaptiveReader(site.loadMedia.film,()=>true);
  try{
    const first=await reader.part(0);
    const second=await reader.part(first.end+.001);
    assert(first.end>1.9 && second.end>3.9);
    const start={startBlocks,requests:requests.slice(),bytes,mime:first.mime,sizes:files.map(f=>f.size)};
    for(const level of [1,2,0]){
      const part=await reader.part(12.1,level);
      assert.equal(part.quality,level);
      assert(part.start<=12.1 && part.end>12.1);
    }
    return start;
  }finally{reader.dispose();}
}
// В отдельном прогоне можно подать готовые дорожки двух нативных сборок.
async function compare(before,after){
  const baseline=await before();
  const current=await after();
  assert.match(baseline.mime,/vp8,opus/);
  assert.match(current.mime,/vp9,opus/);
  assert.equal(baseline.startBlocks,0);
  assert.deepEqual(baseline.requests[0],[0,Math.ceil(baseline.sizes[0]/262144)-1]);
  assert.deepEqual(current.requests,[Array.from({length:current.startBlocks},(_,i)=>i)]);
  assert(current.requests.length<baseline.requests.length);
  assert(current.bytes<baseline.bytes);
  assert(current.sizes.every((value,i)=>value<baseline.sizes[i]));
  console.log(JSON.stringify({baseline,current}));
}

async function generated(){
  const folder=await mkdtemp(join(tmpdir(),"altnet-start-"));
  const source=join(folder,"input.mp4");
  const files=[];
  try{
    const [input]=JSON.parse(execFileSync(process.execPath,["tests/movie-fixture.mjs","--encode","--stream-hd"],{maxBuffer:6*1024**2}));
    await writeFile(source,Buffer.from(input,"base64"),{flag:"wx"});
    files.push(source);
    // Временные файлы создаются только из синтетических кадров теста.
    const run=async vp9=>{
      for(const [height,rate] of [[360,vp9?465:650],[720,vp9?1440:2000],[1080,vp9?3150:4200]]){
        const path=join(folder,height+".webm");
        if(!vp9)files.push(path);
        execFileSync(process.env.ALTNET_TEST_FFMPEG||"ffmpeg",[
          "-nostdin","-loglevel","error","-y","-filter_threads","1","-threads","3","-i",source,
          "-map_metadata","-1","-map_chapters","-1","-vf","fps=24,scale="+(height*16/9)+":"+height+":flags=bicubic,setsar=1",
          "-pix_fmt","yuv420p","-c:v",vp9?"libvpx-vp9":"libvpx","-threads","3",
          "-deadline",vp9?"good":"realtime","-cpu-used",vp9?"4":"5","-lag-in-frames","0",
          ...(vp9?["-row-mt","1","-tile-columns",height>=720?"1":"0","-reserve_index_space","2240"]:[]),
          "-b:v",rate+"k","-g","48","-keyint_min","48","-force_key_frames","expr:gte(t,n_forced*2)",
          "-c:a","libopus","-ac","2","-ar","48000","-b:a","96k","-fflags","+bitexact",path
        ],{windowsHide:true,timeout:300000});
      }
      return playback(folder);
    };
    await compare(()=>run(false),()=>run(true));
  }finally{
    for(const f of files)await unlink(f).catch(e=>{if(e.code!=="ENOENT")throw e;});
    await rmdir(folder);
  }
}
try{
  if(process.argv.length===2)await generated();
  else{
    assert.equal(process.argv.length,4);
    await compare(()=>playback(process.argv[2]),()=>playback(process.argv[3]));
  }
}catch(e){console.error(e.message);process.exitCode=1;}
