import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {fileURLToPath} from "node:url";
import {chromium} from "playwright";
import {createServer} from "vite";

const vectors=JSON.parse(execFileSync(process.env.PYTHON || "python3",["-B",
  fileURLToPath(new URL("../../../tests/air-prism.py",import.meta.url)),"--vectors"],{encoding:"utf8"}));
const server=await createServer({server:{host:"127.0.0.1",port:0},logLevel:"error"});
let browser;
try {
  await server.listen();
  browser=await chromium.launch({executablePath:process.env.DESIGN_BROWSER || undefined});
  const page=await browser.newPage();
  await page.goto(`http://127.0.0.1:${server.httpServer.address().port}/tests/fixtures/native-voice.html`);
  const result=await page.evaluate(async vectors=>{
    const {TrackDisplay}=await import("/src/core/rtc/airTrackMedia.ts");
    const display=new TrackDisplay({v:3,id:"c",source:"screen",format:"720p30",codec:"altnet-prism-1"},
      ()=>{throw Error("Ошибка декодирования");});
    document.body.append(display.canvas);
    const digest=async()=>{
      const ctx=display.canvas.getContext("2d");
      const {data}=ctx.getImageData(0,0,256,144);
      const rgb=new Uint8Array(256*144*3);
      for(let i=0,j=0;i<data.length;i+=4){rgb[j++]=data[i];rgb[j++]=data[i+1];rgb[j++]=data[i+2];}
      return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",rgb)),n=>n.toString(16).padStart(2,"0")).join("");
    };
    const waitFor=async expected=>{
      const end=performance.now()+4000;
      while(performance.now()<end){
        await new Promise(resolve=>requestAnimationFrame(resolve));
        if(display.canvas.width===256 && display.canvas.height===144 && await digest()===expected) return;
      }
      const ctx=display.canvas.getContext("2d");
      const samples=[[16,26],[4,4],[80,94],[16,67],[16,30]].map(([x,y])=>[x,y,...ctx.getImageData(x,y,1,1).data]);
      throw Error("Хеш пикселей экрана отличается от оригинала "+expected+" / "+await digest()+" "+JSON.stringify(samples));
    };
    try {
      display.append([vectors[0]]);await waitFor(vectors[0].sha256);
      // Потеряли родительский кадр. Экран остаётся на точной опоре до новой.
      display.append([vectors[2]]);
      await new Promise(resolve=>setTimeout(resolve,80));
      if(await digest()!==vectors[0].sha256) throw Error("Применена дельта к чужой опоре.");
      display.append([vectors[3]]);await waitFor(vectors[3].sha256);
      const independent={...vectors[0],ms:110};
      display.append([independent]);await waitFor(independent.sha256);
      const packed=Uint8Array.from(atob(vectors[1].data),c=>c.charCodeAt(0));
      new DataView(packed.buffer).setUint32(8,110);
      display.append([{ms:120,data:btoa(String.fromCharCode(...packed))}]);
      await waitFor(vectors[1].sha256);

      // Переход на реальный VP8, затем немедленный возврат к точной опоре.
      const surface=document.createElement("canvas");surface.width=256;surface.height=144;
      const ctx=surface.getContext("2d");ctx.fillStyle="#00dd22";ctx.fillRect(0,0,256,144);
      let chunk;
      const encoder=new VideoEncoder({output:c=>{chunk=c;},error:e=>{throw e;}});
      encoder.configure({codec:"vp8",width:256,height:144,latencyMode:"realtime",bitrate:250000,framerate:15});
      const frame=new VideoFrame(surface,{timestamp:150000});
      try {encoder.encode(frame,{keyFrame:true});await encoder.flush();}finally{frame.close();encoder.close();}
      const media=new Uint8Array(4+chunk.byteLength);media.set([65,80,1,0]);chunk.copyTo(media.subarray(4));
      display.append([{ms:150,data:btoa(String.fromCharCode(...media))}]);
      const until=performance.now()+3000;
      for(;;){
        await new Promise(resolve=>requestAnimationFrame(resolve));
        const [r,g]=display.canvas.getContext("2d").getImageData(2,2,1,1).data;
        if(g>130 && r<50)break;
        if(performance.now()>until)throw Error("Не выведен кадр движения.");
      }
      display.append([{...vectors[0],ms:220}]);await waitFor(vectors[0].sha256);
      return "exact RGB / skipped reference / VP8 / exact RGB";
    } finally {display.close();}
  },vectors);
  assert.match(result,/exact RGB/);console.log(result);
}finally{await browser?.close();await server.close();}
