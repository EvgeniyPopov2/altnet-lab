// Interaction smoke only. No account data, control labels or page contents
// are written to the output. Never point at a running user's application.
import {strict as assert} from "node:assert";
import {register,community} from "./qa-accounts.mjs";
import {chromium} from "playwright";
import {parseArgs} from "node:util";
import {writeFileSync} from "node:fs";
import {join} from "node:path";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
assert.equal(url,process.env.BROWSER_ORIGIN+"/");
const browser=await chromium.launch();
const log=[],issues=[];
const save=()=>writeFileSync(join(process.env.ALT_QA_OUT,"inspect.json"),JSON.stringify(log));
const sections=["feed","profile","messages","servers","explore","video","mail","security","reputation","browser","builder"];

try{
  for(const [width,profile] of [[1440,"anon"],[390,"fast"]]){
    const exercised=new Set();
    for(const id of sections){
      const ctx=await browser.newContext({viewport:{width,height:890},locale:"ru-RU",acceptDownloads:false,
        permissions:[],serviceWorkers:"block",reducedMotion:"reduce"});
      try{
        const p=await ctx.newPage();
        p.setDefaultTimeout(7500);
        const state={id,width};
        const before=log.length;
        let observed=0;
        const errors=[];
        p.on("pageerror",e=>errors.push(e.name));
        p.on("dialog",async d=>{observed++;await d.dismiss();});
        p.on("filechooser",async f=>{observed++;await f.setFiles([]).catch(()=>{});});
        p.on("download",d=>{observed++;void d.cancel().catch(()=>{});});
        p.on("popup",w=>{observed++;void w.close().catch(()=>{});});
        await ctx.route("**/*",route=>{
          const req=route.request(),u=new URL(req.url());
          if(u.origin!==new URL(url).origin||req.method()!=="GET"||u.pathname.startsWith("/api/"))return route.abort();
          return route.continue();
        });
        await p.addInitScript(profile=>{
          if(window!==window.top)return;
          localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast","panic/security-center"]');
          localStorage.setItem("altnet.profile.v1",profile);
          Object.defineProperty(navigator,"clipboard",{value:{readText:async()=>"",writeText:async()=>{window.qaWrites++;}}});
          window.qaWrites=0;
          for(const method of ["getUserMedia","getDisplayMedia","enumerateDevices"]){
            Object.defineProperty(navigator.mediaDevices,method,{value:async()=>{
              if(method==="enumerateDevices")return [];
              throw new DOMException("Test context","NotAllowedError");
            }});
          }
          window.qaSnapshot=()=>[location.hash,document.body.innerText,window.qaWrites,
            document.activeElement?.getAttribute("data-alt-qa"),document.activeElement?.tagName,document.activeElement?.id,
            ...Array.from(document.querySelectorAll("[aria-pressed],[aria-checked],[aria-expanded],details"),
              n=>[n.getAttribute("aria-expanded"),n.getAttribute("aria-pressed"),n.getAttribute("aria-checked"),n.open])].join("|");
        },profile);
        await p.goto(url+"admin#section/profile");
        await p.locator("[data-identity-state=absent]").waitFor();
        await register(p,["Полярник"],profile);
        if(id==="servers")await community(p);
        if(id==="messages"){
          await p.evaluate(()=>{location.hash="#section/feed";});
          await p.getByRole("button",{name:"Открыть беседу Полярник"}).click();
          await p.locator("section[data-identity-contact]").waitFor();
        }else{
          await p.evaluate(id=>{location.hash="#section/"+id;},id);
          await p.locator(id==="browser"?".browser-return":id==="builder"?".builder-sidebar":'[data-section="'+id+'"]').first().waitFor({state:"attached"});
        }
        await p.waitForTimeout(300);
        const attempted=new Set();
        let escapes=0;
        while(attempted.size<220){
          const candidates=await p.evaluate(()=>{
            const root=document.querySelector("dialog[open]")??document;
            const controls=[...root.querySelectorAll("button[data-alt-qa]:enabled,summary[data-alt-qa]")];
            return controls.sort((a,b)=>Number(a.matches('[aria-pressed="true"],[aria-selected="true"]'))-
              Number(b.matches('[aria-pressed="true"],[aria-selected="true"]'))).filter(b=>!b.closest(".an-rail-links,.altnet-header,[inert],[hidden]")&&
              (!b.closest("details:not([open])")||b.tagName==="SUMMARY")&&
              b.getClientRects().length&&getComputedStyle(b).visibility==="visible"&&
              !b.matches('[aria-disabled="true"]')).map(b=>b.dataset.altQa);
          });
          const key=candidates.find(key=>!attempted.has(key)&&!exercised.has(key));
          if(!key){
            if(escapes++<2&&await p.locator("dialog[open],[role=dialog]:visible").count()){
              await p.keyboard.press("Escape");await p.waitForTimeout(80);continue;
            }
            break;
          }
          attempted.add(key);
          const target=p.locator('[data-alt-qa="'+key+'"]:not(:disabled)').filter({visible:true}).first();
          const previous=observed;
          await p.evaluate(()=>{window.qaBefore=window.qaSnapshot();});
          try{
            await target.click({timeout:950});
          }catch(e){
            if(e.name!=="TimeoutError")throw e;
            log.push({...state,key,result:"blocked"});
            continue;
          }
          exercised.add(key);
          escapes=0;
          await p.waitForTimeout(125);
          const result=await p.evaluate(()=>({
            changed:window.qaBefore!==window.qaSnapshot(),
            alive:document.body.innerText.trim().length>0,
          }));
          if(!result.alive||errors.length)issues.push({...state,key,errors:[...errors]});
          log.push({...state,key,result:result.changed||observed>previous?"changed":"review"});
          if(!result.alive||errors.length||!p.url().startsWith(url))break;
          if(id==="browser"&&!await p.locator(".browser-return").count())break;
          if(id!=="browser"&&id!=="builder"&&!await p.locator('[data-section="'+id+'"]').count()){
            await p.evaluate(id=>{location.hash="#section/"+id;},id);
            await p.waitForTimeout(160);
          }
        }
        assert.deepEqual(errors,[]);
        console.log(width,id,log.length-before,exercised.size);
      }finally{save();await ctx.close();}
    }
  }
  assert.deepEqual(issues,[]);
  assert.ok(new Set(log.filter(r=>r.result!=="blocked").map(r=>r.key)).size>30);
}finally{await browser.close();}
