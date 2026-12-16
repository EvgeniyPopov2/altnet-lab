// Генерируем CAR в памяти. В stdout только байты для автора, без файлов профиля.
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {readFileSync} from "node:fs";
import {fileURLToPath} from "node:url";
import {build} from "esbuild";

const input=fileURLToPath(new URL("../src/core/sites/ipfsSitePackage.ts",import.meta.url));
const bundle=await build({entryPoints:[input],bundle:true,format:"esm",platform:"node",write:false});
const {createSitePackage,verifySitePackage,SITE_MAX_PAGE_BYTES,SITE_MAX_TOTAL_BYTES,SITE_CHUNK_BYTES}=await import("data:text/javascript;base64,"+Buffer.from(bundle.outputFiles[0].contents).toString("base64"));
if(process.argv.includes("--limit")){
  // Уникальные блоки без дедупликации. Тот же упаковщик и те же ограничения,
  // что в клиенте. Пятая страница превышает общий лимит ровно на один байт.
  const pages=Array.from({length:SITE_MAX_TOTAL_BYTES/SITE_MAX_PAGE_BYTES},(_,page)=>{
    const html=Array.from({length:SITE_MAX_PAGE_BYTES/SITE_CHUNK_BYTES},(_,chunk)=>
      ("<p>"+page+"-"+chunk+"</p>").padEnd(SITE_CHUNK_BYTES," ")).join("");
    return {path:page?"page-"+page+".html":"index.html",title:"Atlas",html};
  });
  const site=await createSitePackage("Atlas",pages);
  assert(site.car.length>SITE_MAX_TOTAL_BYTES);
  const check=await verifySitePackage(site.car,site.root);
  assert.deepEqual(check.pages,pages);
  await assert.rejects(createSitePackage("Atlas",[...pages,{path:"z.html",title:"",html:"x"}]),/размер/);
  process.stdout.write(site.root+"\n");
  process.stdout.write(site.car);
}else{
  const video=execFileSync(process.env.ALTNET_TEST_FFMPEG||"ffmpeg",[
    "-nostdin","-loglevel","error","-f","lavfi","-i","testsrc2=size=640x360:rate=24:duration=2",
    "-an","-c:v","libvpx","-threads","2","-b:v","640k","-deadline","realtime","-f","webm","pipe:1"
  ],{maxBuffer:2**21,windowsHide:true});
  const images=["cinema-coast","cinema-mountain","cinema"].map(name=>{
    const data=readFileSync(new URL("../src/screens/SiteBuilder/template-assets/"+name+".jpg",import.meta.url));
    return '<img width="320" height="180" alt="'+name+'" src="data:image/jpeg;base64,'+data.toString("base64")+'">';
  });
  const html='<!doctype html><meta charset="utf-8"><title>Орбита</title><h1>Северная обсерватория</h1>'+
    '<video width="320" height="180" controls muted src="data:video/webm;base64,'+video.toString("base64")+'"></video><br>'+images[0]+
    '<div style="height:240vh"></div>'+images[1]+images[2];
  const pages=[{path:"index.html",title:"Орбита",html}];
  const album=process.argv.includes("--album");
  if(album){
    // JPEG-комментарии разной длины дают разные блоки даже при отдельной упаковке фото.
    for(let i=1;i<8;i++){
      const article=html.replace("<video",`<p>Съёмка ${i}</p><video`)
        .replace(/data:image\/jpeg;base64,([a-z0-9+/=]+)/gi,(_,url)=>{
          const bytes=Buffer.from(url,"base64");
          const comment=Buffer.concat([Buffer.from([255,254,0,i+2]),Buffer.alloc(i,65)]);
          return "data:image/jpeg;base64,"+Buffer.concat([bytes.subarray(0,2),comment,bytes.subarray(2)]).toString("base64");
        });
      pages.push({path:"page-"+i+".html",title:"Съёмка "+i,html:article});
    }
  }
  const site=await createSitePackage("Звёздная карта",pages);
  const check=await verifySitePackage(site.car,site.root);
  assert.equal(check.pages.length,pages.length);
  pages.forEach(({path,html,title})=>{
    const verified=check.pages.find(p=>p.path===path);
    assert.ok(verified?.html===html && verified.title===title,path);
  });
  assert(album?site.car.length>8*1024*1024&&site.car.length<24*1024*1024:
    site.car.length>1024*1024&&site.car.length<3*1024*1024);
  process.stdout.write(site.root+"\n");
  process.stdout.write(site.car);
}
