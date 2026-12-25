// Один изолированный профиль на вкладку. Не обращаться к пользовательскому экземпляру.
import {chromium} from "playwright";
import {createServer} from "vite";
import {register} from "./qa-accounts.mjs";
import {screens} from "./qa-sections.mjs";
import {strict as assert} from "node:assert";
import {existsSync,writeFileSync} from "node:fs";
import {resolve,join} from "node:path";
import {setTimeout as delay} from "node:timers/promises";

const out=resolve(process.argv[2]);
const mark=name=>join(out,name);
assert(existsSync(out)&&!existsSync(mark("ready"))&&!existsSync(mark("release")));
const server=await createServer({cacheDir:mark(".vite-platform-qa"),
  server:{host:"127.0.0.1",port:0,open:false,hmr:false,watch:null},logLevel:"error"});
const failures=[],pages=[],widths=[1440,390,768];
let browser;
try{
  await server.listen();
  const url="http://127.0.0.1:"+server.httpServer.address().port+"/";
  browser=await chromium.launch();
  async function prepare([name,selector],index){
    const c=await browser.newContext({locale:"ru-RU",reducedMotion:"reduce",viewport:{width:1440,height:880}});
    const profile=index%2?"fast":"anon";
    c.on("weberror",()=>failures.push(name+":error"));
    await c.route("**/*",route=>{
      const href=route.request().url();
      if(/^https?:/.test(href)&&!href.startsWith(url))return route.abort();
      return route.continue();
    });
    const p=await c.newPage(),source=await c.newPage();
    p.on("crash",()=>failures.push(name+":crash"));
    p.setDefaultTimeout(25000);
    await source.goto(url+"tests/fixtures/platform-dialog.html");
    await source.evaluate(profile=>{
      localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast","panic/security-center"]');
      localStorage.setItem("altnet.profile.v1",profile);
    },profile);
    await p.goto(url+"admin#section/profile");
    await p.locator("[data-identity-state=absent]").waitFor();
    await register(p,[],profile);
    await p.locator("[data-identity-action=lock]").waitFor({state:"attached"});
    await p.evaluate(id=>{location.hash="#section/"+id;},name);
    const target=p.locator(selector).filter({visible:true}).first();
    await target.waitFor();
    pages.push({name,profile,p,target,source});
  }
  const entries=Object.entries(screens);
  for(let i=0;i<entries.length;i+=3)
    await Promise.all(entries.slice(i,i+3).map((pair,j)=>prepare(pair,i+j)));
  assert.equal(pages.length,12);
  writeFileSync(mark("ready"),String(pages.length));
  const until=Date.now()+240000;
  while(!existsSync(mark("release"))){
    if(existsSync(mark("cancel"))||Date.now()>until)throw Error("Не получен сигнал стенда");
    await delay(250);
  }
  writeFileSync(mark("ui.started"),String(Date.now()),{flag:"wx"});
  const times=[];
  const began=Date.now();
  do{
    const n=times.length,theme=n%2?"pulse":"folio",accent=n%2?"blue":"mint";
    const start=Date.now();
    await Promise.all(pages.map(async({name,p,target,source,profile},j)=>{
      await p.setViewportSize({width:widths[(n+j)%3],height:880});
      await source.evaluate(({theme,accent})=>{
        localStorage.setItem("altnet.appearance.v1",theme);
        localStorage.setItem("altnet.accent.v1",accent);
      },{theme,accent});
      await p.waitForFunction(({theme,accent})=>{
        const d=document.documentElement.dataset;
        return d.appearance===theme&&d.accent===accent;
      },{theme,accent});
      await target.waitFor();
      const state=await p.evaluate(()=>[localStorage.getItem("altnet.profile.v1"),document.documentElement.scrollWidth<=innerWidth+1]);
      assert.deepEqual(state,[profile,true],name);
      if(name==="music"||name==="video"||name==="security")assert.equal(await target.getAttribute(name!=="security"?"data-video-hub":"data-security-center"),profile);
    }));
    assert.deepEqual(failures,[]);
    times.push(Date.now()-start);
    await delay(800);
  }while(Date.now()-began<60000||times.length<12);
  const stats={screens:pages.map(v=>v.name),rounds:times.length,ms:Date.now()-began,
    worstRoundMs:Math.max(...times),checks:pages.length*times.length,failures};
  writeFileSync(mark("ui.json"),JSON.stringify(stats,null,2));
  console.log(stats);
}finally{
  await browser?.close();
  await server.close();
}
