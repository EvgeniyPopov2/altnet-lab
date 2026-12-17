// Проверяем результат настоящего браузерного перекодирования, без пользовательских файлов.
import {chromium} from "playwright";
import {crc32,deflateSync} from "node:zlib";
import assert from "node:assert/strict";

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
const input=Buffer.concat([Buffer.from("89504e470d0a1a0a","hex"),
  chunk("IHDR",Buffer.concat([uint(1),uint(1),Buffer.from([8,2,0,0,0])])),
  chunk("tEXt",Buffer.from("Comment\0"+marker)),
  chunk("iTXt",Buffer.from("XML:com.adobe.xmp\0\0\0\0\0"+marker)),
  chunk("IDAT",deflateSync(Buffer.from([0,31,43,59]))),chunk("IEND",Buffer.alloc(0))]);
const client=await chromium.launch(process.env.DESIGN_BROWSER?{executablePath:process.env.DESIGN_BROWSER}:{});
try{
  const p=await client.newPage();
  await p.route(/^https?:/,r=>new URL(r.request().url()).origin===base?r.continue():r.abort());
  await p.goto(base+"/admin");
  const result=await p.evaluate(async bytes=>{
    const {cdrSanitizeUpload}=await import("/src/core/security/cdr.ts");
    const file=new File([new Uint8Array(bytes)],"fixture-original.png",{type:"image/png"});
    const clean=(await cdrSanitizeUpload(file)).file;
    const image=await createImageBitmap(clean);
    const canvas=document.createElement("canvas"),ctx=canvas.getContext("2d");
    ctx.drawImage(image,0,0);
    image.close();
    const unsupported=await cdrSanitizeUpload(new File(["test"],"test.pdf",{type:"application/pdf"}))
      .then(()=>"unexpected",e=>e.code);
    return {name:clean.name,output:[...new Uint8Array(await clean.arrayBuffer())],
      pixel:[...ctx.getImageData(0,0,1,1).data],unsupported};
  },[...input]);
  assert.deepEqual(result.pixel,[31,43,59,255]);
  const output=Buffer.from(result.output);
  assert.ok(input.includes(marker)&&!output.includes(marker));
  for(const name of ["tEXt","iTXt","eXIf"])assert.ok(!output.includes(name));
  assert.equal(result.unsupported,"UNSUPPORTED_TYPE");
  console.log("PNG comment and XMP markers removed, pixel preserved, PDF rejected, basename preserved:",result.name==="fixture-original.png");
}finally{await client.close();}
