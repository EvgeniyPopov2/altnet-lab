// Изолированные маршруты первого дня. Запись примеров только из одноразового профиля.
import {chromium,firefox} from "playwright";
import {createServer} from "vite";
import {register} from "./qa-accounts.mjs";
import {strict as assert} from "node:assert";
import {mkdirSync,writeFileSync} from "node:fs";
import {join,resolve} from "node:path";
import {checkPalette} from "./platform-visual.mjs";

const out=resolve(process.argv[2]||process.env.ALT_QA_OUT);
mkdirSync(out,{recursive:true});
const server=await createServer({cacheDir:join(out,".vite-first"),
  server:{host:"127.0.0.1",port:0,open:false,hmr:false,watch:null},logLevel:"error"});
const failures=[],reports=[];
// Короткий синтетический звук для проверки хода воспроизведения без выхода в сеть.
function tone(){
  const samples=16000*12,bytes=samples*2,b=Buffer.alloc(44+bytes);
  b.write("RIFF");b.writeUInt32LE(bytes+36,4);b.write("WAVEfmt ",8);b.writeUInt32LE(16,16);
  b.writeUInt16LE(1,20);b.writeUInt16LE(1,22);b.writeUInt32LE(16000,24);b.writeUInt32LE(32000,28);
  b.writeUInt16LE(2,32);b.writeUInt16LE(16,34);b.write("data",36);b.writeUInt32LE(bytes,40);
  for(let i=0;i<samples;i++)b.writeInt16LE(Math.round(400*Math.sin(2*Math.PI*300*i/16000)),44+i*2);
  return b;
}
try{
  await server.listen();
  const url="http://127.0.0.1:"+server.httpServer.address().port+"/";
  for(const engine of [chromium,firefox]){
    const browser=await engine.launch();
    try{
      for(const width of [1440,390,768,320]){
        const name=engine.name()+"-"+width;
        const c=await browser.newContext({locale:"ru-RU",reducedMotion:"reduce",viewport:{width,height:900}});
        await c.route("**/*",route=>{
          const href=route.request().url();
          if(/^https?:/.test(href)&&!href.startsWith(url)){
            if(!new URL(href).hostname.endsWith(".kaspersky-labs.com"))failures.push("external");
            return route.abort();
          }
          return route.continue();
        });
        const p=await c.newPage();
        p.setDefaultTimeout(7500);
        p.on("pageerror",e=>failures.push(e.message.slice(0,110)));
        const button=label=>p.getByRole("button",{name:label,exact:true});
        const go=async section=>{
          await p.evaluate(id=>{location.hash="#section/"+id;},section);
        };
        const frame=async (id,el)=>{
          if(width===1440&&engine===chromium)await el.screenshot({path:join(out,id+".png")});
        };
        try{
          await p.goto(url+"admin#section/feed");
          await p.locator(".gs-welcome").waitFor();
          await p.evaluate(()=>document.fonts.ready);
          await button("С чего начать").click();
          const guide=p.locator(".gs-dialog");
          await guide.waitFor();
          const articles=guide.locator("nav button");
          assert.equal(await articles.count(),8);
          for(const a of await articles.all()){
            await a.click();
            assert.equal(await guide.locator("h2").textContent(),await a.textContent());
            assert.ok(await guide.locator("li").count()>=2);
          }
          await guide.locator("input").uncheck();
          await button("Закрыть справку").click();
          await p.reload();
          await p.locator(".an-overview").waitFor();
          assert.equal(await p.locator(".gs-welcome").count(),0);
          await go("profile");
          const settings=p.locator(".gs-panel");
          await settings.locator(".gs-opt input").check();
          await frame("space1",settings);
          await settings.getByText("Место и трафик",{exact:true}).click();
          await settings.locator(".nc-resource summary").click();
          await settings.locator(".nc-resource b").filter({hasText:/\d/}).waitFor();
          await frame("space2",settings);
          await settings.getByText("Подключение и мосты Tor",{exact:true}).click();
          await settings.getByText("Управление мостами доступно в приложении AltNet.").waitFor();
          await frame("space3",settings);
          await settings.getByText("Справка AltNet",{exact:true}).click();
          await guide.getByText("Как открыть сайт",{exact:true}).click();
          await guide.getByText("Показать анимацию").click();
          await guide.locator(".gs-demo img").evaluate(el=>el.decode());
          await guide.getByText("Скрыть пример").click();
          await guide.getByText("К поиску",{exact:true}).click();
          const field=p.getByLabel("Поиск на стартовой странице");
          await field.waitFor();
          const start=p.locator(".bd-start");
          await frame("web1",start);
          await field.fill("Мои интересы");await field.press("Enter");
          await button("Открыть профиль для поиска сообществ").waitFor();
          await field.fill("alt://site/private");
          await button("Интернет").click();
          assert.equal(await field.inputValue(),"");
          await frame("web2",start);
          for(const v of ["alt://site/personal","ipfs://private","http://example.org","mail.alt","про «сайт.alt»","127.0.0.1","https://user@example.org/"]){
            await field.fill(v);await field.press("Enter");
            await start.locator("[role=alert]").waitFor();
          }
          await field.fill("музыка для дороги");
          await frame("web3",start);
          await field.press("Enter");
          const visit=p.locator(".tw-visit");
          await visit.locator("summary").click();
          const link=new URL(await visit.locator("bdi").textContent());
          assert.equal(link.hostname,"duckduckgo.com");assert.equal(link.searchParams.get("q"),"музыка для дороги");
          assert.equal(await visit.locator("[data-tor-open]").count(),0);
          await visit.getByText("Отмена").click();
          await button("Интернет").click();
          await field.fill("example.org/hello");await field.press("Enter");
          await visit.getByText("example.org",{exact:true}).waitFor();
          await visit.getByText("Отмена").click();
          await p.locator('[data-bd-route="profile"]').click();
          await p.locator("[data-identity-state=absent]").waitFor();
          await register(p,[],"anon");
          await p.locator("[data-identity-state=unlocked]").waitFor();
          const data=p.locator(".id-replica");
          const switches=["space","media","library","album"].map(k=>data.locator("[data-"+k+"-switch]"));
          assert.ok(!await switches[0].isChecked());
          assert.ok(await switches[1].isDisabled());
          for(const s of switches){await s.click();await p.waitForFunction(el=>el.checked,await s.elementHandle());}
          await data.getByText(/160 МиБ/).waitFor();
          await switches[0].click();
          await data.getByText(/· 0 МиБ/).waitFor();
          for(const s of switches.slice(1))assert.ok(await s.isDisabled());
          await go("video");
          await p.locator('[data-media-section="video"]').waitFor();
          assert.equal(await p.locator('[data-video-tab="Музыка"]').count(),0);
          if(width>1024)await p.locator('[title="Видео"] + [title="Музыка"]').click();
          else await go("music");
          await p.locator('[data-media-section="music"] .ms-library').waitFor();
          await p.locator('[data-video-tab="Плейлисты"]').click();
          await p.getByLabel("Плейлист",{exact:true}).fill("В дорогу");
          await p.getByLabel("Плейлист",{exact:true}).press("Enter");
          await p.locator(".ms-library").getByText("В дорогу",{exact:true}).first().waitFor();
          const listName=p.getByLabel("Плейлист",{exact:true});
          const listForm=p.locator("form.ms-form").filter({has:listName});
          await listName.fill("  В ДОРОГУ  ");
          await listName.press("Enter");
          await listForm.getByRole("alert").filter({hasText:"уже есть"}).waitFor();
          assert.equal(await listName.inputValue(),"  В ДОРОГУ  ");
          await listName.fill("Домой");
          await listName.press("Enter");
          const listTitle=p.locator(".ms-info h1");
          await listTitle.filter({hasText:"Домой"}).waitFor();
          await button("Переименовать").click();
          await listName.fill("В дорогу");
          await listName.press("Enter");
          await listForm.getByRole("alert").waitFor();
          assert.equal(await listTitle.textContent(),"Домой");
          await listName.fill("Вечер");
          await listName.press("Enter");
          await listTitle.filter({hasText:"Вечер"}).waitFor();
          await button("Удалить плейлист").click();
          await listForm.getByText("Отмена",{exact:true}).click();
          assert.equal(await listTitle.textContent(),"Вечер");
          await go("messages");await p.locator("[data-dialog-empty]").waitFor();
          await go("music");await p.locator('[data-video-tab="Плейлисты"]').click();
          await p.locator(".ms-library").getByText("В дорогу",{exact:true}).first().waitFor();
          const upload=p.locator("[data-local-music]");
          const deck=p.locator(".lm-deck"),audio=deck.locator("audio");
          await upload.waitFor({state:"attached"});
          await c.setOffline(true);
          try{
            await upload.setInputFiles({name:"broken.mp3",mimeType:"audio/mpeg",buffer:Buffer.from("not audio")});
            await deck.getByText(/Не удалось подготовить запись/).waitFor();
            assert.equal(await audio.getAttribute("src"),null);
            await button("Закрыть локальный плеер").click();
            const wav=name=>({name,mimeType:"audio/wav",buffer:tone()});
            await upload.setInputFiles([wav("#рок Первый.wav"),{name:"Ошибка.mp3",mimeType:"audio/mpeg",buffer:Buffer.from("broken")},wav("#джаз Второй.wav")]);
            await p.waitForFunction(()=>document.querySelector(".lm-deck audio")?.src.startsWith("blob:"));
            await audio.evaluate(el=>el.play());
            await p.waitForFunction(()=>document.querySelector(".lm-deck audio").currentTime>.2);
            const time=await audio.evaluate(el=>el.currentTime);
            await go("messages");await p.locator("[data-dialog-empty]").waitFor();
            await p.waitForFunction(t=>document.querySelector(".lm-deck audio").currentTime>t+.2,time);
            assert.ok(await audio.evaluate(el=>el.disableRemotePlayback));
            assert.ok(await deck.evaluate(el=>el.getBoundingClientRect().right<=innerWidth&&el.getBoundingClientRect().left>=0));
            if(engine===chromium)await p.screenshot({path:join(out,name+"-journey.png")});
            await button("Свернуть плеер").click();
            await button("Приостановить музыку").click();
            assert.ok(await audio.evaluate(el=>el.paused));
            await button("Продолжить музыку").click();
            await p.waitForFunction(()=>!document.querySelector(".lm-deck audio").paused);
            await button("Развернуть плеер").click();
            await button("Следующий трек").click();
            await deck.getByText(/Второй.wav/).waitFor();
            await deck.getByText(/Пропущено/).waitFor();
            await p.waitForFunction(()=>document.querySelector(".lm-deck audio").currentTime>.15);
            await go("music");
            await p.getByLabel("В дороге · повтор очереди").check();
            assert.equal(await button("Следующий трек").isEnabled(),true);
            await audio.evaluate(a=>{a.currentTime=a.duration-.1;});
            await deck.getByText(/Первый.wav/).waitFor();
            await p.waitForFunction(()=>document.querySelector(".lm-deck audio").currentTime>.15);
            await p.getByLabel("Жанр с устройства").selectOption("jazz");
            await deck.getByText(/1 \/ 1 · #джаз Второй.wav/).waitFor();
            await p.waitForFunction(()=>document.querySelector(".lm-deck audio").currentTime>.15);
            await p.getByLabel("Жанр с устройства").selectOption("");
            await deck.getByText(/Первый.wav/).waitFor();
            await p.getByLabel("В дороге · повтор очереди").uncheck();
            await button("Следующий трек").click();
            await deck.getByText(/Второй.wav/).waitFor();
            await button("Предыдущий трек").click();
            await deck.getByText(/Первый.wav/).waitFor();
            await p.waitForFunction(()=>document.querySelector(".lm-deck audio").currentTime>.15);
            await button("Закрыть локальный плеер").click();
            await deck.waitFor({state:"detached"});
          }finally{await c.setOffline(false);}
          await go("builder");
          const report=await checkPalette(p,width,out,name);
          assert.deepEqual(failures,[]);
          reports.push({name,articles:8,...report});console.log(name,JSON.stringify(report));
        }catch(e){
          await p.screenshot({path:join(out,name+"-error.png")});
          console.error(name,e.message.slice(0,420),e.stack.split("\n").filter(s=>s.includes("platform-")).slice(-2),failures);
          throw e;
        }finally{await c.close();}
      }
    }finally{await browser.close();}
  }
}finally{await server.close();writeFileSync(join(out,"first-use.json"),JSON.stringify({failures,reports},null,2));}
