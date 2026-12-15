import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import path from "node:path";
import { parseArgs } from "node:util";
import { chromium, firefox, webkit } from "playwright";

const { values } = parseArgs({ options: {
  url: { type:"string", default:"http://127.0.0.1:5174" }, engine:{type:"string",default:"chromium"}, screenshots:{type:"string"},
} });
const origin = new URL(values.url).origin;
const browser = await {chromium,firefox,webkit}[values.engine].launch(values.engine === "chromium" && process.env.DESIGN_BROWSER ? { executablePath:process.env.DESIGN_BROWSER } : {});
try {
  if (values.screenshots) await mkdir(values.screenshots, { recursive:true });
  for (const [width,height] of [[390,844],[1440,900],[320,568],[768,1024]]) {
    const context = await browser.newContext({ viewport:{width,height},screen:{width,height},locale:"ru",reducedMotion:"reduce" });
    try {
      const page = await context.newPage();
      page.setDefaultTimeout(8000);
      const errors=[];
      page.on("pageerror", error => errors.push(error.message));
      await context.addInitScript(({origin,light}) => {
        if (window.top === window && location.origin === origin) {
          localStorage.setItem("altnet.security.dismissed.v1", JSON.stringify(["intro/anon","intro/fast"]));
          localStorage.setItem("altnet.appearance.v1", light ? "folio":"pulse");
        }
      },{ origin,light:width>=768 });
      const base = origin + "/admin#section/";
      await page.goto(base+"messages");
      const png = await page.evaluate(() => {
        const canvas = document.createElement("canvas"); canvas.width=280; canvas.height=164;
        const ctx=canvas.getContext("2d");
        ctx.fillStyle="#b3d3cd"; ctx.fillRect(0,0,280,164);
        ctx.strokeStyle="#88aeb1"; ctx.lineWidth=1;
        for(let x=0;x<280;x+=18){ctx.beginPath();ctx.moveTo(x,0);ctx.lineTo(x,164);ctx.stroke();}
        for(let y=0;y<164;y+=18){ctx.beginPath();ctx.moveTo(0,y);ctx.lineTo(280,y);ctx.stroke();}
        ctx.fillStyle="#e2d3a8"; ctx.beginPath(); ctx.moveTo(0,0);ctx.lineTo(205,0);ctx.bezierCurveTo(140,50,260,100,123,96);ctx.bezierCurveTo(73,80,85,170,0,151);ctx.closePath();ctx.fill();ctx.stroke();
        ctx.strokeStyle="#423b5a";ctx.setLineDash([5,5]);ctx.beginPath();ctx.moveTo(42,138);ctx.lineTo(117,84);ctx.lineTo(184,65);ctx.stroke();
        ctx.fillStyle="#a94c43";ctx.beginPath();ctx.arc(184,65,7,0,Math.PI*2);ctx.fill();return canvas.toDataURL("image/png").split(",")[1];
      });
      const file = "Схема бухты.png";
      await page.locator(".dm-composer input[type=file]").setInputFiles({ name:file,mimeType:"image/png",buffer:Buffer.from(png,"base64") });
      const download = page.locator(".dm-composer").getByRole("link",{name:"Скачать "+file,exact:true});
      await download.waitFor();
      const original = "Встречаемся у старого маяка?";
      const quotation = "Вода спокойнее всего у северного мола.";
      await download.evaluate(async (el, {original,quotation,file}) => {
        const bytes=await (await fetch(el.href)).arrayBuffer();
        const hash = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",bytes)), b=>b.toString(16).padStart(2,"0")).join("");
        const day = new Date(2026,10,26,10,30).getTime();
        const entries = [
          {id:"m1",author:"them",text:original},
          {id:"m2",author:"me",text:"Да, к семи буду на месте.",replyTo:"m1",delivery:"read"},
          {id:"m3",author:"them",text:"> "+quotation+"\nОтметил на схеме, где будем записывать.",attachments:[{cid:"cidv1-sha256-"+hash,name:file,mime:"image/png",size:bytes.byteLength}]},
        ].map((m,i)=>({...m,createdAt:day+i*60000}));
        localStorage.setItem("altnet.dm.henk.journal.v1",JSON.stringify({version:1,dmId:"henk",entries}));
      },{original,quotation,file});
      await page.goto(base+"feed");await page.locator(".an-overview").waitFor();
      await page.goto(base+"messages");
      const dm=page.locator(".dm-conversation");
      const source=dm.locator("#dm-message-m1");
      const reply=dm.locator("#dm-message-m2 .cv-reply");
      const attachment=dm.locator("#dm-message-m3 .cv-file");
      await reply.waitFor();
      assert.equal(await dm.getByRole("blockquote",{name:"Цитата"}).innerText(),quotation);
      assert.equal(await dm.locator(".dm-row").count(),3);
      if(values.screenshots && [390,1440].includes(width)){
        await page.evaluate(() => document.documentElement.requestFullscreen());
        await page.waitForFunction(()=>document.fullscreenElement === document.documentElement);
        await page.evaluate(()=>document.fonts.ready);
        await page.screenshot({path:path.join(values.screenshots,"dm-"+width+".png"),animations:"disabled"});
      }
      await attachment.getByRole("button",{name:"Просмотреть изображение "+file}).click();
      const preview = attachment.getByRole("dialog",{name:file});
      await preview.waitFor(); await page.keyboard.press("Escape"); await preview.waitFor({state:"hidden"});
      await reply.click();
      assert.ok(await source.evaluate(el=>el===document.activeElement));
      const menu=source.getByRole("button",{name:/Действия с сообщением/});
      await menu.focus(); await menu.press("Enter");
      await page.getByRole("button",{name:"Ответить",exact:true}).click();
      const draft=dm.getByRole("textbox",{name:"Текст сообщения"});
      assert.ok(await draft.evaluate(el=>el===document.activeElement));
      assert.ok(await dm.locator(".dm-draft-reply .cv-reply").isVisible());
      await dm.getByRole("button",{name:"Убрать ответ",exact:true}).click();
      await draft.fill("Моя заметка");
      await menu.click(); await page.getByRole("button",{name:"Цитировать",exact:true}).click();
      assert.equal(await draft.inputValue(),"Моя заметка\n> "+original+"\n");
      await dm.getByRole("button",{name:"Отправить",exact:true}).click();
      assert.equal(await dm.locator(".dm-row").count(),3);
      assert.equal(await draft.inputValue(),"Моя заметка\n> "+original+"\n");
      await draft.fill(""); await draft.blur();
      await source.evaluate(el=>el.blur());
      assert.ok(await dm.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
      await page.reload();
      await dm.getByText(/Нет локальной копии/).waitFor();
      assert.equal(await dm.getByRole("button",{name:"Просмотреть изображение "+file}).count(),0);
      await page.evaluate(() => {
        const key = "altnet.dm.henk.journal.v1";
        const journal = JSON.parse(localStorage.getItem(key));
        const first = journal.entries.find(message => message.id === "m1");
        first.deletedAt = first.createdAt + 5000;
        journal.entries.find(message => message.id === "m3").replyTo = "absent";
        localStorage.setItem(key, JSON.stringify(journal));
      });
      await page.reload();
      await reply.getByText("Сообщение удалено", { exact: true }).waitFor();
      assert.ok(!(await dm.innerText()).includes(original));
      const missing = dm.locator("#dm-message-m3 .cv-reply");
      await missing.getByText("Исходное сообщение недоступно", { exact: true }).waitFor();
      assert.equal(await missing.evaluate(element => element.tagName), "DIV");
      await menu.click();
      assert.ok(await page.getByRole("button",{name:"Копировать текст",exact:true}).isDisabled());
      assert.equal(await page.getByRole("button",{name:"Цитировать",exact:true}).count(),0);
      assert.deepEqual(errors,[]);
      console.log(values.engine,width,"— цитата, ответ с переходом, локальный файл, черновик и политика");
    } finally { await context.close(); }
  }
} finally { await browser.close(); }
