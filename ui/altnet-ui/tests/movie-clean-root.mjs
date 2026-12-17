// Сверяем CID из интерфейса ВМ с содержимым всех томов в изолированном тесте.
import {build} from "esbuild";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
const input=JSON.parse(readFileSync(0,"utf8"));
const bundle=await build({entryPoints:["src/core/sites/movieLibrary.ts"],bundle:true,format:"esm",platform:"node",write:false});
const {makeMovie}=await import("data:text/javascript;base64,"+Buffer.from(bundle.outputFiles[0].contents).toString("base64"));
const tags=["source-only-metadata","private-video","private-sound","private-comment"];
const files=input.map(value=>{
  const data=Buffer.from(value,"base64");
  for(const tag of tags)assert(data.includes(tag));
  return new File([data],"private-file.webm",{type:"video/webm"});
});
const movie=await makeMovie("Орбита",files,()=>{},new AbortController().signal);
for(const read of movie.parts.values()){
  const data=Buffer.from(await read());
  for(const tag of tags)assert(!data.includes(tag));
}
process.stdout.write(movie.root);
