// Подготовка при сборке, без фоновых загрузок в клиенте.
import {mkdir,readFile,writeFile,copyFile} from "node:fs/promises";
import {createHash} from "node:crypto";
import {join} from "node:path";
import {gunzipSync} from "node:zlib";
import {fileURLToPath} from "node:url";
const ui=fileURLToPath(new URL("../",import.meta.url));
const dir=join(ui,"public","translation");
const source=process.env.ALTNET_TRANSLATION_MODELS;
const models=JSON.parse(await readFile(join(ui,"src/core/sites/translationModels.json"),"utf8"));
await mkdir(dir,{recursive:true});
for(const [name,[size,hash]] of Object.entries(models)){
  const lang=name.match(/\.(enru|ruen)\./)[1];
  const kind=name.split(".")[0];
  const paths=(kind==="model"?["model-0","model-1","model-2"]:[kind]).map(k=>join(dir,lang+"-"+k+".bin"));
  const valid=data=>data.length===size&&createHash("sha256").update(data).digest("hex")===hash;
  const previous=await Promise.all(paths.map(p=>readFile(p).catch(()=>Buffer.alloc(0))));
  if(valid(Buffer.concat(previous))&&previous.every(b=>b.length>0&&b.length<=8388608))continue;
  let data;
  if(source)data=await readFile(join(source,name));
  else{
    const response=await fetch("https://bergamot.s3.amazonaws.com/models/"+lang+"/"+name,{redirect:"error",signal:AbortSignal.timeout(90000)});
    if(!response.ok)throw Error("Модель недоступна "+name);
    data=Buffer.from(await response.arrayBuffer());
    if(data[0]===31&&data[1]===139)data=gunzipSync(data,{maxOutputLength:size});
  }
  if(!valid(data))throw Error("Ошибка проверки модели "+name);
  for(const [i,p] of paths.entries())await writeFile(p,data.subarray(i*8388608,(i+1)*8388608));
}
// Внутри omni.ja Gecko указывает charset у бинарных ресурсов. Передаём WebAssembly
// проверенные байты из комплекта, сохраняя изоляцию и настройки самого браузера.
const worker=await readFile(join(ui,"node_modules/@browsermt/bergamot-translator/worker/translator-worker.js"),"utf8");
const anchor="Object.assign(Module, {";
if(!worker.includes(anchor)||!worker.includes("WebAssembly.instantiateStreaming(response,"))throw Error("Неизвестный загрузчик Bergamot");
const verified=`if(!response.ok)throw Error();
                const bytes=await response.arrayBuffer();
                const digest=new Uint8Array(await crypto.subtle.digest("SHA-256",bytes));
                if(Array.from(digest,b=>b.toString(16).padStart(2,"0")).join("")!=="95a2b58dd6773bf1b3f345d71f9149928b9f75f4ec9c9064c0b3e42c298671b2")throw Error();
                `;
await writeFile(join(dir,"translator-worker.js"),
  "// Bergamot 0.4.9, MPL-2.0. AltNet verifies the bundled WASM before instantiation.\n"+
  worker.replace(anchor,verified+anchor).replace("WebAssembly.instantiateStreaming(response,","WebAssembly.instantiate(bytes,"));
for(const file of ["bergamot-translator-worker.js","bergamot-translator-worker.wasm"])
  await copyFile(join(ui,"node_modules/@browsermt/bergamot-translator/worker",file),join(dir,file));
console.log("Локальный перевод EN ↔ RU подготовлен");
