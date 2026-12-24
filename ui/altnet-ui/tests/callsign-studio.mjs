import {register} from "./qa-accounts.mjs";
import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import path from "node:path";
import { parseArgs } from "node:util";
import { chromium, firefox, webkit } from "playwright";

const { values } = parseArgs({ options: {
  url: { type: "string", default: "http://127.0.0.1:5174" },
  engine: { type: "string", default: "chromium" },
  target: { type: "string" },
  screenshots: { type: "string" },
} });
const base = new URL(values.url).origin;
const targets = ["signal", "folio", "admin"];
assert.ok(!values.target || targets.includes(values.target), "Неизвестный экран");
const engines = { chromium, firefox, webkit };
assert.ok(Object.hasOwn(engines, values.engine), "Неизвестный браузер");
const browser = await engines[values.engine].launch(
  values.engine === "chromium" && process.env.DESIGN_BROWSER ? { executablePath: process.env.DESIGN_BROWSER } : {}
);
const viewports = [[320, 568], [390, 844], [768, 1024], [1440, 900]];
if (values.screenshots) await mkdir(values.screenshots, { recursive: true });

const button = (root, name) => root.getByRole("button", { name, exact: true });
const mark = (root, room) => root.locator(room ? `svg.bm-mark[data-room="${room}"]` : "svg.bm-mark[data-room]");
const signature = node => node.evaluate(el => ({
  room: el.dataset.room,
  glyph: el.dataset.glyph,
  palette: el.dataset.palette,
  drawing: el.innerHTML,
}));

async function capture(page, name, width) {
  if (!values.screenshots || ![390, 1440].includes(width)) return;
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ animations: "disabled", path: path.join(values.screenshots, name + ".png") });
}

async function checkDialogBounds(dialog, page) {
  const bounds = await dialog.boundingBox();
  const { width, height } = page.viewportSize();
  assert.ok(bounds && bounds.x >= -1 && bounds.y >= -1 && bounds.x + bounds.width <= width + 1
    && bounds.y + bounds.height <= height + 1, "Мастерская не поместилась в окно");
  assert.ok(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1), "В мастерской появилась горизонтальная прокрутка");
  const action = button(dialog, "Применить");
  await action.scrollIntoViewIfNeeded();
  assert.ok(await action.evaluate(el => {
    const { left, top, width, height } = el.getBoundingClientRect();
    return el.contains(document.elementFromPoint(left + width / 2, top + height / 2));
  }), "Кнопка сохранения перекрыта");
}

