// Проверяем результат настоящего браузерного перекодирования, без пользовательских файлов.
import {chromium} from "playwright";
import {crc32,deflateSync} from "node:zlib";
import assert from "node:assert/strict";
import {CarWriter} from "@ipld/car";
import * as cbor from "@ipld/dag-cbor";
import {CID} from "multiformats/cid";
import * as raw from "multiformats/codecs/raw";
import {sha256} from "multiformats/hashes/sha2";

const base=process.env.ALTNET_TEST_URL||"http://127.0.0.1:5174";
function uint(n){
  const b=Buffer.alloc(4);
  b.writeUInt32BE(n);
  return b;
}
function chunk(type,data){
  const body=Buffer.concat([Buffer.from(type),data]);
  return Buffer.concat([uint(data.length),body,uint(crc32(body))]);
}
const marker="fixture-private-camera-data";
const photo=marker=>Buffer.concat([Buffer.from("89504e470d0a1a0a","hex"),
  chunk("IHDR",Buffer.concat([uint(1),uint(1),Buffer.from([8,2,0,0,0])])),
  chunk("tEXt",Buffer.from("Comment\0"+marker)),
  chunk("iTXt",Buffer.from("XML:com.adobe.xmp\0\0\0\0\0"+marker)),
  chunk("IDAT",deflateSync(Buffer.from([0,31,43,59]))),chunk("IEND",Buffer.alloc(0))]);
