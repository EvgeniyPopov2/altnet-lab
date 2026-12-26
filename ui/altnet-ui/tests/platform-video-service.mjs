import assert from "node:assert/strict";
import {join} from "node:path";
import {execFileSync} from "node:child_process";
import {testPages} from "./qa-test-pages.mjs";


const [raw]=JSON.parse(execFileSync(process.execPath,["tests/movie-fixture.mjs","--hd","--continuity"],{windowsHide:true,maxBuffer:36000000}));
const film=Buffer.from(raw,"base64");
const [long]=JSON.parse(execFileSync(process.execPath,["tests/movie-fixture.mjs","--cinema"],{windowsHide:true,maxBuffer:16000000}));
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
    if(location.pathname==="/tests/linked.webm")return route.fulfill({contentType:"video/webm",body:Buffer.from(long,"base64")});
    if(location.pathname==="/tests/controlled.webm")return route.fulfill({contentType:"video/webm",body:film});
    if(!["/src/screens/VideoHub.tsx","/src/screens/OfflineMusic.tsx","/src/screens/OfflineVideo.tsx","/src/core/sites/movieLibrary.ts","/src/core/communities/filmStudio.ts","/src/components/DownloadCenter.tsx","/src/core/sites/downloadQueue.ts"].includes(location.pathname))return route.continue();
    const response=await route.fetch({maxRetries:2});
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
      const signal=new AbortController().signal;
      let validated;
      const plan=await makeMovie("Путь к морю",[file],()=>{},signal,(clean,duration)=>{validated={clean,duration};});
      if(first){
        const {filmFrames}=await import("/src/core/communities/videoFrames.ts");
        const frames=await filmFrames(validated.clean,validated.duration,signal);
        if(!frames.length||frames.length>3||frames.some(f=>!f.cover||f.at<=0||f.at>=validated.duration))
          throw Error("Нет обложек проверенного видео");
      }
      const store=new Map();
      for(const [key,read] of plan.parts)store.set(key,(await read()).slice().buffer);
      const second=await makeMovie("Ветер · S01E02 · Море",[file],()=>{},new AbortController().signal);
      for(const [key,read] of second.parts)store.set(key,(await read()).slice().buffer);
      window.second=second.root;
      const firstPart=[...store.keys()][0];
      let poster,episode;
      window.preview=false;
      window.stats={start:0,other:0,roots:0,invalid:0,posters:0,fragments:0};
      window.testRecords.batch=async(bucket,[{cid,volume,profile,select,op,key}])=>{
        if(bucket==="site-transport"&&op==="cancel"&&key)return [true];
        if(bucket==="altnet-ipfs-site-cache"&&op==="read"&&key==="profile:anon:"+poster?.root)return [undefined];
        if(bucket==="site-transport"&&profile==="anon"&&cid===poster?.root&&poster){window.stats.posters++;return [poster.car.slice().buffer];}
        if(bucket==="site-transport"&&profile==="anon"&&episode&&cid===episode.root){
          window.stats.fragments++;
          if(!volume)return [episode.car.slice().buffer];
          return [await mergeVolumes([store.get(volume)],volume,select)];
        }
        if(bucket==="media-storage")return [window.queueStatus()];
        if(bucket!=="site-transport"||profile!=="anon"||(cid!==plan.root&&cid!==second.root)||
          (volume&&(!store.has(volume)||!(select?.length===1||window.preview&&select?.length===2)))){window.stats.invalid++;window.stats.problem={bucket,profile,op,correct:cid===plan.root,stored:store.has(volume),length:select?.length};throw Error("Некорректный запрос");}
        if(!volume){window.stats.roots++;return [(cid===plan.root?plan:second).car.slice().buffer];}
        if(volume===firstPart)window.stats.start++;
        else if(++window.stats.other&&first&&!window.preview)throw Error("Разрыв после первого тома");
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
        const {publishVideo}=await import("/src/core/communities/videoEditions.ts");
        const {encodeArt}=await import("/src/core/communities/videoArtwork.ts");
        // Two separate aspect ratios and off-centre subjects expose cropping and transposition.
        const {encodeCinema}=await import("/src/core/communities/cinemaArt.ts");
        const dusk=(width,height,sun)=>{
          const pixels=new Uint8ClampedArray(width*height*4);
          for(let x=0;x<width;x++)for(let y=0;y<height;y++){
            const t=y/height,r=Math.hypot(x-width*sun,y-height*.47)/height;
            const glow=Math.max(0,1-r*.95);
            let rgb=[27+116*t+100*glow,26+37*t+37*glow,83+64*t-22*glow];
            if(r<.205)rgb=[255,227,147];
            if(t>.63+.14*Math.sin(x*.17)+.055*Math.cos(x*.65))rgb=[99,55,120];
            if(t>.73+.09*Math.sin(x*.32)+.06*Math.cos(x*.7))rgb=[42,38,86];
            if(t>.81+.08*Math.cos(x*.15))rgb=[17,22,50];
            if(sun<.3)rgb=[rgb[2],rgb[1]*1.3,rgb[0]];
            else if(sun<.4)rgb=[rgb[1],rgb[0],rgb[2]];
            else if(sun<.6)rgb=[rgb[0],rgb[1]*1.5,rgb[2]*.7];
            pixels.set([...rgb,255],4*(y*width+x));
          }
          return width===256||width===80?encodeCinema(pixels,width===80):encodeArt(pixels,width===200);
        };
        const {buildPoster,posterImage}=await import("/src/core/communities/filmStudio.ts");
        const paint=document.createElement("canvas");
        paint.width=1920;paint.height=1080;
        const ctx=paint.getContext("2d");
        const sky=ctx.createLinearGradient(0,0,0,1080);
        sky.addColorStop(0,"#151945");sky.addColorStop(.6,"#a33965");sky.addColorStop(1,"#e19263");
        ctx.fillStyle=sky;ctx.fillRect(0,0,1920,1080);
        ctx.fillStyle="#ffda91";ctx.beginPath();ctx.arc(1360,525,216,0,7);ctx.fill();
        for(let k=0;k<4;k++){
          ctx.fillStyle=["#914569","#693767","#36264e","#121431"][k];
          ctx.beginPath();ctx.moveTo(0,1080);
          for(let i=0;i<1921;i++)ctx.lineTo(i,640+k*91+87*Math.sin(i/152+k)+28*Math.cos(i/33)+6*Math.sin(i*.22+k)+2*Math.cos(i*1.7));
          ctx.lineTo(1920,1080);ctx.fill();
        }
        ctx.fillStyle="#ffecda";ctx.font="bold 124px sans-serif";ctx.fillText("М А Я К",100,360);
        ctx.font="32px sans-serif";ctx.fillText("О Т К Л И К    /    0 2",109,430);
        poster=await buildPoster(await new Promise(r=>paint.toBlob(r)),"fast",signal);
        const damaged=poster.car.slice();damaged[damaged.length-2]^=1;
        if(await posterImage(damaged,poster.root).then(()=>true,()=>false))throw Error("Принята подмена");
        const covers=[.35,.55,.24,.73].map((sun,i)=>i===3?dusk(256,144,sun):dusk(128,72,sun));
        const planned=await makeMovie("Новая орбита",[file],()=>{},new AbortController().signal);
        window.planned=planned.root;
        await publishVideo(publisher,"anon",{op:"video",alias:"Орбита",cid:planned.root,issued:0,video:{
          title:"Новая орбита",description:"Скоро на канале",genre:"science",short:false,
          cover:covers[0],premiere:Date.now()+3600000,trailer:plan.root}},[]);
        for(const [i,title] of ["Старт","Эхо","Сигнал","Отклик"].entries()){
          episode=await makeMovie(title,[file],()=>{},new AbortController().signal);
          const cid=episode.root;
          sessionStorage.setItem("testPreview",cid);
          await publishVideo(publisher,"anon",{op:"video",alias:"Орбита",cid,issued:0,video:{
            title,description:"Космическая экспедиция",genre:"science",short:false,cover:covers[i],trailer:plan.root,
            cast:["Кира Северина","Марк Летний"],...(i===3?{poster:poster.root,excerpt:4,stills:[dusk(80,48,.25),dusk(80,48,.59)]}:{}),
            episode:{name:"Маяк",season:1+(i>>1),number:1+i%2}}},[]);
        }
        for(let i=0;i<5;i++){
          if((await networkView(dest,[])).sources[0]?.films?.length===5)break;
          const update=prepareBatch(publisher,to,"c123456789012345",[]);
          if(!await receiveIndex(dest,"anon",src,update.packet))throw Error("Нет подписанных выпусков");
          update.accept();
        }
        const featured=publisher.films[0].body.cid;
        await publishVideo(publisher,"anon",{op:"branding",issued:0,alias:"Орбита",
          art:{bio:"Кино о море и космосе",featured,banner:dusk(200,40,.33)}},[]);
        const art=prepareBatch(publisher,to,"c123456789012345",[]);
        if(!await receiveIndex(dest,"anon",src,art.packet))throw Error("Нет оформления");
        art.accept();
        if(!(await networkView(dest,[])).sources[0]?.items?.length)throw Error("Нет источника");
        window.nextSeries=async(clear=false)=>{
          const extra=await makeMovie("Письмо с берега",[file],()=>{},new AbortController().signal);
          const premiere=Date.now()+4200;
          const issued=publisher.films.find(r=>r.body.cid===extra.root)?.body.issued??0;
          await publishVideo(publisher,"anon",{op:"video",alias:"Орбита",cid:extra.root,issued,video:clear?null:{
            title:"Письмо с берега",description:"Третий сезон",genre:"science",short:false,
            episode:{name:"Маяк",season:3,number:1},cover:covers[1],premiere}},[]);
          const update=prepareBatch(publisher,to,"c123456789012345",[]);
          if(!await receiveIndex(dest,"anon",src,update.packet))throw Error("Серия не доставлена");
          update.accept();
          dispatchEvent(new Event("altnet:directory"));
          return premiere;
        };
        window.reschedule=async()=>{
          const {issued,video}=publisher.films.find(r=>r.body.cid===planned.root).body;
          const premiere=Date.now()+6500;
          await publishVideo(publisher,"anon",{op:"video",alias:"Орбита",cid:planned.root,issued,video:{...video,premiere}},[]);
          const change=prepareBatch(publisher,to,"c123456789012345",[]);
          if(!await receiveIndex(dest,"anon",src,change.packet))throw Error("Обновление даты не доставлено");
          change.accept();
          dispatchEvent(new Event("altnet:directory"));
          return premiere;
        };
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
    assert.equal(await p.locator(".vh-page").evaluateAll(els=>!els.length||els.some(el=>el.scrollWidth>el.clientWidth+1)),false);
    if(out)await p.screenshot({path:join(out,name+"-"+width+".png"),animations:"disabled"});
  };
  await tab("Каналы");
  await p.evaluate(()=>dispatchEvent(new Event("altnet:directory")));
  await p.locator("[data-video-channel]").filter({hasText:"Орбита"}).waitFor();
  await tab("Для вас");
  const home=p.locator("[data-cinema-home]");
  await home.waitFor();
  const firstCover=await home.getAttribute("data-cinema-home");
  const upcomingCid=await p.evaluate(()=>window.planned);
  assert.equal(await home.locator('[data-feature-choice="'+upcomingCid+'"]').count(),0);
  await home.getByRole("button",{name:"Следующий выпуск витрины"}).click();
  assert.notEqual(await home.getAttribute("data-cinema-home"),firstCover);
  await home.getByRole("button",{name:"Предыдущий выпуск витрины"}).click();
  assert.equal(await home.getAttribute("data-cinema-home"),firstCover);
  const laterInHome=home.locator("[data-feature-later]");
  await laterInHome.click();
  await home.locator('[data-feature-later][aria-pressed="true"]').waitFor();
  await laterInHome.click();
  await home.locator('[data-feature-later][aria-pressed="false"]').waitFor();
  await home.locator("[data-feature-choice]").filter({hasText:"Маяк"}).first().click();
  await home.locator(".vh-backdrop canvas").waitFor();
  await home.evaluate(el=>{
    for(let node=el.parentElement;node;node=node.parentElement)node.scrollTop=0;
    scrollTo(0,0);
  });
  assert.ok(await home.locator("[data-feature-play]").evaluate(button=>{
    const rect=button.getBoundingClientRect();
    return rect.bottom<=innerHeight&&rect.top>=0&&button.contains(document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2));
  }));
  await screenshot("home");
  await home.locator("[data-feature-info]").click();
  await p.locator("[data-film-page] [data-film-seasons]").waitFor();
  await click("К каталогу",p.locator("[data-film-page]"));
  await home.waitFor();
  await tab("Каналы");

  await p.locator("[data-video-channel]").filter({hasText:"Орбита"}).click();
  await p.getByText("Кино о море и космосе").waitFor();
  await p.locator(".vc-studio .vc-banner canvas").waitFor();
  await p.locator("[data-channel-featured]").getByText("Отклик").waitFor();
  await p.locator(".vc-studio").evaluate(el=>el.scrollIntoView({block:"start"}));
  await screenshot("channel");
  await click("Сериалы",p.locator(".vc-sections"));
  assert.equal(await p.locator("[data-video-entry]").count(),6);
  await p.getByLabel("Порядок выпусков").selectOption("recommended");
  await click("Все",p.locator(".vc-sections"));
  await entry.locator("[data-video-later]").click();
  await entry.locator('[data-video-later][aria-pressed=true]').waitFor();
  await click("Подписаться на автора Орбита");
  await btn("Отписаться от автора Орбита").waitFor();
  await tab("Подписки");
  await entry.waitFor();
  await p.getByText("Скоро · Наука",{exact:true}).waitFor();
  await screenshot("feed");
  await p.locator("[data-feed-unread]").click();
  await entry.waitFor();
  await p.locator("[data-feed-premiere]").first().click();
  await click("К подпискам",p.locator("[data-premiere-page]"));
  await p.locator("[data-feed-read]").click();
  await p.locator("[data-feed-read]:disabled").waitFor();
  assert.equal(await p.locator("[data-video-entry]").count(),0);
  await click("Все выпуски",p.locator(".vc-sections"));
  await entry.waitFor();
  await tab("Жанры");
  await p.locator('[data-genre-collection="science"] canvas[width="128"]').first().waitFor();
  await screenshot("genres");
  await tab("Премьеры");
  const premiere=await p.evaluate(()=>sessionStorage.getItem("testPreview"));
  const show=p.locator('[data-premiere="'+premiere+'"]');
  const requests=await p.evaluate(()=>JSON.stringify(window.stats));
  if(width===1440){
    await p.emulateMedia({reducedMotion:"no-preference"});
    await show.hover();
    const firstStill=show.locator("[data-hover-frame='0'] canvas[width='80']");
    await firstStill.waitFor();
    await screenshot("hover");
    await show.locator("[data-hover-frame='1'] canvas[width='80']").waitFor();
    await p.mouse.move(1,1);
    await show.locator("[data-hover-frame]").waitFor({state:"detached"});
    // Вернуться Tab с соседней кнопки и прервать показ переводом фокуса.
    await show.focus();
    await p.keyboard.press("Tab");
    await p.keyboard.press("Shift+Tab");
    assert.equal(await show.evaluate(el=>el.matches(":focus-visible")),true);
    await firstStill.waitFor();
    await p.keyboard.press("Tab");
    await show.locator("[data-hover-frame]").waitFor({state:"detached"});
    await p.emulateMedia({reducedMotion:"reduce"});
    await show.hover();
    await p.waitForTimeout(600);
    assert.equal(await show.locator("[data-hover-frame]").count(),0);
    await p.emulateMedia({reducedMotion:"no-preference"});
  }
  assert.equal(await p.evaluate(()=>JSON.stringify(window.stats)),requests);
  await show.click();
  const bill=p.locator("[data-premiere-page]");
  await bill.locator(".vc-bill time").waitFor();
  await bill.locator(".vc-bill canvas[width='256']").first().waitFor();
  await bill.locator("[data-film-credits]").getByText("Кира Северина").waitFor();
  await p.waitForFunction(()=>{const el=document.querySelector("[data-film-page] .vc-bill .vc-preview");
    const box=el?.getBoundingClientRect();return !!box&&box.top>=0&&box.bottom<innerHeight;});
  await screenshot("premiere");
  await bill.locator("[data-actor]").first().click();
  const person=p.locator("[data-actor-page]");
  await person.getByRole("heading",{name:"Кира Северина"}).waitFor();
  assert.equal(await person.locator("[data-actor-film]").count(),1);
  await screenshot("actor");
  await person.locator("[data-actor-film]").click();
  await click("Назад",bill);
  await click("Назад",person);
  assert.equal(await p.evaluate(()=>window.stats.posters+window.stats.fragments),0);
  await bill.locator("[data-full-poster]").click();
  await p.waitForFunction(()=>document.querySelector(".cf-image img")?.naturalWidth===1920);
  await screenshot("poster");
  await p.locator(".cf-image button").click();
  await p.locator(".cf-image button[aria-pressed=true]").waitFor();
  await p.keyboard.press("Escape");
  await bill.locator("[data-excerpt]").click();
  await p.waitForFunction(()=>Number(document.querySelector("[data-excerpt-at]")?.dataset.excerptAt)>5);
  const clip=p.frameLocator(".cf-excerpt-frame").locator("video");
  assert.equal(await clip.evaluate(v=>v.muted&&v.volume===0&&v.videoHeight>0),true);
  await screenshot("fragment");
  if(width===1440)await p.locator(".cf-screen").waitFor({state:"detached",timeout:18000});
  else await click("Закрыть просмотр",p.locator(".cf-screen"));
  assert.equal(await p.evaluate(()=>window.stats.posters===1&&window.stats.fragments>=2),true);
  await bill.getByRole("button",{name:"Следующий кадр"}).click();
  await bill.locator('[data-film-image="1"] canvas[width="80"]').waitFor();
  await bill.getByRole("button",{name:"Обложка",exact:true}).click();
  await bill.getByLabel("Выбрать сезон").selectOption("1");
  await bill.locator("[data-film-episode]").first().click();
  await bill.locator(".vc-bill strong").filter({hasText:"Старт"}).waitFor();
  await click("Назад",bill);
  await bill.locator(".vc-bill strong").filter({hasText:"Отклик"}).waitFor();
  await bill.locator("[data-collect]").click();
  await bill.locator("[data-collection-title]").fill("Вечер у моря");
  await bill.locator("[data-create-collection]").click();
  await bill.locator('[data-in-collection][aria-pressed=true]').waitFor();
  await bill.locator("[data-favourite-show]").click();
  await bill.locator("[data-favourite-show][aria-pressed=true]").waitFor();
  assert.equal(await p.locator("[data-episode-count]").count(),0);
  await bill.locator("[data-rate='5']").click();
  await bill.getByLabel("Моя рецензия").fill("Тихая история о том, как найти дорогу домой.");
  await bill.getByLabel("Есть спойлеры").check();
  await bill.locator("[data-save-opinion]").click();
  await bill.locator("[data-save-opinion]").filter({hasText:"Сохранено"}).waitFor();
  assert.equal(await bill.locator("[data-film-review]").count(),0);
  await bill.locator(".fj-public summary").first().click();
  await bill.getByLabel("Разрешить обмен комментариями").click();
  await bill.locator("[data-share-review]").click();
  await bill.getByLabel("Подпись рецензии").fill("Луна");
  await bill.locator("[data-publish-review]").click();
  const published=bill.locator('[data-film-review="mine"]');
  await published.getByText("Показать спойлер").waitFor();
  assert.equal(await published.locator("p").isVisible(),false);
  await published.locator("summary").click();
  await published.locator("p").filter({hasText:"дорогу домой"}).waitFor();
  await bill.locator(".fj-desk").evaluate(el=>el.scrollIntoView({block:"start"}));
  await screenshot("journal");
  await bill.locator("[data-rate='4']").click();
  await bill.locator("[data-save-opinion]").click();
  await bill.locator("[data-save-opinion]").filter({hasText:"Сохранено"}).waitFor();
  await bill.locator("[data-share-review]").click();
  await bill.locator("[data-publish-review]").click();
  await published.getByText("Луна · 4/5").waitFor();
  assert.equal(await published.count(),1);
  await bill.locator("[data-withdraw-review]").click();
  await published.waitFor({state:"detached"});
  await tab("Коллекции");
  await p.locator("[data-collection]").click();
  await p.locator("[data-personal-film] .vh-open").waitFor();
  await click("Переименовать");
  await p.getByLabel("Название коллекции").last().fill("Тихие вечера");
  await p.locator("[data-create-collection]").last().click();
  await p.locator("[data-collection]").filter({hasText:"Тихие вечера"}).waitFor();
  await screenshot("collections");
  await p.locator("[data-personal-film] .vh-open").click();
  await bill.locator('[data-rate="4"][aria-pressed=true]').waitFor();
  await click("К коллекциям",bill);
  await tab("Новые серии");
  await p.locator(".fj-sub").filter({hasText:"Маяк"}).waitFor();
  const newTime=await p.evaluate(()=>window.nextSeries());
  assert.equal(await p.locator("[data-episode-count]").count(),0);
  const alert=p.locator("[data-episode-alert]");
  await alert.getByText("Письмо с берега").waitFor();
  assert.ok(await p.evaluate(()=>Date.now())>=newTime);
  assert.equal(await p.locator("[data-episode-count]").textContent(),"1");
  await alert.evaluate(el=>el.scrollIntoView({block:"center"}));
  await screenshot("episodes");
  await alert.locator(".vh-open").click();
  await bill.locator(".vc-bill").getByText(/Сезон 3/).first().waitFor();
  await click("К уведомлениям",bill);
  await p.locator("[data-episode-count]").waitFor({state:"detached"});
  await p.evaluate(()=>window.nextSeries(true));
  await click("Отключить",p.locator(".fj-sub"));
  await p.locator(".fj-sub").waitFor({state:"detached"});
  await tab("Премьеры");
  await p.waitForFunction(()=>document.querySelectorAll("[data-premiere]").length===5);
  const planned=await p.evaluate(()=>window.planned);
  await tab("Календарь");
  const calendar=p.locator("[data-calendar]");
  await calendar.getByLabel("Следующий месяц").click();
  await calendar.getByLabel("Предыдущий месяц").click();
  await calendar.locator("[data-next-premiere]").click();
  await calendar.evaluate(el=>el.scrollIntoView({block:"start"}));
  await screenshot("calendar");
  await calendar.locator('[data-calendar-film="'+planned+'"]').click();
  await bill.locator(".vc-bill").getByText("Трейлер").waitFor();
  assert.equal(await bill.locator("[data-video-open]").count(),0);
  await click("К календарю",bill);
  await calendar.locator('[data-day][aria-pressed=true]').waitFor();
  await p.evaluate(async()=>{
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    const {announcement}=await import("/src/core/communities/directory.ts");
    const item=announcement({tag:"c123456789012389",movie:true,cid:window.planned,name:"Полярный круг",topic:"e"});
    await a.rename("anon",{name:"Север",callsign:"Север",showcase:{glyph:"wave",palette:"frost",bio:"",items:[item]}});
  });
  await tab("Вместе");
  const joint=p.locator("[data-joint]");
  await joint.getByLabel("Канал подборки").selectOption({label:"Полярный круг / #Общий"});
  await joint.getByLabel("Новая совместная подборка").fill("Космос по пятницам");
  await joint.locator("[data-create-joint]").click();
  await joint.locator("[data-joint-list]").waitFor();
  for(let i=1;i<=2;i++){
    await joint.getByLabel("Фильм для канала").selectOption({index:1});
    await joint.locator("[data-joint-add]").click();
    await joint.locator("[data-joint-item]").nth(i-1).waitFor();
  }
  await joint.evaluate(el=>el.scrollIntoView({block:"start"}));
  await screenshot("joint");
  await joint.locator("[data-joint-remove]").last().click();
  await click("Подтвердить удаление",joint);
  await joint.locator("[data-joint-item]").nth(1).waitFor({state:"detached"});
  await joint.locator("[data-joint-item] .vh-open").click();
  await click("К подборкам",bill);
  await joint.locator("[data-joint-item]").waitFor();
  await tab("Премьеры");
  await p.locator('[data-premiere="'+planned+'"]').click();
  await bill.locator(".vc-bill").getByText("Трейлер").waitFor();
  assert.equal(await bill.locator("[data-video-open]").count(),0);
  assert.equal(await bill.locator("[data-excerpt]").count(),0);
  assert.equal(await bill.locator(".aw-download").count(),0);
  await bill.locator("[data-video-later]").waitFor();
  const due=await p.evaluate(()=>window.reschedule());
  await bill.locator('.vc-bill time[datetime="'+new Date(due).toISOString()+'"]').waitFor();
  assert.equal(await bill.locator("[data-video-open]").count(),0);
  assert.equal(await bill.locator("[data-excerpt]").count(),0);
  await bill.locator("[data-video-open]").waitFor();
  assert.ok(await p.evaluate(()=>Date.now())>=due);
  const related=bill.locator("[data-similar-film]");
  assert.equal(await related.count(),1);
  await related.first().scrollIntoViewIfNeeded();
  await screenshot("related");
  await related.first().click();
  await bill.getByLabel("Выбрать сезон").waitFor();
  await click("Назад",bill);
  await bill.locator(".vc-bill h1").filter({hasText:"Новая орбита"}).waitFor();
  await tab("Фильмы");
  await p.getByLabel("Жанр видео").selectOption("drama");
  assert.equal(await p.locator("[data-video-entry]").count(),1);
  await tab("Сериалы");
  await entry.waitFor();
  assert.deepEqual(await p.locator("[data-video-series]").filter({hasText:"Ветер"}).locator(".vh-open b").allTextContents(),["Берег","Море"]);
  const lighthouse=p.locator("[data-video-series]").filter({hasText:"Маяк"});
  assert.equal(await lighthouse.locator("[data-video-entry]").count(),4);
  await lighthouse.getByLabel("Сезон · Маяк").selectOption("2");
  assert.deepEqual(await lighthouse.locator(".vh-open b").allTextContents(),["Сигнал","Отклик"]);
  assert.equal(await lighthouse.locator("canvas").count(),2);
  await lighthouse.getByText("Космическая экспедиция").first().scrollIntoViewIfNeeded();
  await screenshot("seasons");
  await lighthouse.getByLabel("Сезон · Маяк").selectOption("1");
  await p.evaluate(()=>{window.preview=true;});
  await lighthouse.locator(".vc-trailer").first().click();
  await p.locator('[data-video-player="'+cid+'"]').waitFor();
  await p.locator('.deck-main[aria-label="Пауза"]').waitFor();
  await p.frameLocator(".cinema-deck iframe").locator("video").evaluate(v=>new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>reject(Error("Нет движения трейлера "+JSON.stringify([v.currentTime,v.paused,v.readyState,v.videoHeight,v.error?.code]))),15000);
    v.addEventListener("timeupdate",()=>{if(v.currentTime>.2&&v.videoHeight===720){clearTimeout(timer);resolve();}});
  }));
  await p.locator("[data-video-close]").click();
  await tab("Сериалы");
  const autoplay=p.locator(".vc-auto input");
  assert.equal(await autoplay.isChecked(),false);
  await autoplay.click();
  await p.locator(".vc-auto input:checked").waitFor();
  await entry.locator("[data-video-open]").click();
  const finishEpisode=async()=>{
    await p.locator('.deck-main[aria-label="Пауза"]').waitFor();
    await p.frameLocator(".cinema-deck iframe").locator("video").evaluate(v=>{v.currentTime=v.duration-.6;});
    await p.locator("[data-next-episode]").waitFor({timeout:20000});
  };
  await finishEpisode();
  assert.ok(await p.locator("[data-next-episode]").evaluate(el=>{
    const deck=el.closest(".cinema-deck").getBoundingClientRect(),r=el.getBoundingClientRect();
    if(getComputedStyle(el.querySelector("small")).color!=="rgb(218, 228, 238)")return false;
    return r.left>=deck.left&&r.right<=deck.right&&r.top>=deck.top&&r.bottom<=deck.bottom;
  }));
  await screenshot("countdown");
  await click("Отмена",p.locator("[data-next-episode]"));
  await p.locator("[data-next-episode]").waitFor({state:"detached"});
  await p.frameLocator(".cinema-deck iframe").locator("video").evaluate(async v=>{v.currentTime=0;await v.play();});
  await finishEpisode();
  const nextEpisode=await p.evaluate(()=>window.second);
  await p.locator('[data-video-player="'+nextEpisode+'"]').waitFor({timeout:22000});
  await p.locator('.deck-main[aria-label="Пауза"]').waitFor();
  await p.locator("[data-video-close]").click();
  await tab("Для вас");
  const basedOnHistory=p.locator("[data-history-pick]");
  await basedOnHistory.first().waitFor();
  assert.equal(await p.locator('[data-history-pick="'+cid+'"]').count(),0);
  await basedOnHistory.first().scrollIntoViewIfNeeded();
  await screenshot("history");
  await p.locator(".vc-options summary").click();
  const personal=p.getByLabel("Персональные рекомендации на устройстве",{exact:true});
  await personal.click();
  await basedOnHistory.first().waitFor({state:"detached"});
  assert.equal(await personal.isChecked(),false);
  await personal.click();
  await basedOnHistory.first().waitFor();
  assert.equal(await personal.isChecked(),true);
  assert.equal(await home.evaluate(el=>{
    const ids=[...el.querySelectorAll("button[data-feature-choice],button[data-history-pick]")].map(b=>b.dataset.featureChoice??b.dataset.historyPick);
    return new Set(ids).size===ids.length;
  }),true);
  await tab("Сериалы");
  await autoplay.click();
  await p.locator(".vc-auto input:not(:checked)").waitFor();
  await p.evaluate(()=>{window.preview=false;window.stats.other=0;});
  await entry.scrollIntoViewIfNeeded();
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
  assert.equal(await p.evaluate(()=>window.stats.invalid),0,JSON.stringify(await p.evaluate(()=>window.stats)));
  await p.goto(url+"tests/closed");
  assert.equal(await setup(false),cid);
  await tab("Посмотреть позже");
  await p.locator('[data-video-open="'+cid+'"]').waitFor();
  await p.locator("[data-video-later]").click();
  await p.locator("[data-video-later]").waitFor({state:"detached"});
  await tab("Офлайн");
  // Успех в окне загрузки не должен зависеть от события для остальных подписчиков.
  await p.evaluate(()=>window.addEventListener("altnet:offline-music",e=>e.stopImmediatePropagation(),{once:true,capture:true}));
  await click("Продолжить загрузку");
  await p.getByText("Доступно без сети · 1",{exact:true}).first().waitFor({timeout:50000});
  assert.equal(await p.locator("[data-video-copy=partial]").count(),0);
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
  const publisher=p.locator("[data-video-player] [data-video-publish]");
  await publisher.locator("summary").click();
  await publisher.getByLabel("Псевдоним канала").fill("Полярная звезда");
  await publisher.getByLabel("Название выпуска").fill("В путь");
  await publisher.getByLabel("Описание").fill("Море и скалы");
  await publisher.getByLabel("Эпизод сериала").check();
  await publisher.getByLabel("Сериал",{exact:true}).fill("Течение");
  await publisher.getByLabel("Трейлер в AltNet").fill("https://example.invalid/");
  assert.ok(await btn("Опубликовать выпуск",publisher).isDisabled());
  await publisher.getByLabel("Трейлер в AltNet").fill("ipfs://"+await p.evaluate(()=>sessionStorage.getItem("testPreview")));
  const poster=await p.evaluate(()=>{
    const canvas=document.createElement("canvas"),ctx=canvas.getContext("2d");
    ctx.fillStyle="#2877a0";ctx.fillRect(0,0,300,150);
    ctx.fillStyle="#71e6af";ctx.fillRect(0,80,300,70);
    return canvas.toDataURL().split(",")[1];
  });
  await publisher.getByLabel("Обложка выпуска").setInputFiles({name:"poster.png",mimeType:"image/png",buffer:Buffer.from(poster,"base64")});
  await btn("Убрать обложку",publisher).waitFor();
  await publisher.locator("canvas[width='256']").waitFor();
  await publisher.locator("[data-film-cast]").fill("Север, север");
  assert.ok(await publisher.locator("[data-video-submit]").isDisabled());
  await publisher.locator("[data-film-cast]").fill("Елена Маякова, Егор Зарин");
  const schedule=publisher.locator('[type="datetime-local"]');
  await schedule.fill("2099-12-30T12:15");
  await publisher.locator("[data-video-submit]:disabled").waitFor();
  await schedule.fill("2025-01-21T18:45");
  await click("Опубликовать выпуск",publisher);
  await publisher.getByText(/Выпуск подписан/).waitFor();
  await publisher.locator("summary").click();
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
  await p.context().setOffline(false);
  await p.goto(url+"tests/closed");
  assert.equal(await setup(false),cid);
  await tab("Мои выпуски");
  const own=p.locator("[data-owned-video]");
  await own.locator("p").filter({hasText:"Море и скалы"}).waitFor();
  await own.locator("canvas").first().waitFor();
  await screenshot("publisher");
  const editor=p.locator("[data-channel-art]");
  await editor.locator("summary").click();
  await editor.getByLabel("Название канала").fill("Полярная звезда");
  await editor.getByLabel("О канале").fill("Истории Севера");
  await editor.getByLabel("Баннер канала").setInputFiles({name:"banner.png",mimeType:"image/png",buffer:Buffer.from(poster,"base64")});
  await editor.getByText("Убрать баннер").waitFor();
  await editor.getByLabel("Закреплённое видео").selectOption(cid);
  await click("Сохранить оформление",editor);
  await editor.getByText(/Оформление подписано/).waitFor();
  await tab("Каналы");
  await p.locator("[data-video-channel]").filter({hasText:"Полярная звезда"}).click();
  await p.locator(".vc-studio").getByText("Истории Севера").waitFor();
  await p.locator("[data-channel-featured]").waitFor();
  await tab("Мои выпуски");
  await editor.locator("summary").click();
  await click("Сбросить оформление",editor);
  await click("Подтвердить сброс",editor);
  await editor.getByText(/Оформление снято/).waitFor();
  await own.locator("summary").click();
  await own.getByLabel("Описание").fill("Продолжение");
  await click("Сохранить выпуск",own);
  await own.locator("p").filter({hasText:"Продолжение"}).waitFor();
  await click("Снять выпуск",own);
  await click("Подтвердить снятие",own);
  await own.waitFor({state:"detached"});
  await tab("Офлайн");
  await click("Удалить копию");
  await click("Подтвердить удаление");
  await ready.waitFor({state:"detached"});
  await p.evaluate(()=>{location.hash="#section/profile";});
  await p.locator(".an-profile-options button",{hasText:"Быстрый"}).click();
  const consent=p.locator("[data-video-sync]");
  await consent.waitFor();
  assert.equal(await consent.isChecked(),false);
  if(!await p.locator("[data-space-switch]").isChecked())await p.locator("[data-space-switch]").click();
  await consent.click();
  await p.locator("[data-video-sync]:checked").waitFor();
  const lists=p.locator("[data-journal-sync]");
  assert.equal(await lists.isChecked(),false);
  await lists.click();
  await p.locator("[data-journal-sync]:checked").waitFor();
  const second=await p.evaluate(async()=>{
    const {makeMovie}=await import("/src/core/sites/movieLibrary.ts");
    const {mergeVolumes}=await import("/src/core/sites/film.ts");
    const file=new File([await (await fetch("/tests/linked.webm")).blob()],"episode.webm",{type:"video/webm"});
    const plan=await makeMovie("Путь к морю",[file],()=>{},new AbortController().signal);
    const store=new Map();
    for(const [key,read] of plan.parts)store.set(key,(await read()).slice().buffer);
    const status=window.queueStatus;
    window.queueStatus=()=>({...status(),profile:"fast"});
    window.testRecords.batch=async(bucket,[{cid,volume,profile,select,op}])=>{
      if(bucket==="site-transport"&&op==="cancel")return [true];
      if(bucket==="media-storage")return [window.queueStatus()];
      if(bucket!=="site-transport"||profile!=="fast"||cid!==plan.root)throw Error("Неверный профиль или видео");
      if(!volume)return [plan.car.slice().buffer];
      return [await mergeVolumes([store.get(volume)],volume,select)];
    };
    return plan.root;
  });
  // Independent origin storage and lock notifications, as on a separate device.
  const peer=await p.context().browser().newContext();
  try{
    const tablet=await peer.newPage();
    await tablet.route(/^https?:/,route=>new URL(route.request().url()).origin===new URL(url).origin?
      route.continue():route.abort());
    await tablet.goto(url+"tests/fixtures/platform-dialog.html");
    const request=await tablet.evaluate(async()=>{
      const {AccountService}=await import("/src/core/identity/accountService.ts");
      window.linked=new AccountService(undefined,undefined,()=>"fast");
      window.password=crypto.randomUUID();
      const {pending,request,pairingCode}=await window.linked.createEnrollment({password:window.password,deviceName:"Планшет"});
      window.pending=pending;
      return {request,pairingCode};
    });
    const main=await p.evaluate(async({request,pairingCode})=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      const token=await a.approveEnrollment(request,pairingCode);
      const {id,deviceId}=a.getSnapshot().profiles.fast;
      return {token,id,deviceId};
    },request);
    const sender=await tablet.evaluate(async({main,second})=>{
      const {captureCinema}=await import("/src/core/identity/deviceCinema.ts");
      const b=window.linked;
      await b.finishEnrollment(window.pending,window.password,main.token,main.id);
      await b.deviceSpace("fast",(s,by)=>{
        s.enabled=s.videoSync=true;
        captureCinema(s,by,{op:"watch",clip:{cid:second,title:"Путь к морю",duration:180,kind:"film",at:47}});
      });
      await b.setJournalSync(main.id,true);
      const film={cid:second,title:"Путь к морю",source:"a".repeat(64)};
      await b.movieShelf("fast",main.id,{op:"collection",name:"Кино в дорогу",first:film});
      await b.movieShelf("fast",main.id,{op:"opinion",film,value:{stars:5,text:"Только на планшете",spoiler:false}});
      return b.getSnapshot().profiles.fast.deviceId;
    },{main,second});
    const hello=await p.evaluate(async id=>(await import("/src/core/identity/accountService.ts")).accountService.prepareOwnDevicePacket("fast",id),sender);
    const packet=await tablet.evaluate(async({id,hello})=>{
      await window.linked.receiveOwnDevicePacket("fast",id,hello);
      return window.linked.prepareOwnDevicePacket("fast",id);
    },{id:main.deviceId,hello});
    await p.evaluate(async({sender,packet})=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      await a.receiveOwnDevicePacket("fast",sender,packet);
      location.hash="#section/video";
    },{sender,packet});
    const resume=p.locator("[data-video-resume]").filter({hasText:"с другого устройства"});
    await resume.waitFor();
    await screenshot("resume");
    await resume.click();
    await p.locator('[data-video-player="'+second+'"]').waitFor();
    await p.locator('.deck-main[aria-label="Пауза"]').waitFor();
    await v.evaluate(v=>new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>reject(Error("Нет движения после переноса позиции "+v.currentTime)),14000);
      v.addEventListener("timeupdate",()=>{
        if(v.videoHeight===180&&v.currentTime>49.5&&v.currentTime<55&&!v.paused){clearTimeout(timer);resolve();}
      });
    }));
    await p.locator("[data-video-close]").click();
    await p.waitForFunction(async cid=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      const view=await a.deviceSpace("fast");
      return view.cueOrder.includes(cid)&&!view.remote.some(r=>r.cid===cid);
    },second);
    const back=await p.evaluate(async id=>(await import("/src/core/identity/accountService.ts")).accountService.prepareOwnDevicePacket("fast",id),sender);
    const position=await tablet.evaluate(async({id,back,cid})=>{
      await window.linked.receiveOwnDevicePacket("fast",id,back);
      return (await window.linked.deviceSpace("fast")).remote.find(r=>r.cid===cid)?.at;
    },{id:main.deviceId,back,cid:second});
    assert.ok(position>47&&position<60);
    await tab("Коллекции");
    await p.locator("[data-collection]").filter({hasText:"Кино в дорогу"}).click();
    const card=p.locator("[data-personal-film]");
    await card.filter({hasText:"Путь к морю"}).waitFor();
    assert.match(await card.textContent(),/★ 5/);
    assert.doesNotMatch(await card.textContent(),/Только на планшете/);
  }finally{await peer.close();}
  assert.deepEqual(external,[]);
});