async function designFlow(page, variant, width) {
  const edit = button(page, "Изменить позывной");
  const dialog = page.getByRole("dialog", { name: "Позывной беседы" });
  const header = page.locator(".dc-thread-head");
  const fields = ["Рисунок", "Палитра"].map(name => dialog.getByRole("group", { name, exact: true }));
  const choose = (group, name) => group.getByRole("radio", { name, exact: true }).check();
  const headerMark = mark(header, "air");
  const directory = page.locator(".dc-directory");
  const row = name => directory.getByRole("button", { name: new RegExp("^" + name) });
  const showDirectory = async () => {
    if (!await directory.isVisible()) await button(page, "К списку диалогов").click();
  };
  const selectRoom = async name => {
    await showDirectory();
    await row(name).click();
  };

  await page.goto(base + "/design/?view=" + variant + "&motif=altnet#chat");
  await edit.waitFor();
  if (values.screenshots && [390, 1440].includes(width)) {
    if (width < 700) {
      await button(page, "Ещё").click();
      await button(page, "Оформление и полный экран").click();
    }
    await button(page, "На весь экран").click();
    await page.waitForFunction(() => document.fullscreenElement === document.documentElement);
    assert.equal(await page.evaluate(() => innerWidth), width);
  }
  const initial = await signature(headerMark);
  assert.equal(initial.glyph, "cascade");
  assert.equal(initial.palette, "lime");
  await showDirectory();
  const mayaBefore = await signature(mark(row("Майя Ветрова"), "maya"));
  const groupBefore = await signature(mark(row("Пешком по городу"), "walk"));
  await row("Полевой эфир").click();

  await edit.focus();
  await edit.press("Enter");
  await choose(fields[0], variant === "folio" ? "Маяк" : "Комета");
  await choose(fields[1], variant === "folio" ? "Лёд" : "Коралл");
  const preview = await signature(mark(dialog, "air").first());
  assert.equal(preview.glyph, variant === "folio" ? "beacon" : "comet");
  assert.equal(preview.palette, variant === "folio" ? "frost" : "coral");
  assert.notEqual(preview.drawing, initial.drawing);
  assert.deepEqual(await signature(headerMark), initial, "Предпросмотр изменил знак до применения");
  await checkDialogBounds(dialog, page);
  await capture(page, `${variant}-${width}-studio`, width);
  if (values.screenshots && [390, 1440].includes(width)) {
    await dialog.screenshot({ animations: "disabled", path: path.join(values.screenshots, `${variant}-${width}-editor.png`) });
  }
  await page.keyboard.press("Escape");
  await dialog.waitFor({ state: "hidden" });
  assert.deepEqual(await signature(headerMark), initial, "Закрытие по Escape изменило позывной");
  assert.ok(await edit.evaluate(el => el === document.activeElement), "Фокус после отмены не вернулся к беседе");

  await edit.click();
  await choose(fields[0], "Комета");
  await choose(fields[1], "Коралл");
  await button(dialog, "Применить").click();
  await dialog.waitFor({ state: "hidden" });
  const updated = await signature(headerMark);
  assert.equal(updated.glyph, "comet");
  assert.equal(updated.palette, "coral");
  assert.notEqual(updated.drawing, initial.drawing, "Геометрия и цвет эмблемы не изменились");
  await capture(page, `${variant}-${width}-chat`, width);
  await showDirectory();
  assert.deepEqual(await signature(mark(row("Полевой эфир"), "air")), updated);
  assert.deepEqual(await signature(mark(row("Пешком по городу"), "walk")), groupBefore);
  assert.deepEqual(await signature(mark(row("Майя Ветрова"), "maya")), mayaBefore);

  await selectRoom("Майя Ветрова");
  await page.getByRole("heading", { name: "Майя Ветрова", exact: true }).waitFor();
  assert.equal(await edit.count(), 0, "У личной беседы есть кнопка изменения знака собеседника");
  await selectRoom("Полевой эфир");
  assert.deepEqual(await signature(headerMark), updated);
  await button(page, "Открыть сайт «Атлас эфира» в браузере").click();
  await page.locator(".db-atlas").waitFor();
  const back = button(page, width <= 620 ? "Вернуться в общение" : "К общению");
  assert.deepEqual(await signature(mark(back, "air")), updated, "Браузер потерял позывной исходной беседы");
  await button(page, "Новая вкладка").click();
  await capture(page, `${variant}-${width}-tab`, width);
  await back.click();
  await edit.waitFor();
  await page.reload();
  await edit.waitFor();
  assert.deepEqual(await signature(headerMark), updated, "После перезапуска знак изменился");

  await edit.click();
  await button(dialog, "Вернуть исходный").click();
  await button(dialog, "Отмена").click();
  await dialog.waitFor({ state: "hidden" });
  assert.deepEqual(await signature(headerMark), updated, "Отмена сброса затронула сохранённый знак");
  await edit.click();
  await button(dialog, "Вернуть исходный").click();
  await button(dialog, "Применить").click();
  await dialog.waitFor({ state: "hidden" });
  await page.reload();
  await edit.waitFor();
  assert.deepEqual(await signature(headerMark), initial, "Сброс не восстановил исходную эмблему");
}

async function adminFlow(page,width) {
  await page.addInitScript(()=>localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]'));
  await page.goto(base+"/admin#section/profile");
  await page.locator("[data-identity-state=absent]").waitFor();
  const [id]=await register(page);
  await page.evaluate(()=>{location.hash="#section/feed";});
  const contact=button(page,"Открыть беседу Полярник");
  const identity=await signature(mark(contact));
  assert.ok(identity.drawing);
  await contact.click();
  const card=page.locator('section[data-identity-contact="'+id+'"]');
  await card.waitFor();
  assert.deepEqual(await signature(mark(card).first()),identity);
  await page.keyboard.press("Control+k");
  const search=page.getByLabel("Поиск по разделам и беседам");
  await search.fill("Браузер");await search.press("Enter");
  await page.locator(".browser-return").waitFor();
  await button(page,"Новая вкладка").click();
  await page.getByRole("textbox",{name:"Адрес сайта"}).click();
  assert.ok(await page.getByRole("textbox",{name:"Адрес сайта"}).evaluate(el=>el===document.activeElement));
  await page.locator(".browser-return").click();
  await card.waitFor();
  assert.deepEqual(await signature(mark(card).first()),identity);
  if(width<768)await page.locator(".altnet-mobile-list-button").click();
  const row=page.locator('[data-dm-contact="'+id+'"]');
  assert.equal(await row.getAttribute("aria-current"),"true");
  assert.deepEqual(await signature(mark(row)),identity);
}

try {
  for (const [width, height] of viewports) {
    for (const target of values.target ? [values.target] : targets) {
      const context = await browser.newContext({ viewport: { width, height }, screen: { width, height },
        hasTouch: width < 700, locale: "ru-RU", reducedMotion: "reduce" });
      try {
        // Все действия происходят в отдельном пустом профиле без личной переписки.
        const page = await context.newPage();
        page.setDefaultTimeout(9000);
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        if (target === "admin") await adminFlow(page, width);
        else await designFlow(page, target, width);
        assert.deepEqual(errors, []);
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
        console.log(values.engine, width, target, "— OK");
      } finally { await context.close(); }
    }
  }
} finally { await browser.close(); }
