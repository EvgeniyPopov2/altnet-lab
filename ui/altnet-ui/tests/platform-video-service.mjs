import assert from "node:assert/strict";
import {join} from "node:path";
import {execFileSync} from "node:child_process";
import {testPages} from "./qa-test-pages.mjs";


const [raw]=JSON.parse(execFileSync(process.execPath,["tests/movie-fixture.mjs","--hd","--continuity"],{windowsHide:true,maxBuffer:36000000}));
const film=Buffer.from(raw,"base64");
assert.ok(film.length>8*1024**2);
await testPages(async({p,url,click,btn,width})=>{
  p.setDefaultTimeout(20000);
  const out=process.env.ALT_QA_OUT;
  const external=[];
  await p.route(/^https?:/,async route=>{
    const location=new URL(route.request().url());
    if(location.origin!==new URL(url).origin){
      // Блокируем все внешние обращения, отдельно учитываем вставку браузерной защиты стенда.
      if(/^(ff|gc)\.kis\.v2\.scr\.kaspersky-labs\.com$/.test(location.hostname))console.log("Заблокирован запрос защиты браузера",location.hostname);
      else external.push(location.hostname);
      return route.abort();
    }
    if(location.pathname==="/tests/closed")return route.fulfill({contentType:"text/html",body:"<!doctype html>"});
    if(location.pathname==="/tests/controlled.webm")return route.fulfill({contentType:"video/webm",body:film});
    if(!["/src/screens/VideoHub.tsx","/src/screens/OfflineMusic.tsx","/src/screens/OfflineVideo.tsx","/src/core/sites/movieLibrary.ts","/src/components/DownloadCenter.tsx","/src/core/sites/downloadQueue.ts"].includes(location.pathname))return route.continue();
    const response=await route.fetch();
    return route.fulfill({response,body:(await response.text()).replaceAll("workspaceRecords()","window.testRecords")});
  });
  if(width===390)await p.addInitScript(()=>{if(window===window.top)localStorage.setItem("altnet.appearance.v1","folio");});

  if(width===390)await p.addInitScript(()=>document.addEventListener("loadstart",event=>{
    const v=event.target;
    if(v.mozCaptureStream&&v.classList.contains("an-stage"))window.testStream=v.mozCaptureStream();
  },true));
  const setup=async first=>{
    await p.goto(url+"admin#section/profile",{timeout:35000});
    await p.locator("[data-identity-state="+(first?"absent":"locked")+"]").waitFor();
    return p.evaluate(async first=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      window.queueStatus=()=>({profile:"anon",ticket:1,limit:0,incoming:0,outgoing:0,paused:false,call:false,items:[],
        resources:{cpu:10,battery:80,draining:false,free:512,link:"stable",flags:[],limit:0,hold:false,full:false}});
      window.testRecords={linuxSites:true,batch:async()=>[window.queueStatus()]};
      if(first){
        sessionStorage.testPass=crypto.randomUUID();
        await a.register({name:"Север",callsign:"Север",fastName:"Юг",fastCallsign:"Юг",deviceName:"Стенд",password:sessionStorage.testPass});
      }else await a.unlock(sessionStorage.testPass);
      const {makeMovie}=await import("/src/core/sites/movieLibrary.ts");
      const {mergeVolumes}=await import("/src/core/sites/film.ts");
      const file=new File([await (await fetch("/tests/controlled.webm")).blob()],"test.webm",{type:"video/webm"});
      const plan=await makeMovie("Путь к морю",[file],()=>{},new AbortController().signal);
      const store=new Map();
      for(const [key,read] of plan.parts)store.set(key,(await read()).slice().buffer);
      const firstPart=[...store.keys()][0];
      window.stats={start:0,other:0,roots:0,invalid:0};
      window.testRecords.batch=async(bucket,[{cid,volume,profile,select}])=>{
        if(bucket==="media-storage")return [window.queueStatus()];
        if(bucket!=="site-transport"||profile!=="anon"||cid!==plan.root||
          (volume&&(!store.has(volume)||select?.length!==1))){window.stats.invalid++;throw Error("Некорректный запрос");}
        if(!volume){window.stats.roots++;return [plan.car.slice().buffer];}
        if(volume===firstPart)window.stats.start++;
        else if(++window.stats.other&&first)throw Error("Разрыв после первого тома");
        return [await mergeVolumes([store.get(volume)],volume,select)];
      };
      if(first){
        const {announce,emptyIndex,networkView,connectIndex,prepareBatch,receiveIndex}=await import("/src/core/communities/catalogue.ts");
        const {writeNote,setDiscussion}=await import("/src/core/communities/discussion.ts");
        const {videoSelection}=await import("/src/core/sites/movieShelf.ts");
        const publisher=emptyIndex(),dest=emptyIndex(),src="a".repeat(64)+":"+"a".repeat(64),to="b".repeat(64)+":"+"b".repeat(64);
        connectIndex(publisher,to,false);connectIndex(dest,src,false);
        const episodes=[];
        for(const [i,title] of ["Ветер · S01E02 · Море","Ветер · S01E01 · Берег","Побережье"].entries()){
          const cid=i===1?plan.root:(await makeMovie(title,[file],()=>{},new AbortController().signal)).root;
          episodes.push(videoSelection({title,cid},"",i===2?"drama":"travel"));
        }
        await announce(publisher,"anon","Орбита",episodes,Date.now());
        const send=prepareBatch(publisher,to,"c123456789012345",[]);
        if(!await receiveIndex(dest,"anon",src,send.packet))throw Error("Нет обновления");
        send.accept();
        if(!(await networkView(dest,[])).sources[0]?.items?.length)throw Error("Нет источника");
        a.discovery=async(mode,id,command)=>{
          if(mode!=="anon")throw Error("Смешение профилей");
          if(command?.op==="talk")setDiscussion(dest,command.value);
          if(command?.op==="comment")await writeNote(dest,mode,command,[]);
          if(command)dispatchEvent(new Event("altnet:directory"));
          return {view:await networkView(dest,[])};
        };
      }
      location.hash="#section/video";
      return plan.root;
    },first);
  };
  const cid=await setup(true);
  const tab=t=>p.locator('[data-video-tab="'+t+'"]').click();
  const entry=p.locator('[data-video-entry="'+cid+'"]');
  const screenshot=async name=>{
    assert.equal(await p.locator(".vh-page").evaluate(el=>el.scrollWidth>el.clientWidth+1),false);
    if(out)await p.screenshot({path:join(out,name+"-"+width+".png"),animations:"disabled"});
  };
  await tab("Каналы");
  await p.evaluate(()=>dispatchEvent(new Event("altnet:directory")));

  await p.locator("[data-video-channel]").filter({hasText:"Орбита"}).click();
  await click("Подписаться на автора Орбита");
  await btn("Отписаться от автора Орбита").waitFor();
  await tab("Подписки");
  await entry.waitFor();
  await tab("Фильмы");
  await p.getByLabel("Жанр видео").selectOption("drama");
  assert.equal(await p.locator("[data-video-entry]").count(),1);
  await tab("Сериалы");
  await entry.waitFor();
  assert.deepEqual(await p.locator("[data-video-series] .vh-open b").allTextContents(),["Берег","Море"]);
  await screenshot("series");
  await p.locator(".vc-options summary").click();
  await p.getByLabel("Разрешить обмен комментариями").check();
  await click("Комментарии",entry);
  await entry.getByLabel("Подпись комментария").fill("Луна");
  await entry.getByLabel("Открытый комментарий").fill("Увидимся на море");
  await click("Опубликовать комментарий",entry);
  await entry.getByText("Увидимся на море",{exact:true}).first().waitFor();
  await click("Отозвать",entry);
  await click("Подтвердить отзыв",entry);
  await btn("Отозвать",entry).waitFor({state:"detached"});
  await click("Скачать на устройство",entry);
  await p.waitForFunction(()=>window.stats.other>0,null,{timeout:55000});
  await entry.getByRole("button",{name:/Отменить/}).click();
  await btn("Продолжить загрузку",entry).waitFor();
  await tab("Офлайн");
  await p.locator("[data-video-copy=partial]").waitFor();
  assert.equal(await p.evaluate(()=>window.stats.invalid),0);
  await p.goto(url+"tests/closed");
  assert.equal(await setup(false),cid);
  await tab("Офлайн");
  await click("Продолжить загрузку");
  const ready=p.locator("[data-video-copy=ready]");
  await ready.waitFor({timeout:50000});
  const stats=await p.evaluate(()=>window.stats);
  assert.ok(!stats.start&&stats.other>0&&!stats.invalid);
  await screenshot("video-offline");
  await p.context().setOffline(true);
  await ready.locator(".vh-open").click();
  const v=p.frameLocator(".cinema-deck iframe").locator("video");
  await v.waitFor();
  await p.locator('.deck-main[aria-label="Пауза"]').waitFor();
  await v.evaluate(v=>new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>reject(Error("Нет движения после запуска")),14000);
    v.addEventListener("timeupdate",()=>{if(v.currentTime>1){clearTimeout(timer);resolve();}});
  }));
  await v.evaluate(v=>{v.currentTime=v.duration-9;});
  await v.evaluate(v=>new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>reject(Error("Нет движения после перемотки")),14000);
    v.addEventListener("timeupdate",()=>{if(v.videoHeight===720&&v.currentTime>v.duration-7){clearTimeout(timer);resolve();}});
  }));
  assert.deepEqual(await p.evaluate(()=>window.stats),stats);
  const share=p.locator("[data-video-player] .vh-share");
  await share.locator("summary").click();
  await share.getByLabel("Серия сериала").check();
  await share.getByLabel("Сериал",{exact:true}).fill("Прилив");
  await share.getByLabel("Сезон",{exact:true}).fill("2");
  await share.getByLabel("Серия",{exact:true}).fill("0");
  assert.ok(await btn("Добавить в открытую карточку",share).isDisabled());
  await share.getByLabel("Серия",{exact:true}).fill("7");
  await click("Добавить в открытую карточку",share);
  await share.getByText("Обновлено в подписанной карточке.").waitFor();
  await p.locator("[data-video-close]").click();
  await tab("Сериалы");
  await p.locator("[data-video-series]").filter({hasText:"Прилив"}).getByText("Сезон 2 · Серия 7").waitFor();
  await tab("Офлайн");
  await click("Удалить копию");
  await click("Подтвердить удаление");
  await ready.waitFor({state:"detached"});
  assert.deepEqual(external,[]);
});
