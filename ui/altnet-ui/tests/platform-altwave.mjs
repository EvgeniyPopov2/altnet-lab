import assert from "node:assert/strict";
import {join} from "node:path";
import {execFileSync} from "node:child_process";
import {testPages} from "./qa-test-pages.mjs";
import {register} from "./qa-accounts.mjs";
const [audio]=JSON.parse(execFileSync(process.execPath,["tests/movie-fixture.mjs","--song"],{windowsHide:true}));
const [longSong]=JSON.parse(execFileSync(process.execPath,["tests/movie-fixture.mjs","--song","--feature"],{windowsHide:true,maxBuffer:3000000}));
const [video]=JSON.parse(execFileSync(process.execPath,["tests/movie-fixture.mjs","--short-clip","--portrait"],{windowsHide:true}));
await testPages(async({p,url,click,btn,width})=>{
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
    if(!["/src/screens/VideoHub.tsx","/src/screens/OfflineMusic.tsx","/src/core/sites/movieLibrary.ts","/src/components/DownloadCenter.tsx","/src/core/sites/downloadQueue.ts"].includes(location.pathname))return route.continue();
    const response=await route.fetch();
    return route.fulfill({response,body:(await response.text()).replaceAll("workspaceRecords()","window.testRecords")});
  });
  if(width===390)await p.addInitScript(()=>{if(window===window.top)localStorage.setItem("altnet.appearance.v1","folio");});
  // На машине без аудиовыхода Firefox сообщает OnMediaSinkAudioError.
  // В тестовом контексте получаем декодированные дорожки прямо из элемента.
  const checkOutput=process.env.ALT_QA_NO_SINK==="1"&&width===390;
  if(width===390)await p.addInitScript(check=>{
    document.addEventListener("loadstart",event=>{
      const v=event.target;
      if(!v.mozCaptureStream||!v.classList.contains("an-stage"))return;
      if(check&&!window.skipped){window.skipped=true;return;}
      window.testStream=v.mozCaptureStream();
    },true);
  },checkOutput);
  await p.goto(url+"admin#section/profile");
  await p.locator("[data-identity-state=absent]").waitFor();
  await p.evaluate(()=>{
    window.queueStatus=()=>({profile:"anon",ticket:1,limit:0,incoming:0,outgoing:0,paused:false,call:false,items:[],
      resources:{cpu:10,battery:80,draining:false,free:2**30,link:"stable",flags:[],limit:0,hold:false,full:false}});
    window.testRecords={linuxSites:true,batch:async()=>[window.queueStatus()]};
  });
  await register(p,[]);
  await p.locator("[data-identity-state=unlocked]").waitFor();
  await p.evaluate(async({audio,video,longSong})=>{
    const {makeMovie}=await import("/src/core/sites/movieLibrary.ts");
    const store=new Map(),files=[];
    const {shareWave}=await import("/src/core/communities/waveList.ts");
    for(const title of ["Лёд","Рассвет","Вечер"]){
      const file=new File([Uint8Array.from(atob(title==="Лёд"?longSong:audio),x=>x.charCodeAt(0))],"sound.webm",{type:"audio/webm"});
      const plan=await makeMovie(title,[file],()=>{},new AbortController().signal);
      files.push({cid:plan.root,kind:"music",title});
      store.set(plan.root,plan.car);
      for(const [key,read] of plan.parts)store.set(key,await read());
    }
    const {videoSelection}=await import("/src/core/sites/movieShelf.ts");
    window.clips=[];
    for(const title of ["Горы","Остров"]){
      const file=new File([Uint8Array.from(atob(video),x=>x.charCodeAt(0))],"clip.webm",{type:"video/webm"});
      const plan=await makeMovie(title,[file],()=>{},new AbortController().signal);
      store.set(plan.root,plan.car);
      for(const [key,read] of plan.parts)store.set(key,await read());
      window.clips.push(videoSelection({title,cid:plan.root,kind:"short"},"","travel"));
    }
    window.files=files;
    window.reads=[];
    window.testRecords={linuxSites:true,async batch(bucket,[{cid,volume,profile}]){
      if(bucket==="media-storage")return [window.queueStatus()];
      if(bucket!=="site-transport"||profile!=="anon")throw Error("Смешение профилей");
      if(!volume)window.reads.push(cid);
      if(!window.accepted){window.accepted=true;throw Error("Отключение хранителя");}
      return [store.get(volume??cid).slice().buffer];
    }};
    Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{window.link=text;}}});
    window.seed=shareWave({name:"Тепло внутри",items:files.slice(0,2)});
    location.hash="#section/music";
  },{audio,video,longSong});
  const tab=t=>p.locator('[data-video-tab="'+t+'"]').click();
  await tab("Плейлисты");
  const share=p.locator(".aw-share");
  await share.locator("summary").click();
  await share.getByLabel("Ссылка AltWave").fill(await p.evaluate(()=>window.seed));
  await click("Проверить ссылку",share);
  await click("Добавить копию в плейлисты",share);
  await btn("Тепло внутри · 2").waitFor();
  if(!await share.evaluate(el=>el.open))await share.locator("summary").click();
  const png=await p.evaluate(()=>{
    const canvas=document.createElement("canvas");
    canvas.width=128;canvas.height=96;
    const g=canvas.getContext("2d");
    g.fillStyle="#323767";g.fillRect(0,0,128,96);
    g.fillStyle="#ff9a6d";g.beginPath();g.arc(64,42,27,0,Math.PI*2);g.fill();
    g.fillStyle="#0c2641";g.fillRect(0,54,128,48);
    g.fillStyle="#ffbc7e";for(let i=0;i<5;i++)g.fillRect(48+i*3,56+i*4,32-i*6,2);
    return canvas.toDataURL().split(",")[1];
  });
  await p.getByLabel("Выбрать обложку").setInputFiles({name:"portrait.png",mimeType:"image/png",buffer:Buffer.from(png,"base64")});
  await p.locator(".aw-design canvas").waitFor();
  await p.locator(".aw-design select").selectOption("night");
  await p.waitForFunction(()=>document.querySelector(".aw-design select").value==="night");
  await click("Скопировать ссылку на подборку",share);
  const link=await p.evaluate(()=>window.link);
  assert.match(link,/^altwave:1\./);
  await p.evaluate(async()=>{
    const {readShare}=await import("/src/core/communities/waveList.ts");
    const mix=readShare(window.link);
    if(!mix.cover||mix.mood!=="night")throw Error("Потеря оформления");
    window.art=mix.cover;
  });
  await share.getByLabel("Ссылка AltWave").fill(link);
  await click("Проверить ссылку",share);
  await share.getByLabel("Название копии").fill("Копия");
  await click("Добавить копию в плейлисты",share);
  await btn("Копия · 2").waitFor();
  await share.getByLabel("Псевдоним AltWave").fill("Волны");
  await share.getByLabel("Жанр подборки").selectOption("rock");
  await click("Опубликовать подборку",share);
  await share.getByText(/Сейчас опубликовано/).waitFor();
  await click("Снять подборку",share);
  await click("Подтвердить снятие",share);
  await share.getByText(/Подборка снята/).waitFor();
  await p.evaluate(async()=>{
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    const {announce,emptyIndex,networkView,connectIndex,prepareBatch,receiveIndex}=await import("/src/core/communities/catalogue.ts");
    const {snapshot}=await import("/src/core/communities/waveList.ts");
    const publisher=emptyIndex(),dest=emptyIndex(),src="a".repeat(64)+":"+"a".repeat(64),to="b".repeat(64)+":"+"b".repeat(64);
    connectIndex(publisher,to,false);connectIndex(dest,src,false);
    const discovery=a.discovery.bind(a);
    a.discovery=async(...args)=>{
      const result=await discovery(...args);
      return {...result,view:{...result.view,sources:(await networkView(dest,[])).sources}};
    };
    window.releaseMix=async count=>{
      await announce(publisher,"anon","Орбита",window.clips,Date.now(),snapshot({name:"Вечер на крыше",cover:window.art,mood:"night",items:window.files.slice(0,count)},"jazz"));
      const send=prepareBatch(publisher,to,"c123456789012345",[]);
      if(!await receiveIndex(dest,"anon",src,send.packet))throw Error("Нет обновления");
      send.accept();
      dispatchEvent(new Event("altnet:directory"));
    };
    await window.releaseMix(2);
  });
  await tab("Музыка");
  const card=p.locator("[data-wave-author]");
  await click("Исполнитель Орбита",card);
  await card.getByRole("heading",{name:"Орбита"}).waitFor();
  assert.equal(await card.locator(".aw-tracks button").count(),2);
  assert.equal(await card.locator("canvas").evaluate(el=>el.getContext("2d").getImageData(12,9,1,1).data[0]>170),true);
  if(out)await p.screenshot({path:join(out,"artist-"+width+".png"),animations:"disabled"});
  await click("К моей волне");
  await click("Следить за автором",card);
  await btn("Отписаться от автора",card).waitFor();
  await click("Сохранить копию",card);
  await p.waitForFunction(()=>document.querySelector("[data-wave-author] button[disabled]"));
  await p.evaluate(()=>window.releaseMix(3));
  await card.getByText(/3 тр\./).waitFor();
  await click("Сохранить новую версию",card);
  await btn("Копия сохранена",card).waitFor();
  const panel=p.locator(".aw-panel");
  await click("Из подписок",panel);
  await panel.getByRole("button",{name:/Поздний вечер/}).click();
  assert.equal(await panel.locator(".aw-moods [aria-pressed=true]").count(),1);
  await panel.getByLabel("Жанр").selectOption("jazz");
  await panel.getByText(/В эфире · 3/).waitFor();
  assert.deepEqual(await p.evaluate(()=>window.reads),[]);
  await p.evaluate(()=>document.fonts.ready);
  await panel.scrollIntoViewIfNeeded();
  assert.ok(await p.locator(".vh-page").evaluate(el=>el.scrollWidth<=el.clientWidth+1&&el.getBoundingClientRect().right<=innerWidth+1));
  if(out)await p.screenshot({path:join(out,"wave-"+width+".png"),animations:"disabled"});
  if(width===390){
    await p.setViewportSize({width:320,height:680});
    await p.locator('html[data-appearance="folio"]').waitFor();
    await panel.scrollIntoViewIfNeeded();
    assert.ok(await p.locator(".vh-page").evaluate(el=>el.scrollWidth<=el.clientWidth+1&&el.getBoundingClientRect().right<=innerWidth+1));
    if(out)await p.screenshot({path:join(out,"wave-320.png"),animations:"disabled"});
  }
  await click("Включить радио",panel);
  const deck=p.locator("[data-video-player]");
  const player=p.frameLocator(".cinema-deck iframe").locator("video");
  const moving=async()=>{
    try{await deck.locator('.deck-main[aria-label="Пауза"]').waitFor({timeout:8000});}
    catch(e){
      console.log(await p.evaluate(()=>({reads:window.reads,warning:document.querySelector(".vh-page [role=alert]")?.textContent})));
      if(await player.count())console.log(await player.evaluate(v=>({ready:v.readyState,paused:v.paused,time:v.currentTime,err:v.error?.message,blocked:document.featurePolicy?.allowsFeature("autoplay")===false})));
      throw e;
    }
    await player.evaluate(v=>new Promise((resolve,reject)=>{
      const end=performance.now()+4000;
      const check=()=>v.currentTime>.2&&!v.paused&&!v.error?resolve():performance.now()>end?reject(Error("Нет движения")):setTimeout(check,40);
      check();
    }));
    return deck.getAttribute("data-video-player");
  };
  if(checkOutput){
    const alert=deck.locator(".deck-output");
    await alert.waitFor();
    assert.ok(await player.evaluate(v=>v.paused&&v.error?.message==="OnMediaSinkAudioError"));
    await click("Воспроизвести",deck);
    await alert.waitFor({state:"detached"});
    await moving();
    assert.ok(await player.evaluate(()=>window.testStream.getAudioTracks().some(t=>t.readyState==="live")));
    console.log("Firefox · остановка при недоступном аудиовыходе и повторный запуск с захватом дорожки");
    return;
  }
  const initial=await moving();
  const reads=await p.evaluate(()=>window.reads);
  assert.equal(reads.length,2);
  assert.notEqual(reads[0],initial);
  await player.evaluate(v=>new Promise((resolve,reject)=>{
    const start=v.volume;
    setTimeout(()=>v.volume>start&&v.volume>.65?resolve():reject(Error("Нет нарастания "+start+" / "+v.volume)),830);
  }));
  await deck.getByLabel("Плавный переход").selectOption("3");
  await player.evaluate(v=>{v.currentTime=v.duration-.93;});
  await p.waitForTimeout(140);
  assert.ok(await player.evaluate(v=>v.volume<.65&&!v.muted));
  await click("Выключить звук",deck);
  await btn("Включить звук",deck).waitFor();
  await player.evaluate(v=>{v.currentTime=v.duration-.3;});
  await p.locator('[data-video-player="'+initial+'"]').waitFor({state:"detached"});
  const second=await moving();
  assert.notEqual(second,initial);
  assert.equal(await player.evaluate(v=>v.muted),true);
  await click("Включить звук",deck);
  await click("Дальше",deck);
  await p.locator('[data-video-player="'+second+'"]').waitFor({state:"detached"});
  assert.notEqual(await moving(),second);
  await p.locator("[data-video-close]").click();
  assert.equal(await panel.getByLabel("Жанр").inputValue(),"jazz");
  await panel.getByLabel("Готовить следующую запись").check();
  await p.evaluate(()=>{window.reads=[];});
  await click("Включить радио",panel);
  const primed=await moving();
  await player.evaluate(v=>{if(v.duration>18)v.currentTime=v.duration-12;});
  await p.waitForFunction(()=>window.reads.length===2);
  const next=await p.evaluate(()=>window.reads[1]);
  assert.notEqual(next,primed);
  await click("Дальше",deck);
  await p.locator('[data-video-player="'+next+'"]').waitFor();
  assert.equal(await moving(),next);
  assert.equal(await p.evaluate(cid=>window.reads.filter(r=>r===cid).length,next),1);
  await p.locator("[data-video-close]").click();
  await tab("Плейлисты");
  await click("Скачать подборку");
  await p.locator(".aw-download").getByText("Доступно офлайн",{exact:true}).waitFor({timeout:15000});
  await tab("Офлайн");
  assert.equal(await p.locator(".aw-offrow").count(),2);
  assert.deepEqual(await p.locator(".aw-offrow bdi").allTextContents(),["Лёд","Рассвет"]);
  await p.evaluate(()=>{window.reads=[];});
  await p.context().setOffline(true);
  if(out)await p.screenshot({path:join(out,"offline-"+width+".png"),animations:"disabled"});
  await click("Слушать офлайн");
  const cached=await moving();
  await click("Дальше",deck);
  await p.locator('[data-video-player="'+cached+'"]').waitFor({state:"detached"});
  const following=await moving();
  assert.notEqual(following,cached);
  await click("Назад",deck);
  await p.locator('[data-video-player="'+cached+'"]').waitFor();
  assert.equal(await moving(),cached);
  // A remuxed 96 s Opus track extends a fraction past the last 8 s boundary.
  // Advancing must not depend on a manual skip or on a network request.
  assert.ok(await player.evaluate(v=>v.duration>=96&&v.duration<96.1));
  await player.evaluate(v=>{v.currentTime=93;});
  await p.locator('[data-video-player="'+following+'"]').waitFor({timeout:11000});
  assert.equal(await moving(),following);
  await p.locator("[data-video-close]").click();
  assert.deepEqual(await p.evaluate(()=>window.reads),[]);
  assert.equal(await p.evaluate(async()=>{
    const store=await new Promise(r=>{const req=indexedDB.open("altnet-offline-audio");req.onsuccess=()=>r(req.result);});
    const rows=await new Promise(r=>{const req=store.transaction("music").objectStore("music").getAll();req.onsuccess=()=>r(req.result);});
    store.close();
    return rows.length===5&&rows.every(row=>typeof row==="string"?!/Лёд|Рассвет|bafyr/.test(row):row instanceof ArrayBuffer&&!new TextDecoder().decode(row).includes("webm"));
  }),true);
  // Corrupt every encrypted volume but leave the encrypted table intact.
  // The player must fail closed even after the network comes back.
  await p.evaluate(async()=>{
    const db=await new Promise(r=>{const req=indexedDB.open("altnet-offline-audio");req.onsuccess=()=>r(req.result);});
    await new Promise((resolve,reject)=>{
      const tx=db.transaction("music","readwrite"),cursor=tx.objectStore("music").openCursor();
      tx.oncomplete=resolve;tx.onabort=reject;
      cursor.onsuccess=()=>{
        const c=cursor.result;
        if(!c)return;
        const buffer=c.value;
        if(buffer instanceof ArrayBuffer){new Uint8Array(buffer)[13]^=1;c.update(buffer);}
        c.continue();
      };
    });
    db.close();
  });
  await p.context().setOffline(false);
  await click("Слушать офлайн");
  await p.getByText(/Локальная копия недоступна/).waitFor();
  assert.deepEqual(await p.evaluate(()=>window.reads),[]);
  assert.equal(await deck.count(),0);
  for(let i=2;i>0;i--){
    await p.locator(".aw-offrow").first().getByRole("button",{name:/Удалить копию/}).click();
    await click("Подтвердить удаление копии");
    await p.waitForFunction(n=>document.querySelectorAll(".aw-offrow").length===n,i-1);
  }
  await tab("Музыка");
  await panel.getByLabel("Готовить следующую запись").check();
  await p.evaluate(()=>{
    const previous=window.queueStatus;
    window.queueStatus=()=>{window.measured=true;return {...previous(),call:true};};
    window.reads=[];
  });
  await click("Включить радио",panel);
  await moving();
  await player.evaluate(v=>{if(v.duration>18)v.currentTime=v.duration-12;});
  await p.waitForFunction(()=>window.measured);
  await player.evaluate(v=>new Promise(resolve=>v.addEventListener("timeupdate",resolve,{once:true})));
  assert.equal(await p.evaluate(()=>window.reads.length),1);
  await p.locator("[data-video-close]").click();
  await tab("Плейлисты");
  await btn("Вечер на крыше · 2").waitFor();
  await btn("Вечер на крыше · 2 · 3").waitFor();
  assert.ok(await p.evaluate(()=>Object.values(localStorage).every(v=>!/Вечер на крыше|Тепло внутри|Волны/.test(v))));
  await p.evaluate(()=>{location.hash="#section/video";});
  await tab("Клипы");
  await panel.getByLabel("Жанр").selectOption("travel");
  await click("Включить видеопоток",panel);
  const clip=await moving();
  if(process.env.ALT_QA_OUT)await p.screenshot({path:process.env.ALT_QA_OUT+"/clip-"+p.viewportSize().width+".png"});
  assert.ok(await player.evaluate(v=>v.videoWidth>0&&v.videoHeight>v.videoWidth));
  assert.ok(await deck.locator(".deck-buttons small").evaluate(el=>el.clientWidth>=el.scrollWidth));
  await player.evaluate(v=>{v.currentTime=v.duration-.25;});
  await p.locator('[data-video-player="'+clip+'"]').waitFor({state:"detached"});
  assert.notEqual(await moving(),clip);
  assert.ok(await player.evaluate(v=>v.videoHeight>0));
  await p.locator("[data-video-close]").click();
  assert.deepEqual(external,[]);
});
