// All ordered transitions between the nine main sections. Browser is an
// overlay, so check the return destination from each section separately.
import assert from "node:assert/strict";
import {chromium} from "playwright";
import {parseArgs} from "node:util";
import {writeFileSync} from "node:fs";
import {join} from "node:path";
import {randomUUID} from "node:crypto";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
const screens={
  profile:["Профиль",".an-preferences"],
  feed:["Лента",".an-overview"],
  messages:["Сообщения","[data-dialog-empty]"],
  servers:["Серверы",".cm-empty h1"],
  video:["Видео","[data-video-hub]"],
  explore:["Путешествия","[data-communities]"],
  mail:["Почта",".im-address"],
  reputation:["Репутация",".rep-page"],
  security:["Безопасность","[data-security-center]"],
};
const ids=Object.keys(screens),seen=[];
const edges=new Map(ids.map(id=>[id,ids.filter(x=>x!==id)]));
const stack=["profile"],tour=[];
while(stack.length){
  const next=edges.get(stack.at(-1)).pop();
  if(next)stack.push(next);
  else tour.unshift(stack.pop());
}
assert.equal(tour.length,ids.length*(ids.length-1)+1);
const browser=await chromium.launch();
try{
  const p=await browser.newPage({viewport:{width:1440,height:900},locale:"ru-RU",reducedMotion:"reduce"});
  p.setDefaultTimeout(7500);
  const errors=[];
  p.on("pageerror",e=>errors.push(e.message));
  await p.addInitScript(()=>{if(window===window.top)localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast","panic/security-center"]');});
  await p.goto(url+"admin#section/profile");
  await p.locator("[data-identity-state=absent]").waitFor();
  const password=randomUUID();
  await p.evaluate(async password=>{
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    await a.register({name:"Север",callsign:"Заря",fastName:"Лёд",fastCallsign:"Ветер",deviceName:"Стенд",password});
  },password);
  const header=p.locator(".altnet-header"),rail=p.locator(".an-rail-links");
  const button=(root,name)=>root.getByRole("button",{name,exact:true});
  async function links(){
    if(!await rail.isVisible())await header.locator(".altnet-desktop-back").click();
    assert.equal(await rail.locator("button").count(),10);
  }
  async function verify(id){
    await p.locator('[data-section="'+id+'"] '+screens[id][1]).first().waitFor();
    assert.equal(await p.locator(".altnet-client-layout").isVisible(),true);
    assert.deepEqual(errors,[]);
  }
  const save=()=>writeFileSync(join(process.env.ALT_QA_OUT,"transitions.json"),JSON.stringify(seen));
  for(const [profile,label] of [["anon","Анонимный"],["fast","Быстрый"]]){
    const pick=button(header,label);
    if(await pick.getAttribute("aria-pressed")!=="true")await pick.click();
    assert.equal(await pick.getAttribute("aria-pressed"),"true");
    const overlay=new Set(),moved=new Set();
    for(const [i,id] of tour.entries()){
      if(i){
        await links();await button(rail,screens[id][0]).click();
      }
      await verify(id);
      if(id==="security")await p.locator('[data-security-center="'+profile+'"]').waitFor();
      if(id==="video")await p.locator('[data-video-hub="'+profile+'"]').waitFor();
      if(i){
        moved.add(tour[i-1]+"/"+id);
        seen.push([label,screens[tour[i-1]][0],screens[id][0]]);save();
      }
      if(!overlay.has(id)){
        await links();
        await button(rail,"Браузер .alt").click();
        await p.locator(".browser-return").waitFor();
        assert.equal(await p.locator(".altnet-client-layout").isVisible(),false);
        await p.locator(".browser-return").click();
        await verify(id);
        seen.push([label,screens[id][0],"Браузер и обратно"]);save();overlay.add(id);
      }
    }
    assert.equal(moved.size,72);
    assert.equal(overlay.size,9);
  }
  await links();await button(rail,"Почта").click();await verify("mail");
  const panic=button(header,"Паника");
  await panic.click();
  await p.getByText("Почта приостановлена в режиме паники.").waitFor();
  assert.equal(await p.locator(".im-address").count(),0);
  await button(rail,"Браузер .alt").click();
  await p.getByText("Браузер остановлен в режиме паники.").waitFor();
  await button(p,"Перейти в профиль").click();
  await verify("profile");
  await button(p,"Выключить панику").click();
  assert.equal(await panic.getAttribute("aria-pressed"),"false");
  await p.locator("[data-identity-state=locked]").waitFor();
  await button(rail,"Почта").click();
  await p.getByText("Для доступа к почте откройте профиль AltNet.").waitFor();
  assert.equal(await p.locator(".im-address").count(),0);
  await p.locator(".an-rail-footer button").click();await verify("profile");
  await p.locator("[data-identity-field=password]:visible").fill(password);
  await p.locator("[data-identity-action=unlock]:visible").click();
  await p.locator("[data-identity-state=unlocked]").waitFor();
  await button(rail,"Почта").click();await verify("mail");
  await p.locator(".an-rail-footer button").click();await verify("profile");
  for(const name of ["Анонимный","Быстрый","Анонимный"]){
    await p.locator(".an-profile-options button",{hasText:name}).click();
    assert.equal(await button(header,name).getAttribute("aria-pressed"),"true");
  }
  await p.locator(".an-pref-row",{hasText:"Тема интерфейса"}).click();
  await p.locator("dialog[open]").first().waitFor();await p.keyboard.press("Escape");
  await p.locator(".an-pref-row",{hasText:"Голос и видео"}).click();
  await p.locator(".vv-dialog[open]").waitFor();await p.keyboard.press("Escape");
  await p.locator(".an-pref-row",{hasText:"Центр безопасности"}).click();
  await verify("security");
  console.log("Transitions",seen.length,"panic, recovery, profile switches OK");
}finally{await browser.close();}
