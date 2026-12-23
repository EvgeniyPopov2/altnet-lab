import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import { parseArgs } from "node:util";
import { chromium, firefox, webkit } from "playwright";
import { checkConversationBrowser } from "./conversation-browser-flow.mjs";

const { values } = parseArgs({ options: { url: { type: "string", default: "http://127.0.0.1:5179/" }, engine: { type: "string", default: "chromium" }, screenshots: { type: "string" } } });
const engines = { chromium, firefox, webkit };
const origin = new URL(values.url).origin;
if (!Object.hasOwn(engines, values.engine)) throw new Error("Unsupported browser engine");
const browser = await engines[values.engine].launch(values.engine === "chromium" ? { executablePath: "C:/Program Files/Google/Chrome/Application/chrome.exe" } : {});
try {
  for (const width of [320, 390, 768, 1440]) {
    const context = await browser.newContext({ viewport: { width, height: width === 390 ? 844 : 900 } });
    await context.addInitScript(expectedOrigin => {
      if (location.origin === expectedOrigin && window.top === window) {
        localStorage.setItem("altnet.security.dismissed.v1", JSON.stringify(["intro/anon", "intro/fast"]));
      }
    }, origin);
    const requests = [];
    await context.route("**/*", route => {
      const url = route.request().url();
      if (/^https?:/.test(url) && new URL(url).origin !== origin) {
        const host = new URL(url).hostname;
        if (!["gc.kis.v2.scr.kaspersky-labs.com", "ff.kis.v2.scr.kaspersky-labs.com", "me.kis.v2.scr.kaspersky-labs.com", "local.adguard.org"].includes(host)) requests.push(host);
        return route.abort();
      }
      return route.continue();
    });
    const page = await context.newPage();
    let launches = 0;
    await page.route("**/api/browser/standalone", route => {
      if (route.request().method() === "GET") return route.fulfill({ json: { available: true } });
      assert.equal(route.request().postData(), "{}");
      launches++;
      return route.fulfill({ status: 202, json: {} });
    });
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.goto(values.url);
    await page.evaluate(() => {
      const meta = document.createElement("meta"); meta.name = "altnet-session"; meta.content = "test-only"; document.head.append(meta);
      localStorage.setItem("altnet.sites.published.index.v1", JSON.stringify([
        { slug: "alpha", title: "Сайт Альфа", createdAt: 1, updatedAt: 2 },
        { slug: "beta", title: "Сайт Бета", createdAt: 1, updatedAt: 2 },
      ]));
      localStorage.setItem("altnet.sites.published.site.v1:alpha", '<h1>Альфа содержимое</h1><script>document.body.dataset.attack="yes"</script><img src="https://example.invalid/pixel">');
      localStorage.setItem("altnet.sites.published.site.v1:beta", "<h1>Бета содержимое</h1>");
    });
    if (width < 768) await page.getByRole("button", { name: "Ещё", exact: true }).click();
    await page.getByRole("button", { name: "Браузер .alt", exact: true }).click();
    await page.getByText("Нативный браузер AltNet", { exact: true }).waitFor();
    const launch = page.getByRole("button", { name: "Открыть отдельное окно" });
    await launch.click();
    await page.getByRole("status").filter({ hasText: "Команда запуска отправлена" }).waitFor();
    assert.equal(launches, 1);
    const profileNotice = page.locator(".browser-profile-notice");
    await profileNotice.getByText("Профиль AltNet: анонимный", { exact: false }).waitFor();
    await profileNotice.locator("summary").click();
    await profileNotice.getByText("Вкладки, закладки, перевод и сохранённые копии IPFS разделены по профилям.", { exact: false }).waitFor();
    await page.evaluate(() => {
      localStorage.setItem("altnet.profile.v1", "fast");
      window.dispatchEvent(new CustomEvent("altnet:profile", { detail: { profile: "fast" } }));
    });
    await profileNotice.getByText("Профиль AltNet: приватный быстрый", { exact: false }).waitFor();
    assert.equal(await launch.isDisabled(), true);
    assert.equal(launches, 1);
    await profileNotice.locator("summary").click();
    assert.equal(await page.locator(".browser-toolbar").evaluate(element => element.scrollWidth <= element.clientWidth), true, `toolbar overflow at ${width}px`);
    const address = page.getByRole("textbox", { name: "Адрес сайта" });
    await address.fill("alpha");
    await address.press("Enter");
    const alpha = page.frameLocator('iframe[title="Сайт Альфа"]');
    await alpha.getByText("Альфа содержимое").waitFor();
    assert.equal(await alpha.locator("body").getAttribute("data-attack"), null);
    const [siteTab] = await Promise.all([context.waitForEvent("page"), page.getByRole("link", { name: "Открыть во вкладке браузера" }).click()]);
    await siteTab.frameLocator('iframe[title="Сайт Альфа"]').getByText("Альфа содержимое").waitFor();
    assert.equal(await siteTab.evaluate(() => window.opener), null);
    assert.equal(await siteTab.locator("iframe").getAttribute("sandbox"), "allow-scripts");
    assert.equal(await siteTab.frameLocator('iframe[title="Сайт Альфа"]').locator("body").getAttribute("data-attack"), null);
    assert.equal(await siteTab.locator("main").evaluate(element => element.scrollWidth <= element.clientWidth), true, `site tab overflow at ${width}px`);
    await siteTab.close();
    assert.equal(await address.inputValue(), "alt://site/alpha");
    await page.getByRole("button", { name: "Домашняя страница", exact: true }).click();
    await page.getByRole("heading",{name:"Новая вкладка"}).waitFor();
    await page.getByRole("button", { name: "Назад", exact: true }).click();
    await alpha.getByText("Альфа содержимое").waitFor();
    await page.getByRole("button", { name: "Добавить страницу в закладки" }).click();
    assert.equal(await page.getByRole("button", { name: "Убрать страницу из закладок" }).getAttribute("aria-pressed"), "true");
    if (values.screenshots) {
      await mkdir(values.screenshots, { recursive: true });
      await page.getByRole("button", { name: /^Закладки / }).click();
      await page.screenshot({ path: `${values.screenshots}/browser-${width}.png` });
      await page.getByRole("button", { name: /^Закладки / }).click();
    }
    if (width === 1440) {
      await page.keyboard.press("Control+L");
      assert.equal(await address.evaluate(element => element === document.activeElement), true);
      await page.keyboard.press("Control+T");
    } else await page.getByRole("button", { name: "Новая вкладка" }).click();
    await address.fill("alt://site/beta");
    await address.press("Enter");
    await page.frameLocator('iframe[title="Сайт Бета"]').getByText("Бета содержимое").waitFor();
    if (width >= 768) {
      await page.locator(".browser-return").click();
      await page.getByRole("button", { name: "Браузер .alt", exact: true }).click();
      await page.frameLocator('iframe[title="Сайт Бета"]').getByText("Бета содержимое").waitFor();
      assert.equal(await page.getByRole("tab").count(), 2);
    }
    if (width === 1440) {
      await page.locator(".browser-create-button").click();
      await page.getByTitle("Закрыть конструктор").click();
      await page.frameLocator('iframe[title="Сайт Бета"]').getByText("Бета содержимое").waitFor();
      assert.equal(await page.getByRole("tab").count(), 2);
    }
    await page.getByRole("button", { name: "Назад", exact: true }).click();
    await page.getByRole("heading",{name:"Новая вкладка"}).waitFor();
    await page.getByRole("button", { name: "Вперёд", exact: true }).click();
    await page.frameLocator('iframe[title="Сайт Бета"]').getByText("Бета содержимое").waitFor();
    await page.getByRole("tab", { name: "beta", exact: true }).focus();
    await page.keyboard.press("ArrowLeft");
    await alpha.getByText("Альфа содержимое").waitFor();
    await page.getByRole("button", { name: "Закрыть вкладку beta" }).click();
    assert.equal(await page.getByRole("tab").count(), 1);
    assert.equal(await page.getByRole("button", { name: "Закрыть вкладку alpha" }).isDisabled(), true);
    await page.getByRole("button", { name: "Новая вкладка" }).click();
    await address.fill("beta");
    await address.press("Enter");
    await page.frameLocator('iframe[title="Сайт Бета"]').getByText("Бета содержимое").waitFor();
    await page.getByRole("button", { name: "Закрыть вкладку beta" }).click();
    await alpha.getByText("Альфа содержимое").waitFor();
    assert.equal(await page.getByRole("tab").count(), 1);
    await address.fill("alt://homeevil");
    await address.press("Enter");
    await page.getByRole("alert").filter({ hasText: "Адрес не поддерживается" }).waitFor();
    await alpha.getByText("Альфа содержимое").waitFor();
    await address.fill("https://example.invalid/path");
    await address.press("Enter");
    await page.getByText("Сетевой запрос не выполнялся.", { exact: false }).waitFor();
    await address.fill("http://example.invalid/path");
    await address.press("Enter");
    await page.getByRole("alert").filter({ hasText: "Незащищённый HTTP не поддерживается" }).waitFor();
    await page.getByRole("button", { name: /^Закладки / }).click();
    await page.getByRole("region", { name: "Закладки" }).getByRole("button", { name: /^Сайт Альфа/ }).click();
    await alpha.getByText("Альфа содержимое").waitFor();
    await page.reload();
    if (width < 768) await page.getByRole("button", { name: "Ещё", exact: true }).click();
    await page.getByRole("button", { name: "Браузер .alt", exact: true }).click();
    await page.getByRole("button", { name: /^Закладки / }).click();
    const bookmarks = page.getByRole("region", { name: "Закладки" });
    await bookmarks.getByRole("button", { name: /^Сайт Альфа/ }).click();
    await alpha.getByText("Альфа содержимое").waitFor();
    await page.getByRole("button", { name: "Убрать страницу из закладок" }).click();
    assert.equal(await page.evaluate(() => JSON.parse(localStorage.getItem("altnet.browser.bookmarks.v1.fast")).length), 0);
    const dimensions = await page.locator("html").evaluate(element => ({ width: element.clientWidth, scroll: element.scrollWidth }));
    assert.ok(dimensions.scroll <= dimensions.width + 1, `${width}: ${JSON.stringify(dimensions)}`);
    const screenshots = width === 390 || width === 1440 ? values.screenshots : undefined;
    await checkConversationBrowser({ page, url: values.url, width, screenshots });
    assert.deepEqual(requests, []);
    assert.deepEqual(errors, []);
    await context.close();
  }
  const broken = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await broken.newPage();
  await page.goto(values.url);
  await page.evaluate(() => localStorage.setItem("altnet.browser.bookmarks.v1.anon", "{broken"));
  await page.getByRole("button", { name: "Браузер .alt", exact: true }).click();
  await page.getByRole("alert").filter({ hasText: "Не удалось прочитать закладки" }).waitFor();
  assert.equal(await page.evaluate(() => localStorage.getItem("altnet.browser.bookmarks.v1.anon")), "{broken");
  await broken.close();
  const separate = await browser.newContext({ viewport: { width: 390, height: 900 } });
  const profilePage = await separate.newPage();
  await profilePage.goto(values.url);
  const legacy = JSON.stringify([{ url: "alt://site/old", title: "Старая закладка", createdAt: 1 }]);
  await profilePage.evaluate(value => {
    localStorage.setItem("altnet.browser.bookmarks.v1", value);
    localStorage.setItem("altnet.sites.published.index.v1", JSON.stringify([{ slug: "profile-test", title: "Сайт профиля", createdAt: 1, updatedAt: 1 }]));
    localStorage.setItem("altnet.sites.published.site.v1:profile-test", "<h1>Проверка профиля</h1>");
  }, legacy);
  await profilePage.getByRole("button", { name: "Ещё", exact: true }).click();
  await profilePage.getByRole("button", { name: "Браузер .alt", exact: true }).click();
  await profilePage.getByRole("button", { name: /^Закладки / }).click();
  await profilePage.getByRole("button", { name: "Скопировать старые закладки" }).click();
  await profilePage.locator("#browser-bookmarks").getByRole("button", { name: /^Старая закладка/ }).waitFor();
  await profilePage.getByRole("textbox", { name: "Адрес сайта" }).fill("profile-test");
  await profilePage.getByRole("textbox", { name: "Адрес сайта" }).press("Enter");
  await profilePage.frameLocator('iframe[title="Сайт профиля"]').getByText("Проверка профиля").waitFor();
  await profilePage.evaluate(() => window.dispatchEvent(new CustomEvent("altnet:profile", { detail: { profile: "fast" } })));
  await profilePage.getByText("Профиль AltNet: приватный быстрый", { exact: false }).waitFor();
  await profilePage.getByRole("heading",{name:"Новая вкладка"}).waitFor();
  await profilePage.getByRole("button", { name: /^Закладки / }).click();
  assert.equal(await profilePage.locator("#browser-bookmarks").getByRole("button", { name: /^Старая закладка/ }).count(), 0);
  await profilePage.evaluate(() => window.dispatchEvent(new CustomEvent("altnet:profile", { detail: { profile: "anon" } })));
  await profilePage.frameLocator('iframe[title="Сайт профиля"]').getByText("Проверка профиля").waitFor();
  await profilePage.getByRole("button", { name: /^Закладки / }).click();
  await profilePage.locator("#browser-bookmarks").getByRole("button", { name: /^Старая закладка/ }).waitFor();
  assert.equal(await profilePage.evaluate(() => localStorage.getItem("altnet.browser.bookmarks.v1")), legacy);
  await separate.close();
  console.log(values.engine, "PASS: local navigation, tabs, bookmarks, corruption handling, isolated Alt/IPFS viewing, responsive layout and conversation return");
} finally { await browser.close(); }
