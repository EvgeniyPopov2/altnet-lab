import assert from "node:assert/strict";
import { parseArgs } from "node:util";
import { chromium, firefox } from "playwright";

const {values} = parseArgs({options:{
  url:{type:"string", default:"http://127.0.0.1:5174"}, engine:{type:"string", default:"chromium"},
}});
const browser = await {chromium, firefox}[values.engine].launch(
  values.engine === "chromium" && process.env.DESIGN_BROWSER ? { executablePath:process.env.DESIGN_BROWSER } : {}
);
const button = (scope, name) => scope.getByRole("button", {name, exact:true});
const fixtureUrl = new URL("/tests/fixtures/native-voice.html", values.url).href;
try {
  const page = await browser.newPage({ viewport:{width:390,height:844}, locale:"ru-RU" });
  page.setDefaultTimeout(9000);
  page.setDefaultNavigationTimeout(30000);
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.addInitScript(() => {
    localStorage.setItem("altnet.profile.v1", "fast");
    localStorage.setItem("altnet.security.dismissed.v1", JSON.stringify(["intro/fast", "intro/anon"]));
    const f = window.voiceFixture = { joins:0, leaves:0, mutes:[], captures:0, delay:false, activate:() => {},
      state:{phase:"idle",self:"node1",peer:"node2",muted:false,localLevel:.7,remoteLevel:.8,localSpeaking:false,remoteSpeaking:false} };
    if (!navigator.mediaDevices) Object.defineProperty(navigator, "mediaDevices", {value:{}});
    Object.defineProperty(navigator.mediaDevices, "getUserMedia", {value:() => { f.captures++; throw Error("Физический захват"); }});
    window.altNetVoice = {
      async status() { return {...f.state}; },
      async join() {
        if (navigator.userActivation && !navigator.userActivation.isActive) throw Error("Для входа нужен жест");
        f.joins++;
        if (f.delay) await new Promise(r => { f.activate = r; });
        f.state.phase = "waiting";
        f.state.muted = false;
      },
      async mute(value) {
        if (!value && navigator.userActivation && !navigator.userActivation.isActive) throw Error("Для микрофона нужен жест");
        f.mutes.push(value); f.state.muted = value;
      },
      async leave() { f.leaves++; f.state.phase = "idle"; },
    };
  });
  // Even a web page supplying a lookalike API cannot enable native voice.
  await page.goto(new URL("/admin#section/servers/altdev/voice", values.url).href, {waitUntil:"domcontentloaded"});
  await page.locator('[data-section="servers"]').getByRole("heading",{name:"Мои серверы"}).waitFor();
  assert.equal(await page.locator("[data-community-room]").count(),0);
  assert.equal(await page.locator("[data-air-join]").count(), 0);
  assert.equal(await page.evaluate(() => window.voiceFixture.joins), 0);
  await page.goto(fixtureUrl);
  const join = button(page, "Войти в Эфир");
  const room = page.getByRole("dialog", {name:"Эфир", exact:true});
  const tile = (peer, speaking) => room.locator('[data-person="' + peer + '"][data-speaking="' + speaking + '"]');
  const config = values => page.evaluate(v => window.dispatchEvent(new CustomEvent("fixture-settings",{detail:v})), values);
  const state = patch => page.evaluate(v => Object.assign(window.voiceFixture.state, v), patch);
  await join.waitFor();
  assert.equal(await page.evaluate(() => window.voiceFixture.joins), 0);
  await join.click();
  await room.getByText("Ожидаем собеседника").waitFor();
  await state({phase:"connected",localSpeaking:true,remoteSpeaking:true});
  await tile("remote",true).waitFor();
  await tile("local",true).waitFor();
  const localSign = await tile("local", true).locator(".bm-mark").getAttribute("data-room");
  const peerSign = await tile("remote", true).locator(".bm-mark").getAttribute("data-room");
  assert.notEqual(localSign, peerSign);
  await button(room,"Выключить микрофон").click();
  await tile("local",false).waitFor();
  await tile("remote",true).waitFor();
  await button(room,"Включить микрофон").click();
  await tile("local",true).waitFor();
  await state({localSpeaking:false,remoteSpeaking:false});
  await tile("remote",false).waitFor();
  await button(room, "Завершить звонок").click();
  await room.waitFor({state:"hidden"});
  await page.waitForFunction(() => window.voiceFixture.leaves === 1);
  await state({self:"node2",peer:"node1"});
  await join.click();
  await state({phase:"connected",remoteSpeaking:true});
  await tile("remote",true).waitFor();
  assert.equal(await tile("local",false).locator(".bm-mark").getAttribute("data-room"), peerSign);
  assert.equal(await tile("remote",true).locator(".bm-mark").getAttribute("data-room"), localSign);
  await state({phase:"error",error:"Узел недоступен"});
  await room.getByRole("alert").getByText("Узел недоступен").waitFor();
  assert.equal(await room.locator('[data-speaking="true"]').count(),0);
  await button(room,"Войти снова").click();
  await room.getByText("Ожидаем собеседника").waitFor();
  const controls = ["panic","fast","voice","role","server"];
  for (const key of controls) {
    const before = await page.evaluate(() => window.voiceFixture.leaves);
    await config({[key]:key === "server" ? "wt" : key === "panic"});
    await room.waitFor({state:"hidden"});
    assert.equal(await page.locator("[data-air-join]").count(),0);
    await page.waitForFunction(n => window.voiceFixture.leaves > n, before);
    await config({[key]:key === "server" ? "altdev" : key !== "panic"});
    await join.click();
    await room.getByText("Ожидаем собеседника").waitFor();
  }
  await page.keyboard.press("Escape");
  await room.waitFor({state:"hidden"});
  await page.evaluate(() => { window.voiceFixture.delay = true; });
  await join.click();
  await room.waitFor();
  const before = await page.evaluate(() => window.voiceFixture.leaves);
  await config({panic:true});
  await room.waitFor({state:"hidden"});
  await page.evaluate(() => window.voiceFixture.activate());
  await page.waitForFunction(n => window.voiceFixture.leaves >= n + 2 && window.voiceFixture.state.phase === "idle", before);
  assert.equal(await page.evaluate(() => window.voiceFixture.captures), 0);
  assert.deepEqual(await page.evaluate(() => window.voiceFixture.mutes),[true,false]);
  assert.deepEqual(errors,[]);
  console.log(values.engine, "— обе роли, речь и тишина, микрофон, ошибка и повторный вход, смена комнаты, профиля, Паника и запоздалый ответ");
} finally { await browser.close(); }
