import assert from "node:assert/strict";
import {CID} from "multiformats/cid";
import {sha256} from "multiformats/hashes/sha2";
import {execFileSync} from "node:child_process";
import {testPages} from "./qa-test-pages.mjs";
import {register} from "./qa-accounts.mjs";

const [film]=JSON.parse(execFileSync(process.execPath,["tests/movie-fixture.mjs","--feature"],{windowsHide:true,maxBuffer:8*1024**2}));
const clips=await Promise.all(Array.from({length:24},async(_,i)=>({
  cid:CID.createV1(0x71,await sha256.digest(new TextEncoder().encode("saved"+i))).toString(),
  kind:"film",title:"Выпуск "+i,
})));

await testPages(async ({p,click,btn,url})=>{
  await p.route("**/src/**",async route=>{
    const file=new URL(route.request().url()).pathname;
    if(!["/src/screens/VideoHub.tsx","/src/core/sites/movieLibrary.ts"].includes(file))return route.continue();
    const response=await route.fetch();
    return route.fulfill({response,body:(await response.text()).replaceAll("workspaceRecords()","window.testRecords")});
  });
  await p.goto(url+"tests/fixtures/platform-dialog.html");
  await p.evaluate(async()=>{
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    await a.initialize();
    (await import("/tests/fixtures/platform-travel.jsx")).video();
    Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{
      if(!window.allowCopy)throw Error("Отказано");
      window.copied=text;
    }}});
    const shelf=a.movieShelf.bind(a);
    let initial=true;
    a.movieShelf=async(...args)=>{
      if(initial){initial=false;throw Error("Список занят");}
      return shelf(...args);
    };
    window.prepareShelf=shelf;
  });
  await click("Открыть профиль");assert.ok(await p.evaluate(()=>window.profileOpened));
  await register(p,[]);
  await btn("Попробовать снова").waitFor();
  const cid=await p.evaluate(async({film,clips})=>{
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    const {makeMovie}=await import("/src/core/sites/movieLibrary.ts");
    const bytes=Uint8Array.from(atob(film),x=>x.charCodeAt(0));
    const input=new File([bytes],"video.webm",{type:"video/webm"});
    const plan=await makeMovie("Ночной маршрут",[input],()=>{},new AbortController().signal);
    const store=new Map([[plan.root,plan.car]]);
    for(const [key,read] of plan.parts)store.set(key,await read());
    window.testRecords={async batch(bucket,[{cid,volume,profile}]){
      if(bucket!=="site-transport"||profile!=="anon")throw Error("Смешение профилей");
      return [store.get(volume??cid).slice().buffer];
    }};
    const id=a.getSnapshot().profiles.anon.id;
    const save=action=>window.prepareShelf("anon",id,action);
    const movie={title:"Ночной маршрут",cid:plan.root,kind:"film"};
    await save({op:"follow",id:"e".repeat(64),value:true});
    await save({op:"watch",clip:{...movie,at:28,duration:96}});
    for(const clip of [movie,...clips])await save({op:"save",clip,value:true});
    return plan.root;
  },{film,clips});
  await click("Попробовать снова");
  await click("Вернуться на сервер");
  assert.equal(await p.evaluate(()=>window.server),"a".repeat(64)+":c123456789012345");
  await click("К видео");
  await btn("К видео").waitFor({state:"detached"});
  await p.evaluate(async()=>{
    await import("/src/workspaceAppearance.css");
    document.documentElement.dataset.appearance="pulse";
    document.body.style.background="var(--an-bg)";
  });
  const welcome=p.locator("[data-video-resume]");
  assert.ok((await welcome.boundingBox()).y<480);
  assert.ok(await welcome.locator(".vh-still").evaluate(el=>el.querySelector(".vh-art").getBoundingClientRect().width>=el.clientWidth-1));
  if(process.env.ALT_QA_OUT)await p.screenshot({path:process.env.ALT_QA_OUT+"/library-"+p.viewportSize().width+".png"});
  await click("К сохранённым видео");
  await p.locator('[data-video-tab="Сохранённые"][aria-current="page"]').waitFor();
  await click("Для вас");
  await click("К видео");
  await welcome.waitFor();
  assert.equal(await p.getByText("Добавьте первый ролик").count(),0);
  await welcome.click();
  const deck=p.locator("[data-video-player]");
  const player=p.frameLocator(".cinema-deck iframe").locator("video");
  const position=after=>player.evaluate((video,after)=>new Promise((resolve,reject)=>{
    const start=performance.now();
    function check(){
      if(video.readyState>=1&&(after?video.currentTime>=27:video.currentTime<5))return resolve(true);
      if(performance.now()-start>6000)return reject(Error("Позиция "+video.currentTime));
      setTimeout(check,50);
    }
    check();
  }),after);
  await position(true);
  const capture=async name=>{
    if(process.env.ALT_QA_OUT)await p.screenshot({path:process.env.ALT_QA_OUT+"/"+name+"-"+p.viewportSize().width+".png"});
  };
  await click("Пауза",deck);
  await capture("player");
  await player.evaluate(v=>{
    window.seeks=[];
    window.addEventListener("message",e=>{
      if(e.source===parent&&e.data?.type==="altnet.stage-control"&&e.data.op==="seek")window.seeks.push(e.data.at);
    });
  });
  const slider=deck.getByRole("slider",{name:"Позиция воспроизведения"});
  const rect=await slider.boundingBox();
  await p.mouse.move(rect.x+rect.width*.31,rect.y+rect.height/2);
  await p.mouse.down();
  await p.mouse.move(rect.x+rect.width*.72,rect.y+rect.height/2,{steps:14});
  assert.equal(await player.evaluate(()=>window.seeks.length),0);
  await p.mouse.up();
  const afterSeek=async (min,max)=>{
    await p.waitForFunction(([min,max])=>{
      const at=Number(document.querySelector(".deck-meter input")?.value);
      return at>min&&at<max;
    },[min,max]);
    assert(await player.evaluate(v=>v.paused));
  };
  await afterSeek(64,76);
  assert.equal(await player.evaluate(()=>window.seeks.length),1);
  await slider.press("ArrowLeft");
  await p.waitForFunction(()=>Number(document.querySelector(".deck-meter input").value)>60);
  await p.evaluate(()=>document.activeElement?.blur());
  await p.keyboard.press("j");
  await afterSeek(54,63);
  await click("Вперёд на 10 секунд",deck);await afterSeek(64,76);
  await click("Назад на 10 секунд",deck);await afterSeek(54,63);
  await click("Свернуть плеер",deck);
  await capture("mini");
  await click("Развернуть плеер",deck);
  await click("Воспроизвести",deck);
  await click("С начала",deck);await position(false);
  await click("Скопировать ссылку",deck);
  await deck.getByText("Скопируйте CID из строки ниже.").waitFor();
  await p.evaluate(()=>{window.allowCopy=true;});
  await click("Скопировать ссылку",deck);
  await btn("Скопировано",deck).waitFor();
  assert.equal(await p.evaluate(()=>window.copied),"ipfs://"+cid);
  assert.equal(await deck.getByText("Скопируйте CID из строки ниже.").count(),0);
  await p.locator("[data-video-close]").click();
  // После «С начала» позиция может уже не требовать возобновления.
  await click("Сохранённые");
  await p.locator("[data-video-open]").first().waitFor();
  await click("Подписки");
  await p.locator(".vc-list summary").filter({hasText:"Управление подписками"}).click();
  await p.locator(".vc-list[open]").waitFor();
  const missing=p.getByRole("button",{name:/^Убрать недоступный канал/});
  await missing.click();await missing.waitFor({state:"detached"});
  await click("Сохранённые");
  assert.equal(await p.locator("[data-video-open]").count(),24);
  await click("Показать ещё");
  assert.equal(await p.locator("[data-video-open]").count(),25);
  await p.locator('[data-video-open="'+cid+'"]').click();
  await deck.waitFor();
  assert.equal(await deck.getAttribute("data-video-player"),cid);
  await player.waitFor();await p.locator("[data-video-close]").click();
});
