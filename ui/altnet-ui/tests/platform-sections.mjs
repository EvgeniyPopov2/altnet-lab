// Exercise the real appearance listener in an open session. The source of
// the storage events is a second, same-origin tab in the disposable context.
import {chromium} from "playwright";
import {register} from "./qa-accounts.mjs";
import {strict as assert} from "node:assert";
import {parseArgs} from "node:util";
import {writeFileSync} from "node:fs";
import {join} from "node:path";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
const screens={
  profile:".an-preferences",feed:".an-overview",messages:"[data-dialog-empty]",
  servers:".cm-empty h1",video:"[data-video-hub]",explore:"[data-communities]",
  mail:".im-address",reputation:".rep-page",security:"[data-security-center]",
  builder:".builder-sidebar .studio-widgets,button[aria-label='Открыть панель виджетов']",
  browser:".browser-return"
};
const themes=["pulse","folio"],accents=["default","mint","violet","blue","amber"];
const results=[];
const browser=await chromium.launch();
try{
  for(const profile of ["anon","fast"]){
    const c=await browser.newContext({locale:"ru-RU",reducedMotion:"reduce"});
    const p=await c.newPage(),source=await c.newPage();
    await source.goto(url+"tests/fixtures/platform-dialog.html");
    await source.evaluate(profile=>{
      localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast","panic/security-center"]');
      localStorage.setItem("altnet.profile.v1",profile);
    },profile);
    p.setDefaultTimeout(4500);
    const errors=[];
    p.on("pageerror",e=>errors.push(e.message));
    await p.goto(url+"admin#section/profile");
    await p.locator("[data-identity-state=absent]").waitFor();
    await register(p,[]);
    for(const [id,selector] of Object.entries(screens)){
      console.log(profile,id);
      await p.setViewportSize({width:1440,height:900});
      if(id==="browser"){
        await p.evaluate(()=>{location.hash="#section/feed";});
        await p.locator(".an-overview").waitFor();
        const rail=p.locator(".an-rail-links");
        if(!await rail.isVisible())await p.locator(".altnet-desktop-back").click();
        await rail.getByRole("button",{name:"Браузер .alt",exact:true}).click();
      }else await p.evaluate(id=>{location.hash="#section/"+id;},id);
      const target=p.locator(selector).filter({visible:true}).first();
      await target.waitFor();
      if(["security","video"].includes(id))assert.equal(await target.getAttribute(id==="security"?"data-security-center":"data-video-hub"),profile);
      for(const width of [1440,768,390,320]){
        await p.setViewportSize({width,height:width===320?568:width===390?844:900});
        for(const theme of themes)for(const accent of accents){
          await source.evaluate(({theme,accent})=>{
            localStorage.setItem("altnet.appearance.v1",theme);
            localStorage.setItem("altnet.accent.v1",accent);
          },{theme,accent});
          await p.waitForFunction(({theme,accent})=>{
            const d=document.documentElement.dataset;
            return d.appearance===theme&&d.accent===accent;
          },{theme,accent});
          const row={profile,id,width,theme,accent};
          const state=await p.evaluate(({id,selector})=>{
            const visible=n=>!!n?.getClientRects().length&&getComputedStyle(n).visibility!=="hidden";
            const root=document.documentElement;
            return {
              width:root.scrollWidth,
              active:id==="browser"||id==="builder"&&location.hash==="#section/builder"||!!document.querySelector('[data-section="'+id+'"]'),
              rendered:[...document.querySelectorAll(selector)].some(visible),
              buttons:[...document.querySelectorAll("button:enabled")].filter(visible).length,
            };
          },{id,selector});
          assert.ok(state.rendered&&state.active&&state.buttons>0&&state.width<=width+1,JSON.stringify({row,state}));
          assert.deepEqual(errors,[]);
          results.push(row);
        }
      }
      writeFileSync(join(process.env.ALT_QA_OUT,"sections.json"),JSON.stringify(results));
    }
    await c.close();
  }
  assert.equal(results.length,Object.keys(screens).length*2*4*themes.length*accents.length);
}finally{await browser.close();}
