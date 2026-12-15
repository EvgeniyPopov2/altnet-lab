import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import path from "node:path";
import { parseArgs } from "node:util";
import { chromium, firefox, webkit } from "playwright";

const { values } = parseArgs({ options: {
  url: { type: "string", default: "http://127.0.0.1:5174" },
  engine: { type: "string", default: "chromium" },
  screenshots: { type: "string" },
} });
const base = new URL(values.url).origin;
const engine = { chromium, firefox, webkit }[values.engine];
assert.ok(engine, "Неизвестный движок");
const browser = await engine.launch(values.engine === "chromium" && process.env.DESIGN_BROWSER
  ? { executablePath: process.env.DESIGN_BROWSER } : {});
if (values.screenshots) await mkdir(values.screenshots, { recursive: true });
const sizes = [[1440, 900], [820, 1024], [740, 560], [390, 844], [320, 568]];
const errors = [];
try {
  for (const variant of ["signal", "folio"]) {
    for (const [width, height] of sizes) {
      const context = await browser.newContext({
        viewport: { width, height }, screen: { width, height }, hasTouch: width < 700, locale: "ru-RU",
        reducedMotion: width === 320 ? "reduce" : "no-preference",
      });
      const outside = new Set();
      await context.route("**/*", route => {
        const url = new URL(route.request().url());
        if (!["http:", "https:"].includes(url.protocol) || url.origin === base) return route.continue();
        // Защитное ПО на машине может добавлять собственный запрос до загрузки приложения.
        if (!["gc.kis.v2.scr.kaspersky-labs.com", "ff.kis.v2.scr.kaspersky-labs.com", "me.kis.v2.scr.kaspersky-labs.com", "local.adguard.org"].includes(url.hostname)) outside.add(url.hostname);
        return route.abort();
      });
      const page = await context.newPage();
      page.setDefaultTimeout(7000);
      page.on("pageerror", e => errors.push(e.message));
      const button = (name) => page.getByRole("button", { name, exact: true });
      async function checkDirectory(backLabel) {
        const list = page.locator(".dc-directory");
        const thread = page.locator(".dc-conversation");
        if (width <= 740) {
          assert.ok(await thread.isVisible() && !await list.isVisible());
          await button(backLabel).click();
          assert.ok(await list.isVisible() && !await thread.isVisible());
          await list.locator('button[aria-current="true"]').click();
          assert.ok(await thread.isVisible() && !await list.isVisible());
          return;
        }
        const [left, right] = await Promise.all([list.boundingBox(), thread.boundingBox()]);
        assert.ok(left && right && left.width > 0 && right.width > 0
          && left.x + left.width <= right.x + 1 && Math.abs(left.y - right.y) <= 1,
          `${variant} · ${width} — список должен быть слева от переписки в одном ряду`);
      }
      const shot = async name => {
        const dims = await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth, document.documentElement.scrollHeight, innerHeight]);
        assert.ok(dims[0] <= dims[1] + 1 && dims[2] <= dims[3] + 1, `${variant}/${width}/${name} ${dims}`);
        if (!values.screenshots || ![390, 1440].includes(width)) return;
        assert.ok(await page.evaluate(() => document.fullscreenElement === document.documentElement), "Снимки делаются в подтверждённом полном экране");
        await page.evaluate(async () => { await document.fonts.ready; await Promise.allSettled(document.getAnimations().filter(a => a.playState === "running" && Number.isFinite(a.effect?.getComputedTiming().endTime)).map(a => a.finished)); });
        await page.screenshot({ path: path.join(values.screenshots, `${variant}-${width}-${name}.png`), animations: "disabled" });
      };
      try {
        await page.goto(base + "/design/?compare=1");
        await page.getByRole("button", { name: variant === "folio" ? /Фолио/ : /Пульс/ }).click();
        await page.waitForFunction(() => !document.querySelector(".dw-dialog").open);
        await page.waitForFunction(() => document.fullscreenElement === document.documentElement);
        // Полный экран Firefox в headless занимает весь виртуальный монитор.
        // После отдельной проверки входа восстанавливаем нужный размер для теста вёрстки.
        const actualSize = await page.evaluate(() => [innerWidth, innerHeight]);
        if (actualSize[0] !== width || actualSize[1] !== height) {
          assert.ok(!values.screenshots, "Для полноэкранного снимка нужен монитор целевого размера");
          await page.evaluate(() => document.exitFullscreen());
          await page.setViewportSize({ width, height });
        }
        assert.deepEqual(await page.evaluate(() => [innerWidth, innerHeight]), [width, height]);
        await checkDirectory("К списку диалогов");
        await shot("chat");
        const draft = page.getByRole("textbox", { name: "Текст сообщения" });
        await draft.fill("Вернусь к этой записи");
        await button("Открыть сайт «Атлас эфира» в браузере").click();
        const address = page.getByRole("textbox", { name: "Адрес сайта" });
        await page.waitForFunction(() => document.querySelector(".db-address input")?.value === "alt://site/atlas");
        assert.equal(await address.count(), 1);
        assert.equal(await page.getByRole("navigation", { name: "Разделы AltNet" }).isVisible(), false);
        await shot("site");
        await button("Читать выпуск").click();
        await page.getByRole("heading", { name: "Между станциями" }).waitFor();
        await button("Назад").click();
        assert.equal(await address.inputValue(), "alt://site/atlas");
        await button("Вперёд").click();
        assert.match(await address.inputValue(), /field\.html$/);
        await button("Новая вкладка").click();
        await button("Ввести адрес").waitFor();
        await shot("browser");
        await button("Ввести адрес").click();
        assert.equal(await address.evaluate(n => n === document.activeElement), true);
        await address.fill("alt://site/outside");
        await address.press("Enter");
        await page.getByRole("heading", { name: "Адрес вне показа" }).waitFor();
        if (width <= 620) {
          await page.getByRole("button", { name: /Обзор вкладок/ }).click();
          const tablist = page.getByRole("dialog", { name: "Обзор вкладок" });
          await tablist.getByRole("button", { name: /Закрыть вкладку «Адрес вне показа»/ }).click();
          await tablist.getByRole("button", { name: "Скрыть обзор" }).click();
        } else {
          await button("Закрыть вкладку «Адрес вне показа»").click();
        }
        assert.match(await address.inputValue(), /field\.html$/);
        await button(width <= 620 ? "Вернуться в общение" : "К общению").click();
        await draft.waitFor();
        assert.equal(await draft.inputValue(), "Вернусь к этой записи");
        await button("Добавить сообщение в демо").click();
        await page.getByRole("log").getByText("Вернусь к этой записи").waitFor();
        await button("Серверы").click();
        await page.getByRole("heading", { name: "Общий эфир" }).waitFor();
        await checkDirectory("К списку каналов");
        await shot("server");
        await button("Браузер").click();
        assert.match(await address.inputValue(), /field\.html$/);
        await page.goBack();
        await page.getByRole("heading", { name: "Общий эфир" }).waitFor();
        await button("Ещё").click();
        await button("Почта").click();
        const letter = page.getByRole("button", { name: /Письмо с перевала/ });
        await letter.click();
        await button("Ответить").waitFor();
        await shot("mail");
        await button("Ответить").click();
        await page.locator("#dm-mail-answer").fill("Сверим карту в четверг");
        await button("Сохранить черновик").click();
        await page.getByText("Черновик сохранён в этом сеансе.").waitFor();
        await button("Чаты").click();
        await button("Ещё").click();
        await button("Почта").click();
        await button("Продолжить черновик").click();
        assert.equal(await page.locator("#dm-mail-answer").inputValue(), "Сверим карту в четверг");
        if (width === 1440 || width === 390) {
          await button("Браузер").click();
          await button("Уведомления").click();
          assert.ok(await page.getByRole("radio", { name: "Тихий индикатор" }).isChecked());
          await button("Проверить уведомление").click();
          assert.equal(await page.locator(".ri-toast").isVisible(), false);
          await button("Уведомления · есть непрочитанное").click();
          await button("Отметить прочитанным").click();
          await button("Уведомления").click();
          await page.getByRole("radio", { name: "Быстрый ответ" }).check();
          await button("Проверить уведомление").click();
          await shot("notification");
          await button("Ответить").click();
          await page.getByRole("textbox", { name: "Быстрый ответ для Майи" }).fill("Прочитаю сегодня");
          await button("Добавить ответ в переписку").click();
          assert.match(await address.inputValue(), /field\.html$/);
          await button(width <= 620 ? "Вернуться в общение" : "К общению").click();
          await button("Чаты").click();
          if (width <= 740) await button("К списку диалогов").click();
          await page.getByRole("button", { name: /Майя Ветрова/ }).click();
          await page.getByRole("heading", { name: "Майя Ветрова" }).waitFor();
          await page.getByText("Прочитаю сегодня", { exact: true }).waitFor();
          assert.equal(await page.locator(".dc-entry").getByText("Посмотришь второй выпуск?", { exact: true }).count(), 2);
          await button("Браузер").click();
          // Новое открытие обычной точки входа, без параметров варианта и hash.
          await page.goto(base + "/design/");
          await address.waitFor();
          assert.match(await address.inputValue(), /field\.html$/);
          assert.equal(await page.locator(".dw").getAttribute("data-variant"), variant);
          await button(width <= 620 ? "Вернуться в общение" : "К общению").click();
          await page.getByRole("heading", { name: "Майя Ветрова" }).waitFor();
          const saved = await page.evaluate(() => Object.fromEntries(Object.entries(localStorage).filter(([key]) => key.startsWith("altnet."))));
          assert.ok(Object.keys(saved).every(key => key.startsWith("altnet.designReview.")));
          for (const input of ["Сверим карту", "Прочитаю сегодня", "Вернусь к этой записи", "alt://site/outside"]) assert.ok(!JSON.stringify(saved).includes(input));
        }
        assert.deepEqual([...outside], []);
        console.log(`${variant} · ${width}×${height} — OK`);
      } finally { await context.close(); }
    }
  }
  assert.deepEqual(errors, []);
} finally { await browser.close(); }
