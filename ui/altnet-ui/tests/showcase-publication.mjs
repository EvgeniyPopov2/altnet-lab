// Generate the immutable public test material for the three Ubuntu clients.
import {build} from "esbuild";
import {createHash} from "node:crypto";
import {writeFileSync} from "node:fs";
import {resolve} from "node:path";
import {fileURLToPath} from "node:url";
import assert from "node:assert/strict";

const source=fileURLToPath(new URL("../src/core/sites/ipfsSitePackage.ts",import.meta.url));
const bundle=await build({entryPoints:[source],bundle:true,format:"esm",platform:"node",write:false});
const {createSitePackage,verifySitePackage}=await import("data:text/javascript;base64,"+Buffer.from(bundle.outputFiles[0].contents).toString("base64"));
const html=`<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>Орбита</title></head><body>
<main style="background:#171d24;color:#edf4f8;font-family:sans-serif;padding:42px;border-radius:20px">
<p style="color:#c3ef79;font-size:13px;letter-spacing:3px">ALTNET · АТЛАС / 01</p>
<h1 style="font-size:44px">Звёздная карта</h1>
<p style="color:#a7ddeb">Северная обсерватория</p>
<div style="background:#222e39;padding:24px;border-radius:12px">
<p style="font-size:30px;color:#d7edff">✦　 ·　　 ✧　　·　　　　✦</p>
<p>Кассиопея</p><p style="color:#c4d2de">Ищите на северном небе пять ярких звёзд в форме буквы W.</p>
</div></main></body></html>`;
try{
  const site=await createSitePackage("Звёздная карта",[{path:"index.html",title:"Орбита",html}]);
  const verified=await verifySitePackage(site.car,site.root);
  assert.equal(verified.root,"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq");
  assert.equal(verified.pages[0].html,html);
  const info={cid:site.root,bytes:site.car.length,sha:createHash("sha256").update(site.car).digest("hex")};
  if(process.argv[2]){
    writeFileSync(resolve(process.argv[2],"atlas.car"),site.car,{flag:"wx"});
    writeFileSync(resolve(process.argv[2],"atlas.json"),JSON.stringify(info),{flag:"wx"});
  }
  console.log(JSON.stringify(info));
}catch(error){console.error(error.message);process.exitCode=1;}
