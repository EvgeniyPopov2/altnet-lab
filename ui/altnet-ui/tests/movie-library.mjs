import {build} from "esbuild";
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {CarReader,CarWriter} from "@ipld/car";
const bundle=await build({stdin:{contents:`
  export {makeMovie} from "./src/core/sites/movieLibrary";
  export {openSitePage,filmIndex} from "./src/core/sites/ipfsSitePackage";
  export {verifyFilmLink,volumeBlocks,mergeVolumes} from "./src/core/sites/film";
  export {adaptiveReader} from "./src/core/sites/videoReader";
`,resolveDir:process.cwd()},bundle:true,format:"esm",platform:"node",write:false});
const {makeMovie,filmIndex,openSitePage,verifyFilmLink,volumeBlocks,mergeVolumes,adaptiveReader}=await import("data:text/javascript;base64,"+Buffer.from(bundle.outputFiles[0].contents).toString("base64"));
const generated=JSON.parse(execFileSync(process.execPath,["tests/movie-fixture.mjs","--three"],{maxBuffer:6*1024**2}));
const all=generated.map((data,i)=>new File([Buffer.from(data,"base64")],i+".webm"));
const files=[all[0],all[2]];
const movie=await makeMovie("Орбита",files,()=>{},new AbortController().signal);
const tags=["source-only-metadata","private-video","private-sound","private-comment"];
const twins=await Promise.all(files.map(async f=>{
  const b=Buffer.from(await f.arrayBuffer());
  for(const tag of tags){
    assert(b.includes(tag),tag);
    while(b.includes(tag))b.fill(78,b.indexOf(tag),b.indexOf(tag)+tag.length);
  }
  return new File([b],"renamed.webm");
}));
assert.equal((await makeMovie("Орбита",twins,()=>{},new AbortController().signal)).root,movie.root);
const {proof,tracks}=await filmIndex(movie.car,movie.root);
assert.equal(tracks.length,2);
assert.equal(movie.parts.size,2);
assert(movie.car.length<4096);
for(const [part,read] of movie.parts){
  await verifyFilmLink(new Uint8Array(proof),movie.root,part);
  const bytes=await read();
  for(const tag of tags)assert(!Buffer.from(bytes).includes(tag),tag);
  await volumeBlocks(bytes,part);
  bytes[bytes.length-1]^=1;
  await assert.rejects(volumeBlocks(bytes,part));
}
await assert.rejects(verifyFilmLink(new Uint8Array(proof),movie.root,movie.root));
const picks=[];
const site=await openSitePage(movie.root,"index.html",async(select,ctx)=>{
  if(select==="start")return movie.car;
  const {volume,proof}=ctx;
  await verifyFilmLink(new Uint8Array(proof),movie.root,volume);
  const car=await movie.parts.get(volume)();
  const reader=await CarReader.fromBytes(car);
  const roots=await reader.getRoots();
  const blocks=[];
  for await (const block of reader.blocks())blocks.push(block);
  const parts=await Promise.all(select.map(async k=>{
    const {writer,out}=CarWriter.create(roots);
    const get=(async()=>{const p=[];for await(const b of out)p.push(b);return Buffer.concat(p);})();
    await writer.put(blocks[0]);
    await writer.put(blocks.find(b=>b.cid.toString()===k));
    await writer.close();
    const buf=await get;
    return Uint8Array.from(buf).buffer;
  }));
  picks.push(parts.length);
  return new Uint8Array(await mergeVolumes(parts,volume,select));
});
assert(site.film);
const player=await adaptiveReader(site.loadMedia.film,()=>true);
const low=await player.part(0);
const high=await player.part(12.1,1);
assert.deepEqual(low.levels,[180,360]);
assert.deepEqual([low.quality,high.quality],[0,1]);
assert(picks.includes(2));
player.dispose();

// Все три версии, сортировка, потеря верхней дорожки и возврат к ней.
const triple=await makeMovie("Три",all.toReversed(),()=>{},new AbortController().signal);
let offline=true,live=true;
const three=await openSitePage(triple.root,"index.html",async(select,ctx)=>{
  if(select==="start")return triple.car;
  if(offline && ctx.volume===triple.tracks[2].parts[0].toString())throw Error("offline");
  return triple.parts.get(ctx.volume)();
});
const abr=await adaptiveReader(three.loadMedia.film,()=>live);
const middle=await abr.part(2.1,1);
assert.deepEqual(middle.levels,[180,270,360]);
const fallback=await abr.part(6.1,2);
offline=false;
const recovered=await abr.part(12.1,2);
assert.deepEqual([middle.quality,fallback.quality,recovered.quality],[1,0,2]);
live=false;
await assert.rejects(abr.part(15,1));
abr.dispose();
const stopped=AbortSignal.abort();
await assert.rejects(makeMovie("Прервано",files,()=>{},stopped));
await assert.rejects(makeMovie("Повтор", [files[0],files[0]],()=>{},new AbortController().signal));
console.log(JSON.stringify({bytes:files.map(f=>f.size),indexBytes:movie.car.length,levels:low.levels,picks,three:middle.levels,manualFallback:[middle.quality,fallback.quality,recovered.quality]}));