const input=photo(marker);
// Воспроизводим старый архив независимо от нового пути публикации.
async function legacyCar(photo){
  const block=async(codec,bytes)=>({cid:CID.createV1(codec,await sha256.digest(bytes)),bytes});
  const body=await block(raw.code,Buffer.from('<meta name="author" content="private"><img src="data:image/png;base64,'+photo.toString("base64")+'">'));
  const manifest=await block(cbor.code,cbor.encode({format:"altnet-site",version:1,title:"Old",pages:[
    {title:"Test",path:"index.html",size:body.bytes.length,chunks:[body.cid]}
  ]}));
  const {writer,out}=CarWriter.create([manifest.cid]);
  const stream=(async()=>{const parts=[];for await(const part of out)parts.push(part);return Buffer.concat(parts);})();
  await writer.put(manifest);
  await writer.put(body);
  await writer.close();
  return {root:manifest.cid.toString(),bytes:[...await stream]};
}
const client=await chromium.launch(process.env.DESIGN_BROWSER?{executablePath:process.env.DESIGN_BROWSER}:{});
try{
  const p=await client.newPage();
  await p.route(/^https?:/,r=>new URL(r.request().url()).origin===base?r.continue():r.abort());
  await p.goto(base+"/admin");
  const result=await p.evaluate(async ([bytes,other,legacy])=>{
    const {fileToCid}=await import("/src/core/content/cid.ts");
    const {createSitePackage,verifySitePackage}=await import("/src/core/sites/ipfsSitePackage.ts");
    const {prepareMediaAsset}=await import("/src/screens/SiteBuilder/mediaLibrary.ts");
    const {exportSiteZip,exportSingleHtml,adaptFromSiteBuilderDoc}=await import("/src/builder/exporter.ts");
    const {cleanPublicationMarkup}=await import("/src/core/security/publication.ts");
    const {cdrSanitizeUpload}=await import("/src/core/security/cdr.ts");
    const file=new File([new Uint8Array(bytes)],"fixture-original.png",{type:"image/png"});
    const clean=(await cdrSanitizeUpload(file)).file;
    const alternate=new File([new Uint8Array(other)],"different.png",{type:"image/png"});
    const clean2=(await cdrSanitizeUpload(alternate)).file;
    const tagged=b=>"data:image/png;base64,"+btoa(String.fromCharCode(...b));
    const page=b=>[{path:"index.html",title:"Test",html:'<img src="'+tagged(b)+'"><div style="background:url('+tagged(b)+')"></div>'}];
    const site=await createSitePackage("Test",page(bytes));
    const second=await createSitePackage("Test",page(other));
    const restored=await verifySitePackage(site.car,site.root);
    const expected=tagged(new Uint8Array(await clean.arrayBuffer()));
    if(!restored.pages[0].html.includes(expected)||restored.pages[0].html.includes(tagged(bytes)))throw Error("raw CAR");
    if(site.root!==second.root||await fileToCid(clean)!==await fileToCid(clean2))throw Error("unstable CID");
    const {prepareCarUpload}=await import("/src/core/sites/ipfsSiteCache.ts");
    const archive=Uint8Array.from(legacy.bytes);
    const original=await verifySitePackage(archive,legacy.root);
    if(!original.pages[0].html.includes(tagged(bytes)))throw Error("broken fixture");
    const rebuilt=await prepareCarUpload(archive.buffer,legacy.root);
    const checked=await verifySitePackage(rebuilt.car,rebuilt.root);
    if(rebuilt.root===legacy.root||checked.pages[0].html!=='<img src="'+expected+'">')throw Error("CAR republish");
    const asset=await prepareMediaAsset(file);
    if(asset.dataUrl!==expected||asset.name.includes("fixture"))throw Error("media library");
    const {readProjectFile}=await import("/src/screens/SiteBuilder/cleanImport.ts");
    const old="cidv1-sha256-"+"a".repeat(64);
    const draft={mediaLibrary:[{...asset,name:"private.png",id:old,dataUrl:tagged(bytes)}],
      blocks:[{type:"img",src:tagged(bytes),mediaId:old}]};
    const converted=await readProjectFile(new File([JSON.stringify(draft)],"v1.json",{type:"application/json"}));
    if(converted.mediaLibrary[0].name!==asset.name||converted.mediaLibrary[0].id!==asset.id||
       converted.blocks[0].mediaId!==asset.id||converted.blocks[0].src!==expected)throw Error("project");
    const model=adaptFromSiteBuilderDoc({title:"Uploaded",blocks:[{type:"img",src:tagged(bytes)}]});
    const html=await (await exportSingleHtml(model,{bundleAssets:false})).text();
    if(!html.includes(expected)||html.includes(tagged(bytes)))throw Error("HTML");
    const zip=await exportSiteZip(model,{bundleAssets:false});
    const body=new TextDecoder().decode(await zip.arrayBuffer());
    if(!body.includes(expected)||body.includes(tagged(bytes))||body.includes("generatedAt"))throw Error("ZIP");
    const blocked=await Promise.all([
      fileToCid(file),
      cleanPublicationMarkup('<img src="data:image/jpeg;base64,'+tagged(bytes).split(",")[1]+'">'),
      createSitePackage("Test",[{...page(bytes)[0],html:'<img src="data:image/png;base64,UElD">'}]),
      exportSingleHtml(adaptFromSiteBuilderDoc({blocks:[{type:"img",src:"data:image/png;base64,UElD"}]}),{bundleAssets:false})
    ].map(job=>job.then(()=>false,()=>true)));
    if(!blocked.every(Boolean))throw Error("bypass");
    const image=await createImageBitmap(clean);
    const canvas=document.createElement("canvas"),ctx=canvas.getContext("2d");
    ctx.drawImage(image,0,0);
    image.close();
    for(const mime of ["image/jpeg","image/webp","image/gif"]){
      const encoded=atob(mime==="image/gif"?"R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==":
        canvas.toDataURL(mime).split(",")[1]);
      const binary=Uint8Array.from(encoded,x=>x.charCodeAt(0));
      const marker=new TextEncoder().encode("private-location");
      let parts;
      if(mime==="image/jpeg"){
        const headers=[...["Exif\\0\\0","http://ns.adobe.com/xap/1.0/\\0","Photoshop 3.0\\0"].map((s,i)=>{
          const prefix=new TextEncoder().encode(s.replaceAll("\\0","\0"));
          return new Uint8Array([255,i===2?237:225,0,prefix.length+marker.length+2,...prefix,...marker]);
        })];
        parts=[binary.slice(0,2),...headers,binary.slice(2)];
      }else if(mime==="image/webp"){
        new DataView(binary.buffer).setUint32(4,binary.length+marker.length,true);
        parts=[binary,"XMP ",new Uint8Array([marker.length,0,0,0]),marker];
      }else parts=[binary.slice(0,-1),new Uint8Array([33,254,marker.length,...marker,0,59])];
      const input=new File(parts,"private",{type:mime});
      const result=(await cdrSanitizeUpload(input)).file;
      if(result.type!=="image/png"||(await result.text()).includes("private-location"))throw Error(mime);
    }
    const unsupported=await cdrSanitizeUpload(new File(["test"],"test.pdf",{type:"application/pdf"}))
      .then(()=>"unexpected",e=>e.code);
    return {name:clean.name,lastModified:clean.lastModified,output:[...new Uint8Array(await clean.arrayBuffer())],
      pixel:[...ctx.getImageData(0,0,1,1).data],unsupported};
  },[[...input],[...photo("other-private-camera-data")],await legacyCar(input)]);
  assert.deepEqual(result.pixel,[31,43,59,255]);
  const output=Buffer.from(result.output);
  assert.ok(input.includes(marker)&&!output.includes(marker));
  for(const name of ["tEXt","iTXt","eXIf"])assert.ok(!output.includes(name));
  assert.equal(result.unsupported,"UNSUPPORTED_TYPE");
  assert.equal(result.name,"image.png");
  assert.equal(result.lastModified,0);
  console.log("PNG/JPEG/WebP/GIF tags and file attributes removed, pixel intact, PDF and wrong MIME rejected, attachment and site CID stable, library/HTML/ZIP/CAR clean");
}finally{await client.close();}
