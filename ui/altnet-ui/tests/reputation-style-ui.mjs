import assert from "node:assert/strict";
import {chromium} from "playwright";
import {CID} from "multiformats/cid";
import {sha256} from "multiformats/hashes/sha2";
const browser=await chromium.launch({executablePath:process.env.DESIGN_BROWSER || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"});
const base=process.env.ALTNET_TEST_URL || "http://127.0.0.1:5189",password="Test protected profile reputation",errors=[];
const shots=process.env.ALTNET_SHOTS;
async function test(appearance) {
  const page=await browser.newPage({viewport:{width:1440,height:960},locale:"ru-RU",reducedMotion:"reduce"});
  page.setDefaultTimeout(12000);
  page.on("pageerror",e=>errors.push(e.message));
  await page.addInitScript(mode=>{
    localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');
    localStorage.setItem("altnet.appearance.v1",mode);
    if(mode==="folio")localStorage.setItem("altnet.accent.v1","blue");
  },appearance);
  const el=sel=>page.locator(sel);
  const action=name=>el('[data-identity-action="'+name+'"]:visible').click();
  await page.goto(base+"/admin#section/profile");
  await el('[data-identity-open="register"]:visible').click();
  for(const [key,value] of Object.entries({name:"Север",callsign:"Полюс",fastName:"Лада",fastCallsign:"Маяк",deviceName:"Станция",password,confirmPassword:password}))
    await el('[data-identity-field="'+key+'"]:visible').fill(value);
  await action("register");
  await page.getByText("Показать код восстановления",{exact:true}).click();
  await page.getByRole("checkbox",{name:"Я сохранил копию и код отдельно"}).check();
  await action("backup-done");
  const ratings=async()=>{await page.evaluate(()=>location.hash="#section/reputation");await el(".rep-page").waitFor();};
  await ratings();
  assert.equal(await el("html").getAttribute("data-appearance"),appearance);
  await el(".rep-tabs button:last-child").click();
  const subject=el('.rep-composer input[placeholder="bafy…"]');
  const label=el('.rep-composer input[maxlength="120"]');
  const save=()=>el(".rep-composer .rep-save").click();
  const rows=el(".rep-personal .rep-item");
  await subject.fill("invalid");await save();await el(".rep-composer [role=alert]").waitFor();
  const ids=[];
  for(const [title,mark] of [["Атлас ночного неба","trusted"],["Карта веломаршрутов","caution"],["Копия архива","blocked"],["Звуки заповедника","trusted"]]){
    const id=CID.createV1(0x55,await sha256.digest(new TextEncoder().encode(title))).toString();
    ids.push(id);await subject.fill(id);await label.fill(title);
    await el(".rep-composer select").selectOption(mark);await save();
    await rows.getByText(title,{exact:true}).waitFor();
  }
  await el(".rep-jump").click();
  await el('[data-reputation-subject]').selectOption("content");
  await el('[data-reputation-target-cid]').fill(ids[0]);await el('[data-reputation-summary]').click();
  await el("[data-reputation-summary]:enabled").waitFor();
  assert.equal(await el("[data-reputation-network] [role=alert]").count(),0);
  await el(".rep-scroll").evaluate(e=>e.scrollTop=0);
  for(const width of [1440,1024,768,390,320]) {
    await page.setViewportSize({width,height:width<=390?844:960});
    await page.waitForTimeout(210);
    if(width<=390){
      await el(".rep-create").click();
      assert.equal(await page.evaluate(()=>document.activeElement?.id),"rep-add");
      await el(".rep-back").click();
      assert.equal(await page.evaluate(()=>document.activeElement?.id),"rep-saved");
      await el(".rep-scroll").evaluate(e=>e.scrollTop=0);
    }
    const overflow=await el(".rep-scroll,.rep-page,.rep-work,.rep-composer,.rep-personal,.rep-item,.rep-exchange").evaluateAll(nodes=>nodes.filter(n=>n.scrollWidth>n.clientWidth+1).map(n=>n.className));
    assert.deepEqual(overflow,[],appearance+" "+width+" "+overflow);
    if(shots && [1440,390].includes(width)) {
      const file=shots+"-"+appearance+"-"+width;
      await page.screenshot({path:file+".png"});
      if(width===390) {
        await el(".rep-personal").evaluate(e=>e.scrollIntoView({block:"start"}));
        await page.screenshot({path:file+"-list.png"});
      }
    }
  }
  await el("[data-rep-filter=caution]").click();assert.equal(await rows.count(),1);
  await el(".rep-search input").fill("атлас");assert.equal(await rows.count(),0);
  await page.getByText("Сбросить фильтры",{exact:true}).click();assert.equal(await rows.count(),4);
  await el(".rep-filters select").selectOption("person");assert.equal(await rows.count(),0);
  await el(".rep-filters select").selectOption("content");
  await el(".rep-search input").fill(ids[1]);assert.equal(await rows.count(),1);
  await rows.locator("summary").click();assert.equal(await rows.locator("small").innerText(),ids[1]);
  await rows.locator('[title="Изменить"]').click();
  assert.ok(await subject.evaluate(e=>e.readOnly));
  await label.fill("Дороги Севера");await el(".rep-composer select").selectOption("trusted");await save();
  await rows.getByText("Дороги Севера",{exact:true}).waitFor();
  await rows.locator(".rep-mark-trusted").waitFor();
  await rows.locator('[title="Поделиться"]').click();await el("#rep-share-title").waitFor();
  await el('[aria-labelledby="rep-share-title"] button.rep-save').click();
  await el('[aria-label="Подписанная отметка"]').waitFor();
  await page.getByRole("button",{name:"Закрыть",exact:true}).last().click();
  await rows.locator('[title="Удалить"]').click();await rows.waitFor({state:"detached"});
  await page.evaluate(()=>location.hash="#section/profile");await action("lock");await el('[data-identity-action="unlock"]:visible').waitFor();
  await ratings();assert.equal(await rows.count(),0);assert.equal(await el(".rep-composer").count(),0);
  await page.close();
  console.log(appearance,"320–1440 · search, edit, share, remove, lock passed");
}
try{for(const mode of ["pulse","folio"])await test(mode);assert.deepEqual(errors,[]);} finally {await browser.close();}
