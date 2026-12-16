// Проверка предела протокола с синтетическими блоками, без гигабайтного файла на диске.
// Разбор и перемотку настоящего MP4 проверяет movie-large.mjs.
import {build} from "esbuild";
import assert from "node:assert/strict";
const bundle=await build({stdin:{contents:`
  export {createSitePackage,filmIndex,openSitePage} from "./src/core/sites/ipfsSitePackage";
  export {BLOCK,VOLUME,MAX_FILM,filmVolume,verifyFilmLink} from "./src/core/sites/film";
`,resolveDir:process.cwd()},bundle:true,format:"esm",platform:"node",write:false});
const {BLOCK,VOLUME,MAX_FILM,filmVolume,verifyFilmLink,createSitePackage,filmIndex,openSitePage}=
  await import("data:text/javascript;base64,"+Buffer.from(bundle.outputFiles[0].contents).toString("base64"));
const file={
  size:1024**3,
  slice(a,b){
    assert(b-a===VOLUME && b<=this.size);
    return {async arrayBuffer(){
      const buf=new ArrayBuffer(b-a), view=new DataView(buf);
      for(let offset=0;offset<buf.byteLength;offset+=BLOCK)view.setUint32(offset,(a+offset)/BLOCK);
      return buf;
    }};
  },
};
assert.equal(MAX_FILM,file.size);
const track={size:file.size,duration:86400,container:"mp4",height:1080,parts:[],chunks:[]};
for(let n=0;n<file.size/VOLUME;n++){
  const {cid,chunks}=await filmVolume(file,n);
  track.parts.push(cid);
  track.chunks.push(...chunks);
}
const pack=size=>createSitePackage("Предел",[{path:"index.html",title:"Предел",html:'<video src="alt-film:0:"></video>'}],
  new Map([["index.html",[{...track,size}]]]));
await assert.rejects(pack(MAX_FILM+1));
const {root,car}=await pack(MAX_FILM);
const {proof}=await filmIndex(car,root);
assert(track.parts.length===128 && new Set(track.chunks.map(c=>c.toString())).size===4096);
const seen=[];
const page=await openSitePage(root,"index.html",async(ids,ctx)=>{
  if(!ctx)return car;
  await verifyFilmLink(new Uint8Array(proof),root,ctx.volume);
  const i=track.parts.findIndex(c=>c.toString()===ctx.volume);
  seen.push(i);
  return (await filmVolume(file,i)).car();
});
const read=page.loadMedia.film.file(0,()=>true).read;
const last=await read(file.size-BLOCK,file.size);
assert.equal(new DataView(last.buffer).getUint32(0),4095);
const middle=await read(64*VOLUME-1,64*VOLUME+4);
assert.equal(new DataView(middle.buffer).getUint32(1),2048);
assert.deepEqual(seen,[127,63,64]);
console.log(JSON.stringify({syntheticBytes:file.size,volumeCount:track.parts.length,blockCount:track.chunks.length,indexBytes:car.length,read:seen,excessRejected:true}));
