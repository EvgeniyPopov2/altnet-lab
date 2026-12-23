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
        const center=p.locator("[data-security-center]");
        await center.waitFor(); await dismissCoach();
        assert.equal(await p.locator("html").getAttribute("data-appearance"),theme);
        assert.equal(await center.locator("[data-identity-device]").count(),0);
        await button(center,"Открыть профиль").click();
        await p.locator("[data-identity-state=absent]").waitFor();
        await p.evaluate(async()=>{
          const {accountService:a}=await import("/src/core/identity/accountService.ts");
          await a.register({name:"Ветер",callsign:"Ветер-1",fastName:"Лёд",fastCallsign:"Станция-5",deviceName:"Стенд",password:crypto.randomUUID()});
          location.hash="#section/profile";
        });
        await p.locator("[data-identity-state=unlocked]").waitFor();
        await p.evaluate(()=>{location.hash="#section/security";});
        const device=center.locator("[data-identity-device]");
        await device.waitFor();
        assert.match(await device.locator("b").textContent(),/^Устройство [A-F0-9]{10}$/);
        assert.equal(await center.locator("[data-identity-device]").count(),1);
        assert.ok(await center.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        await button(center,"Заблокировать AltNet").click();
        await device.waitFor({state:"detached"});
        await button(center,"Открыть профиль").click();
        await p.locator("[data-identity-state=locked]").waitFor();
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
        assert.equal(await dialog.getByRole("switch",{name:/Разрешить видео/}).count(),0);
        assert.equal(await dialog.getByRole("combobox",{name:"Устройство видео"}).count(),0);
        await dialog.getByText(/Для камеры, показа экрана/).waitFor();
        await button(dialog,"Звуки").click();
        const sounds=dialog.locator("[data-sound-preview]");
        assert.equal(await sounds.locator("button").count(),4);
        await sounds.locator("button").first().click();
        await sounds.getByText(/Воспроизведение завершено/).waitFor();
        await sounds.locator("button").last().click();
        await sounds.locator("button").last().click();
        await sounds.getByText("Остановлено").waitFor();
        await button(dialog,"Отладка").click();
        assert.ok(await dialog.getByText("Сводка",{exact:true}).isVisible());
        assert.equal(await p.evaluate(()=>window.testDeviceRequests),0);
        await p.keyboard.press("Escape"); await dialog.waitFor({state:"detached"});
        assert.ok(await opener.evaluate(el=>el===document.activeElement));
        assert.deepEqual(errors,[]);
        console.log(theme,width,"— устройство, блокировка, голос, сигналы, запрет камеры Tor, клавиатура");
      } finally { await context.close(); }
    }
  }
} finally { await browser.close(); }
