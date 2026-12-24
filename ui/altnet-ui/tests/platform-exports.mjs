// Re-open generated artifacts; a successful download alone does not count.
import {strict as assert} from "node:assert";
import {parseArgs} from "node:util";
import {chromium,firefox} from "playwright";
import {readFile} from "node:fs/promises";
import JSZip from "jszip";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
for(const engine of [chromium,firefox]){
  const browser=await engine.launch();
  try{
    for(const width of [390,1440]){
      const p=await browser.newPage({viewport:{width,height:840},reducedMotion:"reduce"});
      const errors=[];
      p.on("pageerror",e=>errors.push(e.message));
      p.setDefaultTimeout(7500);
      await p.addInitScript(()=>{
        if(window!==window.top)return;
        localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');
        localStorage.setItem("altnet.sitebuilder.v1",JSON.stringify({
          title:"Полярный круг",blocks:[{id:"north",type:"p",text:"Северное сияние"}]
        }));
        Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{window.qaCopy=text;}}});
      });
      await p.goto(url+"admin#section/builder");
      const button=(name,root=p)=>root.getByRole("button",{name,exact:true});
      const details=p.locator(".studio-more");
      await details.waitFor();
      const choose=async name=>{
        if(!await details.evaluate(d=>d.open))await details.locator("summary").click();
        await button(name,details).click();
      };
      const download=async(name,ext)=>{
        const [file]=await Promise.all([p.waitForEvent("download"),choose(name)]);
        assert.ok(file.suggestedFilename().endsWith("."+ext));
        return readFile(await file.path());
      };
      await choose(/Тема приложения/);
      const html=await download("Экспорт HTML","html");
      assert.match(html.toString(),/Северное сияние/);
      const zip=await JSZip.loadAsync(await download("Экспорт ZIP","zip"),{checkCRC32:true});
      const index=Object.keys(zip.files).find(name=>/(^|\/)index\.html$/.test(name));
      assert.ok(index);
      assert.match(await zip.file(index).async("string"),/Северное сияние/);
      const car=await download("IPFS-пакет CAR","car");
      const status=p.getByRole("status").filter({hasText:"Пакет CAR"});
      await button("Копировать CID",status).click();
      const root=await status.locator("code").innerText();
      assert.equal(await p.evaluate(()=>window.qaCopy),root);
      const verified=await p.evaluate(async bytes=>{
        const {verifySitePackage}=await import("/src/core/sites/ipfsSitePackage.ts");
        const opened=await verifySitePackage(new Uint8Array(bytes),window.qaCopy);
        return opened.pages[0].html.includes("Северное сияние");
      },Array.from(car));
      assert.equal(verified,true);
      await button("Закрыть",status).click();
      await choose("Раздача через Tor");
      const panel=p.locator('section[aria-label="Временная раздача через Tor"]');
      await panel.waitFor();
      await button("Скрыть",panel).click();
      await panel.waitFor({state:"detached"});
      assert.deepEqual(errors,[]);
      console.log(width,engine.name(),"HTML, ZIP, CAR");
      await p.close();
    }
  }finally{await browser.close();}
}
