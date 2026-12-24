// Playwright test process only. No page content, form values or screenshots in coverage.
import {chromium,firefox,webkit} from "playwright";
import {writeFileSync} from "node:fs";
import {join} from "node:path";
import assert from "node:assert/strict";
const entry=process.argv[1].split(/[\\/]/).pop();
const fixtureOrigin={"dialog-panel.mjs":"https://dialog.test","tor-copies-ui.mjs":"https://altnet.test",
  "keeper-playback.mjs":"http://127.0.0.1","private-film.mjs":"http://127.0.0.1",
  "fast-profile.mjs":"http://127.0.0.1","keeper-availability.mjs":"http://127.0.0.1","download-ui.mjs":"http://127.0.0.1","movie-ui.mjs":"http://127.0.0.1"}[entry];
const origin=process.env.BROWSER_ORIGIN;
assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/);
const hits={};
const file=join(process.env.ALT_QA_OUT,"events.json");
const flush=()=>writeFileSync(file,JSON.stringify(hits));
flush();
for(const engine of [chromium,firefox,webkit]){
  const launch=engine.launch.bind(engine);
  engine.launch=async options=>{
    const browser=await launch(options);
    const create=browser.newContext.bind(browser);
    browser.newContext=async opts=>{
      const context=await create(opts);
      const port=process.env.ALT_QA_LOCAL_PORT;
      const allowed=entry==="platform-lock.mjs"&&engine===chromium?"https://identity.test":fixtureOrigin||(["air-tracks.mjs","air-camera.mjs"].includes(entry)&&/^\d+$/.test(port)
        ?"http://127.0.0.1:"+port:origin);
      await context.route("**/*",route=>{
        const url=new URL(route.request().url());
        if(["http:","https:"].includes(url.protocol)&&url.hostname!=="127.0.0.1")return route.abort();
        return route.continue();
      });
      await context.exposeBinding("__altCoverage",({frame},items)=>{
        if(!frame.url().startsWith(allowed+"/")||!Array.isArray(items))return;
        let dirty=false;
        for(const [key,event] of items){
          if(!/^src\/[\w./-]+\.tsx:\d+:\d+$/.test(key)||!["shown","click","input","change","submit"].includes(event))continue;
          const values=hits[key]??=[];
          if(!values.includes(event)){values.push(event);dirty=true;}
        }
        if(dirty)flush();
      });
      await context.addInitScript(expected=>{
        if(location.origin!==expected||window!==window.top)return;
        const seen=new Set(),selector="[data-alt-qa]";
        function record(ele,event){
          const key=ele?.getAttribute("data-alt-qa");
          if(!key||seen.has(key+event))return;
          seen.add(key+event);
          void window.__altCoverage([[key,event]]).catch(()=>{});
        }
        for(const name of ["click","input","change","submit"])document.addEventListener(name,e=>{
          if(e.isTrusted)record(e.target.closest?.(selector),name);
        },true);
        const io=new IntersectionObserver(entries=>{
          for(const {target,isIntersecting} of entries)if(isIntersecting && getComputedStyle(target).visibility==="visible"){
            record(target,"shown");io.unobserve(target);
          }
        });
        new MutationObserver(changes=>{
          for(const change of changes)for(const el of change.addedNodes)if(el.nodeType===1){
            if(el.matches(selector))io.observe(el);
            for(const item of el.querySelectorAll(selector))io.observe(item);
          }
        }).observe(document,{subtree:true,childList:true});
      },allowed);
      return context;
    };
    return browser;
  };
}
