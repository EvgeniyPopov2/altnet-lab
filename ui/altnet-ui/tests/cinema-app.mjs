// Изолированные окна Vite. В тесте заменены только хранилище публичных CAR и доставка между окнами.
import {chromium} from "playwright";
import {join} from "node:path";
import {readFileSync,writeFileSync} from "node:fs";
import assert from "node:assert/strict";
import {createHash} from "node:crypto";

const base=process.env.ALTNET_TEST_URL,dir=process.env.ALTNET_SHOTS;
if(new URL(base).hostname!=="127.0.0.1")throw Error("Только локальный стенд");
const film=JSON.parse(readFileSync(join(dir,"screening.json")));
const music=readFileSync(join(dir,"media-fixture3/public-mp3-0.webm")).toString("base64");
const client=await chromium.launch({args:["--autoplay-policy=no-user-gesture-required"]});
const errors=[],pages=[],cards=[],tag="c123456789012345";
const player=p=>p.frameLocator(".cinema-deck iframe").locator("video");
const screen=async(p,name)=>p.screenshot({path:join(dir,name+".png"),animations:"disabled"});
let sent=0;
try{
  for(const [i,name] of ["Маяк","Север","Орбита"].entries()){
    const p=await client.newPage({viewport:{width:1360,height:910},reducedMotion:"reduce",locale:"ru-RU"});
    pages.push(p);
    p.setDefaultTimeout(9000);
    p.on("pageerror",e=>errors.push(e.message));
    await p.route(/^https?:/,async route=>{
      const u=new URL(route.request().url());
      if(u.origin!==base){errors.push("Внешний запрос");return route.abort();}
      if(!["/src/screens/VideoHub.tsx","/src/core/sites/movieLibrary.ts"].includes(u.pathname))return route.continue();
      const response=await route.fetch();
      const body=(await response.text()).replaceAll("workspaceRecords()","window.testRecords");
      return route.fulfill({response,body});
    });
    await p.addInitScript(()=>{
      if(window.top!==window)return;
      localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');
      localStorage.setItem("altnet.appearance.v1","pulse");
      localStorage.setItem("altnet.profile.v1","fast");
    });
    await p.goto(base+"/admin#section/profile");
    await p.locator('[data-identity-state=absent]').waitFor();
    cards.push(await p.evaluate(async({i,name,film,tag,music})=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      window.client=a;
      await a.register({name,callsign:"Сигнал-"+i,fastName:name,fastCallsign:"Станция-"+i,deviceName:"Стенд",password:crypto.randomUUID()});
      if(!i)await a.rename("fast",{name,callsign:"Станция",showcase:{glyph:"comet",palette:"frost",bio:"Клуб",items:[
        {title:"▶ #"+tag+" ◈1e Полярный кинотеатр",cid:film.cid}]}});
      const {makeMovie}=await import("/src/core/sites/movieLibrary.ts");
      const bytes=s=>Uint8Array.from(atob(s),x=>x.charCodeAt(0));
      const data=new Map(Object.entries(film.files).map(([k,v])=>[k,bytes(v)]));
      const plan=await makeMovie("Пульс · Северное сияние",[new File([bytes(music)],"test.webm",{type:"audio/webm"})],()=>{},new AbortController().signal);
      window.song=plan.root;
      data.set(plan.root,plan.car);
      for(const [k,read] of plan.parts)data.set(k,await read());
      window.loads=0;
      window.testRecords={batch:async(bucket,[{cid,volume,profile}])=>{
        if(bucket!=="site-transport"||profile!=="fast")throw Error("Неверный профиль");
        window.loads++;
        return [data.get(volume??cid).slice().buffer];
      }};
      const me=a.getSnapshot().profiles.fast;
      return {id:me.id,device:me.deviceId,token:await a.exportCard("fast")};
    },{i,name,film,tag,music}));
  }
  const [host,b,c]=pages;
  for(const [i,p] of pages.entries()){
    await p.evaluate(async list=>{
      for(const x of list)await window.client.trustContact("fast",x.token,x.id);
      location.hash="#section/explore";
    },i?[cards[0]]:cards.slice(1));
    if(i)await p.locator("[data-community] summary").first().click();
    await p.locator(i?"[data-community-join]":"[data-community-open]").first().click();
    await p.locator("[data-community-room]").waitFor();
  }
  await host.exposeFunction("deliver",async(op,raw)=>{
    if(op!=="airChannelSync")return {airError:"Отключено"};
    const {contact,device,token}=JSON.parse(raw);
    assert(!token.includes(film.cid)&&!token.includes(tag));
    const i=cards.findIndex(c=>c.id===contact&&c.device===device);
    assert(i>0);
    await pages[i].evaluate(async({id,device,token})=>{
      const a=window.client;
      await a.rooms("fast",a.getSnapshot().profiles.fast.id,{op:"incoming",id,device,token});
    },{id:cards[0].id,device:cards[0].device,token});
    sent++;
    return {id:createHash("sha256").update(token).digest("hex")};
  });
  await host.evaluate(async({tag,cards})=>{
    const {snapshotFor,hosted}=await import("/src/core/communities/rooms.ts");
    const a=window.client,id=cards[0].id;
    window.altNetVoice={air:window.deliver};
    for(const {id:other,device} of cards.slice(1)){
      const peer={id:other,device};
      const {state}=await a.rooms("fast",id,{op:"edit",tag,edit:{op:"grant",peer,role:"reader",chat:true}});
      await a.rooms("fast",id,{op:"enable",peer,packet:snapshotFor(hosted(state,tag),peer)});
    }
  },{cards,tag});
  await host.locator(".cinema-start summary").click();
  await host.getByText("Начать показ",{exact:true}).click();
  await host.locator('.deck-main[aria-label="Пауза"]').click();
  await host.locator('.deck-main[aria-label="Воспроизвести"]').waitFor();
  for(const p of [b,c]){
    await p.locator("[data-cinema-join]").waitFor();
    assert.equal(await p.evaluate(()=>window.loads),0);
    if(p===b)await screen(p,"cinema-room");
    await p.locator("[data-cinema-join]").click();
    await p.frameLocator(".cinema-deck iframe").locator('video[src^="blob:"]').waitFor();
    await p.locator('.deck-main[aria-label="Воспроизвести"]').waitFor();
  }
  await player(host).evaluate(v=>v.currentTime=1.5);
  for(const p of [b,c])await player(p).evaluate(v=>new Promise((resolve,reject)=>{
    const t=setInterval(()=>{if(v.paused&&Math.abs(v.currentTime-1.5)<.2){clearInterval(t);resolve();}},60);
    setTimeout(()=>{clearInterval(t);reject(Error("Нет перемотки"));},6000);
  }));
  await host.locator(".deck-main").click();
  for(const p of [b,c])await p.locator('.deck-main[aria-label="Пауза"]').waitFor();
  await b.locator(".deck-main").click();
  await b.getByText("К эфиру",{exact:true}).waitFor();
  await b.locator('.deck-main[aria-label="Воспроизвести"]').waitFor();
  assert(await player(b).evaluate(v=>v.paused));
  assert(await player(c).evaluate(v=>!v.paused));
  await b.locator(".deck-sync").click();
  await b.locator('.deck-main[aria-label="Пауза"]').waitFor();
  await host.locator(".deck-main").click();
  await b.locator('.deck-main[aria-label="Воспроизвести"]').waitFor();
  assert.equal(await player(b).evaluate(v=>v.controls),false);
  await b.getByLabel("Громкость",{exact:true}).press("ArrowLeft");
  await b.waitForTimeout(140);
  assert.equal(await player(b).evaluate(v=>v.volume),.98);
  assert.equal(await player(c).evaluate(v=>v.volume),1);
  await screen(b,"cinema-view");
  await b.getByLabel("На весь экран",{exact:true}).click();
  await b.locator(".an-wide").waitFor();
  assert((await b.locator(".vh-frame").boundingBox()).height>650);
  await b.keyboard.press("Escape");
  await b.locator(".an-wide").waitFor({state:"detached"});
  await b.locator('[data-media-mode="expanded"]').waitFor();
  await host.locator("[data-video-close]").click();
  for(const p of [b,c])await p.locator("[data-video-player]").waitFor({state:"detached"});
  await host.locator("[data-video-link]").click();
  await host.locator("[data-video-address]").fill(await host.evaluate(()=>window.song));
  await host.locator("[data-video-address]").press("Enter");
  await host.locator('.deck-main[aria-label="Пауза"]').waitFor();
  const at=await player(host).evaluate(v=>{v.dataset.keep="true";return v.currentTime});
  await host.getByLabel("Свернуть плеер").click();
  for(const name of ["Путешествия","Сообщения"]){
    await host.locator('.an-rail-link[aria-label="'+name+'"]').click();
    await host.waitForTimeout(500);
    if(name==="Путешествия")await screen(host,"music-explore");
    assert(await player(host).evaluate((v,t)=>!v.paused&&v.currentTime>t&&v.dataset.keep==="true",at));
  }
  await screen(host,"background");
  const box=host.locator(".cinema-deck"),grip=await host.locator(".deck-grip").boundingBox();
  const old=await box.boundingBox();
  await host.mouse.move(grip.x+9,grip.y+9);
  await host.mouse.down();
  await host.mouse.move(grip.x-120,grip.y-100,{steps:5});
  await host.mouse.up();
  assert((await box.boundingBox()).x<old.x-100);
  assert(await player(host).evaluate(v=>!v.paused&&v.dataset.keep==="true"));
  await host.evaluate(async()=>{const {setPrivacyProfile}=await import("/src/core/settings/profile.ts");await setPrivacyProfile("anon")});
  await host.locator("[data-video-player]").waitFor({state:"detached"});
  assert.deepEqual(errors,[]);
  writeFileSync(join(dir,"cinema-app.json"),JSON.stringify({windows:3,sent,explicitJoin:true,personalPause:true,seek:true,resync:true,stop:true,background:true,profileSwitch:true,drag:true,volume:true,fullWindow:true},null,2));
  console.log("Проверены кинозал, два зрителя, переключение раздела и профиля",sent);
}catch(e){
  console.log(errors.slice(0,3));
  for(const [i,p] of pages.entries()){
    console.log(i,await p.evaluate(()=>[location.hash.slice(0,20),document.querySelector('[role=alert]')?.innerText?.slice(0,130),window.loads]));
    await screen(p,"app-debug"+i);
  }
  throw e;
}finally{await client.close();}
