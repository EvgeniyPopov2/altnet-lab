import assert from "node:assert/strict";
import { parseArgs } from "node:util";
import { chromium, firefox, webkit } from "playwright";
import { createServer } from "vite";
import { fileURLToPath } from "node:url";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";

const { values } = parseArgs({ options: { engine: { type: "string", default: "chromium" } } });
const cacheDir = await mkdtemp(path.join(tmpdir(),"altnet-rtc-test-"));
const server = await createServer({ cacheDir, configFile: false, root: fileURLToPath(new URL("../", import.meta.url)),
  esbuild: {jsx: "automatic"}, logLevel: "error", server: {host: "127.0.0.1", port: 0, hmr: false} });
try {
  await server.listen();
  const browser = await { chromium, firefox, webkit }[values.engine].launch(values.engine === "chromium" && process.env.DESIGN_BROWSER ? {executablePath: process.env.DESIGN_BROWSER} : {});
  try {
    const page = await browser.newPage();
    const failures = [];
    page.on("pageerror", e => failures.push(e.message));
    await page.addInitScript(() => {
      window.meterDeviceRequests = 0;
      Object.defineProperty(navigator, "mediaDevices", { configurable:true, value:{
        getUserMedia() { window.meterDeviceRequests++; throw new Error("Индикатор запросил физическое устройство"); },
      } });
    });
    const url = "http://127.0.0.1:" + server.httpServer.address().port + "/test.html";
    await page.route(url, route => route.fulfill({ contentType:"text/html", body:'<!doctype html><meta charset="utf-8"><div id="root"></div><script type="module" src="/tests/fixtures/rtc-activity.tsx"></script>' }));
    await page.goto(url);
    const supported = await page.evaluate(() => typeof (window.AudioContext || window.webkitAudioContext) === "function");
    if (!supported) {
      await page.getByRole("button", { name: "Проверить доступность" }).click();
      await page.getByText("Этот браузер не поддерживает измерение уровня звука.").waitFor();
      console.log(values.engine, "— сообщение об отсутствии Web Audio без запроса доступа к устройству");
    } else {
      await page.getByRole("button",{name:"Начать"}).click();
      const first = page.getByRole("region",{name:"Участник 0"}), second = page.getByRole("region",{name:"Участник 1"});
      const speak = (r, v) => r.locator('output[data-speaking="' + v + '"]').waitFor({state:"attached",timeout:5000});
      const press = (r,name) => r.getByRole("button",{name, exact:true}).click();
      await speak(first,false); await speak(second,false);
      await press(first,"Сигнал"); await speak(first,true); await speak(second,false);
      await press(second,"Сигнал"); await speak(second,true); await speak(first,true);
      await press(first,"Тишина"); await speak(first,false); await speak(second,true);
      await press(second,"Микрофон"); await speak(second,false);
      await press(second,"Микрофон"); await speak(second,true);
      await press(second,"Слушатель"); await speak(second,false);
      assert.equal(await second.locator("output").getAttribute("data-track"),"live");
      await press(second,"Слушатель"); await speak(second,true);
      await press(second,"Окончание"); await speak(second,false);
      await press(first,"Сигнал"); await speak(first,true);
      console.log(values.engine, "— две звуковые дорожки, одновременная речь, тишина, mute, остановка и повторное подключение индикатора");
    }
    assert.equal(await page.evaluate(() => window.meterDeviceRequests), 0);
    assert.deepEqual(failures, []);
  } finally { await browser.close(); }
} finally { await server.close(); await rm(cacheDir,{recursive:true,force:true}); }
