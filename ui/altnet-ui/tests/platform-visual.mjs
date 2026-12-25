// Проверяем результат каскада и реально загруженные иконки в каждой теме.
import {strict as assert} from "node:assert";
import {join} from "node:path";
export async function checkPalette(page,width,out,name){
  const root=page.locator(".altnet-builder");
  await root.waitFor();
  const open=page.getByLabel("Открыть панель виджетов",{exact:true});
  if(await open.isVisible())await open.click();
  const tools=page.locator(".studio-group [data-widget]");
  await tools.first().waitFor();
  const count=await tools.count();
  assert.ok(count>=40);
  let min=21;
  for(const theme of ["dark","light"]){
    if(await root.getAttribute("data-editor-theme")!==theme)
      await page.locator('button[aria-label$="тему конструктора"]').click();
    if(await open.isVisible()&&!await tools.first().isVisible())await open.click();
    await tools.first().waitFor();
    await page.evaluate(()=>document.fonts.ready);
    await tools.first().hover();
    await page.waitForFunction(t=>document.querySelector(".altnet-builder")?.dataset.editorTheme===t,theme);
    const results=await tools.evaluateAll(async (items,theme)=>{
      const luminance=rgb=>rgb.match(/\d+(?:\.\d+)?/g).slice(0,3).reduce((sum,x,i)=>{
        const c=Number(x)/255;
        return sum+[.2126,.7152,.0722][i]*(c<=.04045?c/12.92:((c+.055)/1.055)**2.4);
      },0);
      const ratio=(a,b)=>Math.max((a+.05)/(b+.05),(b+.05)/(a+.05));
      return Promise.all(items.map(async el=>{
        const img=el.querySelector("img");await img?.decode();
        const style=getComputedStyle(el),bg=luminance(style.backgroundColor);
        const icon=img&&getComputedStyle(img).filter;
        const text=el.querySelector("span");
        const selected=getComputedStyle(text,"::selection");
        const selection=ratio(luminance(selected.color),luminance(selected.backgroundColor));
        const score=ratio(luminance(style.color),bg);
        const ok=img?.naturalWidth&&el.draggable&&el.clientHeight>=44&&el.scrollWidth<=el.clientWidth+1&&
          icon.includes("brightness(0)")&&icon.includes("invert(1)")===(theme==="dark")&&
          ratio(theme==="dark"?1:0,bg)>=3&&score>=4.5&&selection>=4.5;
        return {ok,score,label:el.dataset.widget,icon,selection,bg,theme,w:el.scrollWidth,c:el.clientWidth,h:el.clientHeight,d:el.draggable};
      }));
    },theme);
    assert.deepEqual(results.filter(r=>!r.ok).slice(0,3),[]);
    min=Math.min(min,...results.map(r=>r.score));
    await page.screenshot({path:join(out,name+"-"+theme+".png")});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  }
  if(width===1440){
    const from=page.locator('[data-widget="heading"]').first();
    const target=page.locator("[data-insert-slot]").first();
    const before=await page.locator("[data-canvas-block]").count();
    await from.dragTo(target);
    await page.waitForFunction(n=>document.querySelectorAll("[data-canvas-block]").length===n+1,before);
    assert.equal(await page.locator("[data-dragging]").count(),0);
  }
  return {count,minContrast:Number(min.toFixed(2)),drag:width===1440};
}

// Проверяем вычисленные цвета элементов, пропуская только поверхности с градиентом.
// Смесь полупрозрачных цветов считаем в порядке наложения на однотонную подложку.
export function checkWorkspaceColors(){
  function rgba(c){
    const rgb=c.match(/^rgba?\((.*)\)$/)?.[1].split(/,\s*/).map(Number);
    if(!rgb||rgb.some(x=>!Number.isFinite(x)))throw Error(c);
    return [rgb[0],rgb[1],rgb[2],rgb[3]??1];
  }
  const layer=(front,back)=>back.slice(0,3).map((v,i)=>front[i]*front[3]+v*(1-front[3]));
  const lum=c=>c.slice(0,3).reduce((s,x,i)=>{
    const l=x/255;
    return s+[.2126,.7152,.0722][i]*(l<=.04045?l/12.92:((l+.055)/1.055)**2.4);
  },0);
  const ratio=(f,b)=>{
    const x=lum(layer(f,b))+.05,y=lum(b)+.05;
    return Math.max(x,y)/Math.min(x,y);
  };
  const badges=document.querySelectorAll([
    ".an-rail-link span",".an-rail-footer button",".altnet-mobile-nav button",
    ".gs-panel>details>summary",".gs-opt small",".gs-pair b",".gs-pair p",
    ".bd-scope button",".bd-hint",".ms-library .vh-action",".lm-select small",
  ].join(","));
  const errors=[];
  let min=21,n=0;
  for(const el of badges){
    if(!el.getClientRects().length||getComputedStyle(el).visibility==="hidden"||el.disabled)continue;
    const stack=[];
    for(let parent=el;parent;parent=parent.parentElement){
      const st=getComputedStyle(parent);
      if(st.backgroundImage!=="none")break;
      const bg=rgba(st.backgroundColor);
      if(bg[3])stack.push(bg);
      if(bg[3]===1)break;
    }
    if(stack.at(-1)?.[3]!==1)continue;
    const bg=stack.reverse().reduce((back,front)=>layer(front,back));
    const fg=rgba(getComputedStyle(el).color);
    const selection=getComputedStyle(el,"::selection");
    const text=ratio(fg,bg);
    const selected=ratio(rgba(selection.color),layer(rgba(selection.backgroundColor),bg));
    const limit=el.textContent.trim()?4.5:3;
    if(text<limit||selected<limit)errors.push([el.className,el.textContent.slice(0,18),text,selected]);
    n++;min=Math.min(min,text,selected);
  }
  return {n,min:Number(min.toFixed(2)),errors};
}
