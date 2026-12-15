import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import path from "node:path";
import { parseArgs } from "node:util";
import { chromium, firefox, webkit } from "playwright";

const { values } = parseArgs({ options: {
  url: { type: "string", default: "http://127.0.0.1:5174" }, engine: { type: "string", default: "chromium" },
  screenshots: { type: "string" },
} });
const engine = { chromium, firefox, webkit }[values.engine];
assert.ok(engine);
const browser = await engine.launch(values.engine === "chromium" && process.env.DESIGN_BROWSER ? { executablePath: process.env.DESIGN_BROWSER } : {});
if (values.screenshots) await mkdir(values.screenshots, {recursive:true});
const origin = new URL(values.url).origin;
const button = (root, name) => root.getByRole("button", {name, exact:true});
async function checkScreen(el) {
  const measurements = await el.evaluate(node => {
    const r = node.getBoundingClientRect();
    return [innerWidth, innerHeight, r.x, r.y, r.right, r.bottom, node.scrollWidth - node.clientWidth];
  });
  const [width,height,x,y,right,bottom,over] = measurements;
  assert.ok(x >= -1 && y >= -1 && right <= width+1 && bottom <= height+1 && over <= 1, JSON.stringify(measurements));
}
try {
  for (const [width,height] of [[320,568],[390,844],[740,360],[768,1024],[1440,900]]) {
    for (const theme of ["pulse","folio"]) {
      const context = await browser.newContext({ viewport:{width,height}, screen:{width,height}, reducedMotion:"reduce", locale:"ru-RU" });
      try {
        await context.addInitScript(({ theme, origin }) => {
          if (location.origin !== origin) return;
          localStorage.setItem("altnet.appearance.v1", theme);
          window.testDeviceRequests = 0;
          // Изолированные варианты по умолчанию позволяют проверить UI без перечисления устройств компьютера.
          Object.defineProperty(navigator, "mediaDevices", { configurable:true, value:Object.assign(new EventTarget(), {
            enumerateDevices:async () => [],
            getUserMedia:() => { window.testDeviceRequests++; throw new Error("Физическое устройство в UI-тесте"); },
          }) });
        }, { theme, origin });
        const p=await context.newPage();
        p.setDefaultTimeout(8000);
        const errors=[];
        p.on("pageerror",e=>errors.push(e.message));
        await p.goto(origin+"/admin#section/security");
        // Подсказка исчезает по таймеру. Закрываем её только пока кнопка есть в DOM.
        const dismissCoach = () => button(p,"Закрыть все").evaluateAll(buttons => buttons.forEach(el => el.click()));
        const heading=p.getByRole("heading",{name:"Устройства и сессии"});
        await heading.waitFor(); await dismissCoach();
        assert.equal(await p.locator("html").getAttribute("data-appearance"),theme);
        await checkScreen(p.locator(".sc-scroll"));
        const phone=p.getByRole("article",{name:"Телефон", exact:true});
        const detail=phone.locator("summary");
        await detail.focus(); await detail.press("Enter");
        assert.ok(await phone.locator("code").isVisible());
        await detail.press("Enter");
        if (width===1440 && theme==="folio" && values.screenshots) {
          await heading.scrollIntoViewIfNeeded(); await p.evaluate(()=>document.fonts.ready);
          await p.screenshot({path:path.join(values.screenshots,"security-1440.png"),animations:"disabled"});
        }
        await dismissCoach(); await button(phone,"Доверять").click();
        assert.equal(await phone.locator(".sc-trust").getAttribute("data-trust"),"trusted");
        await button(phone,"Отозвать").click();
        assert.equal(await phone.locator(".sc-trust").getAttribute("data-trust"),"revoked");
        await dismissCoach(); await button(p,"Выполнить ротацию").click();
        assert.equal(await p.locator(".sc-key dd").first().textContent(),"1");
        await dismissCoach(); await p.locator(".sc-tools summary").filter({hasText:"Тестовое устройство"}).click();
        await p.getByLabel("Статус устройства").selectOption("trusted");
        await button(p,"Добавить устройство").click();
        assert.ok(await p.getByRole("article",{name:/Устройство #/}).count());
        // Независимый вход через реальную кнопку профиля, с возвратом фокуса после закрытия.
        await p.goto(origin+"/admin#section/profile");
        await p.reload();
        const opener=p.getByRole("button",{name:/Голос и видео|Звук и видео/}).last();
        await opener.waitFor(); await dismissCoach(); await opener.focus(); await opener.press("Enter");
        const dialog=p.getByRole("dialog",{name:"Голос и видео"});
        await dialog.waitFor(); await checkScreen(dialog);
        assert.ok(await dialog.evaluate(el=>el.matches(":modal") && el.contains(document.activeElement)));
        const slider=dialog.getByRole("slider",{name:"Громкость звука"}); const previous=Number(await slider.inputValue());
        await slider.focus(); await slider.press("ArrowLeft");
        assert.equal(Number(await slider.inputValue()),previous-1);
        if (width===390 && theme==="pulse" && values.screenshots) {
          await dialog.locator(".vv-content").evaluate(n=>n.scrollTop=0); await p.evaluate(()=>document.fonts.ready);
          await p.screenshot({path:path.join(values.screenshots,"settings-390.png"),animations:"disabled"});
        }
        await dialog.getByRole("button",{name:/Пользовательский/}).click();
        await dialog.getByRole("combobox",{name:"Шумоподавление"}).selectOption("music");
        const video=button(dialog,"Видео"); await video.focus(); await video.press("Enter");
        const toggle=dialog.getByRole("switch",{name:"Разрешить видео в анонимном профиле"});
        assert.equal(await toggle.getAttribute("aria-checked"),"false");
        assert.ok(await dialog.getByRole("combobox",{name:"Устройство видео"}).isDisabled());
        await toggle.click();
        assert.ok(await dialog.getByRole("combobox",{name:"Устройство видео"}).isEnabled());
        await toggle.click();
        await button(dialog,"Отладка").click();
        assert.ok(await dialog.getByText("Сводка",{exact:true}).isVisible());
        assert.equal(await p.evaluate(()=>window.testDeviceRequests),0);
        await p.keyboard.press("Escape"); await dialog.waitFor({state:"detached"});
        assert.ok(await opener.evaluate(el=>el===document.activeElement));
        assert.deepEqual(errors,[]);
        console.log(theme,width,"— устройства, ротация, голос, видео, клавиатура");
      } finally { await context.close(); }
    }
  }
} finally { await browser.close(); }
