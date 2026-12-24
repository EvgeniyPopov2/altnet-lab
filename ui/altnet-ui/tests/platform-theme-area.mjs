import assert from "node:assert/strict";
import {testPages} from "./qa-test-pages.mjs";

await testPages(async ({p,btn,click,seed,block,current})=>{
  const posts=["Север","Юг"].map((title,i)=>({id:"s"+i,path:"post"+i+".html",
    document:{title,entry:{kind:"post",date:"2026-10-0"+(i+1),author:"Автор",terms:[],fields:{}},blocks:[]}}));
  await seed({blocks:[{id:"posts",type:"loopgrid",source:"post",pageSize:1,sort:"date",descending:true}],
    sitePages:{version:1,activeId:"home",pages:[{id:"home",path:"index.html"},...posts,
      {id:"header",path:"top.html",template:{kind:"header",priority:1,enabled:true},
       document:{title:"Главное меню",blocks:[{id:"logo",type:"p",text:"Северный клуб"}]}}]}});
  const nav=block("posts").getByRole("navigation",{name:"Страницы цикла"});
  await click("Вперёд",nav);assert.match(await nav.innerText(),/2\s*\/\s*2/);
  assert.ok(await btn("Вперёд",nav).isDisabled());
  await click("Назад",nav);assert.ok(await btn("Назад",nav).isDisabled());
  await p.locator('[data-theme-area="header"] button').first().click();
  assert.equal((await current()).title,"Главное меню");
},{desktop:true});
