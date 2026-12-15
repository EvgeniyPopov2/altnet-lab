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
const engines = { chromium, firefox, webkit };
assert.ok(Object.hasOwn(engines, values.engine));
const browser = await engines[values.engine].launch(values.engine === "chromium" && process.env.DESIGN_BROWSER
  ? { executablePath: process.env.DESIGN_BROWSER } : {});
if (values.screenshots) await mkdir(values.screenshots, { recursive: true });
try {
  for (const [width, height] of [[320, 568], [390, 844], [768, 1024], [1440, 900]]) {
    const ctx = await browser.newContext({ viewport: { width, height }, locale: "ru-RU", reducedMotion: "reduce" });
    try {
      // Набор писем принадлежит только одноразовому профилю теста.
      await ctx.addInitScript(() => {
        localStorage.setItem("altnet.security.dismissed.v1", JSON.stringify(["intro/anon", "intro/fast"]));
        if (localStorage.getItem("altnet.mail.store.v1")) return;
        const letters = [
          ["Майя · Полевая студия", "Письма с маяка", "Добрый вечер!\n\nСегодня смотритель пустил нас наверх. Когда откроешь запись, послушай первые несколько секунд. Перед голосом там слышно, как на ветру дрожит стекло.\n\nВыберем эту дорожку для нового выпуска?\n\nМайя"],
          ["Лев · Редакция", "Сверяем заметки", "Оставил правки к дневнику экспедиции."],
          ["Студия «Берег»", "Встреча в субботу", "Начнём в два у старого причала."],
        ];
        const messages = letters.map(([from, subject, body], i) => ({
          id: "fixture-" + i, from, to: ["Студия · Полевой эфир"], subject, body, folder: "inbox",
          createdAt: Date.UTC(2026, 10, 26 - i, 8, 12), updatedAt: Date.UTC(2026, 10, 26 - i, 8, 12),
        }));
        localStorage.setItem("altnet.mail.store.v1", JSON.stringify({ version: 1, messages }));
      });
      const page = await ctx.newPage();
      const errors = [];
      page.on("pageerror", error => errors.push(error.message));
      await page.goto(new URL("/admin#section/mail", values.url).href);
      const mail = page.getByRole("region", { name: "Почтовый ящик" });
      const b = (name, root = mail) => root.getByRole("button", {name, exact:true});
      await mail.waitFor();
      if (width >= 768) {
        await b("Оформление", page).click();
        const dialog = page.getByRole("dialog", { name: "Оформление" });
        await dialog.getByRole("radio", { name:/Фолио/ }).check();
        await b("Готово", dialog).click();
        assert.equal(await page.locator(".altnet-client-layout").getAttribute("data-appearance"), "folio");
      }
      const list = mail.getByRole("complementary", { name: "Папки и письма" });
      const folders = mail.getByRole("navigation", { name: "Почтовые папки" });
      const chooseFolder = async name => {
        if (!await list.isVisible()) await b("К списку писем").click();
        await folders.getByRole("button", { name: new RegExp(name) }).click();
      };
      const openLetter = async subject => list.getByRole("button", { name: new RegExp(subject) }).click();
      const narrow = await mail.evaluate(el => el.clientWidth <= 700);
      const heading = name => mail.getByRole("heading", { name, exact: true });
      await openLetter("Письма с маяка");
      await heading("Письма с маяка").waitFor();
      assert.equal(await list.isVisible(), !narrow);
      assert.ok(await mail.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
      if (values.screenshots && [390,1440].includes(width)) {
        await page.evaluate(() => document.fonts.ready);
        await page.screenshot({ animations:"disabled", path:path.join(values.screenshots, "mail-" + width + ".png") });
      }
      if (narrow) {
        await b("К списку писем").click();
        assert.ok(await list.isVisible());
      }
      const search = mail.getByRole("searchbox");
      await search.fill("причала");
      assert.equal(await list.locator(".an-mail-row").count(),1);
      await search.press("Escape");
      await b("Фильтры писем").click();
      await b("Непрочитанные").click();
      assert.equal(await list.locator(".an-mail-row").count(),2);
      await b("Очистить фильтры").click();
      await b("Фильтры писем").click();
      await openLetter("Письма с маяка");
      await b("Ответить").click();
      assert.equal(await mail.getByLabel("Кому", {exact:true}).inputValue(),"Майя · Полевая студия");
      await mail.getByLabel("Текст", {exact:true}).fill("Выбираю запись с маяка.");
      const image = await page.evaluate(() => {
        const canvas = document.createElement("canvas");
        canvas.width = canvas.height = 8;
        const paint = canvas.getContext("2d");
        paint.fillStyle = "#8e69ad";
        paint.fillRect(0, 0, 8, 8);
        return canvas.toDataURL("image/png").split(",")[1];
      });
      await mail.locator("input[type=file]").setInputFiles({ name:"маяк.png", mimeType:"image/png", buffer:Buffer.from(image, "base64") });
      await mail.getByRole("button", {name:/Убрать вложение/}).waitFor();
      await b("Сохранить черновик").click();
      await heading("Re: Письма с маяка").waitFor();
      await b("Продолжить черновик").click();
      await mail.getByLabel("Тема", {exact:true}).fill("Наш выпуск");
      await b("Сохранить черновик").click();
      await heading("Наш выпуск").waitFor();
      await page.reload();
      await mail.waitFor();
      await chooseFolder("Черновики");
      await openLetter("Наш выпуск");
      await heading("Наш выпуск").waitFor();
      const store = () => page.evaluate(() => JSON.parse(localStorage.getItem("altnet.mail.store.v1")).messages);
      assert.equal((await store()).filter(m => m.folder === "drafts").length, 1);
      assert.equal((await store()).find(m => m.folder === "drafts").body, "Выбираю запись с маяка.");
      const attachments = (await store()).find(m => m.folder === "drafts").attachments;
      assert.equal(attachments.length, 1);
      assert.equal(attachments[0].mime, "image/png");
      await b("Переслать").click();
      assert.equal(await mail.getByLabel("Кому", {exact:true}).inputValue(), "");
      await mail.getByRole("button", {name:/Убрать вложение/}).waitFor();
      await b("Отменить редактирование").click();
      await b("Продолжить черновик").click();
      await b("Отправить").click();
      assert.equal((await store()).filter(m => m.folder === "sent").length, 0);
      const notice = page.getByRole("button", { name:"Понятно", exact:true });
      if (await notice.isVisible()) await notice.click();
      await b("Отменить редактирование").click();
      await mail.getByText("Сведения и действия", { exact:true }).click();
      await mail.getByRole("combobox", { name:"Переместить в папку" }).selectOption("inbox");
      await heading("Наш выпуск").waitFor();
      assert.equal((await store()).find(m => m.subject === "Наш выпуск").folder, "inbox");
      assert.deepEqual(errors,[]);
      console.log(values.engine, width, "— папки, чтение, поиск, фильтры, черновик, запрет отправки, перемещение");
    } finally { await ctx.close(); }
  }
} finally { await browser.close(); }
