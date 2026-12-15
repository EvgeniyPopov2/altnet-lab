import assert from "node:assert/strict";
import { chromium } from "playwright";

const browser = await chromium.launch(process.env.DESIGN_BROWSER ? { executablePath: process.env.DESIGN_BROWSER } : {});
const origin = process.env.ALTNET_TEST_ORIGIN || "http://127.0.0.1:5187";

function contrast(first, second) {
  const luminance = color => {
    const components = color.match(/\d+/g).slice(0, 3).map(Number).map(value => {
      const channel = value / 255;
      return channel <= .04045 ? channel / 12.92 : ((channel + .055) / 1.055) ** 2.4;
    });
    return .2126 * components[0] + .7152 * components[1] + .0722 * components[2];
  };
  const values = [luminance(first), luminance(second)].sort((a, b) => b - a);
  return (values[0] + .05) / (values[1] + .05);
}

try {
  for (const width of [320, 390, 1440]) {
    const context = await browser.newContext({ viewport: { width, height: width === 320 ? 568 : 900 }, locale: "ru" });
    try {
      const page = await context.newPage();
      await page.goto(`${origin}/admin`);
      await page.getByRole("button", { name: "Оформление", exact: true }).click();
      const dialog = page.getByRole("dialog", { name: "Оформление" });
      for (const theme of ["Пульс", "Фолио"]) {
        await dialog.getByRole("radio", { name: theme, exact: true }).check();
        for (const accent of ["По теме", "Мята", "Ирис", "Лазурь", "Янтарь"]) {
          await dialog.getByRole("radio", { name: accent, exact: true }).check();
          const colors = await page.evaluate(() => {
            const root = getComputedStyle(document.documentElement);
            const style = name => root.getPropertyValue(name).trim();
            const resolve = value => {
              const element = document.createElement("span");
              element.style.color = value;
              document.body.appendChild(element);
              const result = getComputedStyle(element).color;
              element.remove();
              return result;
            };
            return ["--an-accent", "--an-panel", "--an-soft", "--an-on-accent"].map(name => resolve(style(name)));
          });
          assert.ok(contrast(colors[0], colors[1]) >= 4.5, `${theme}/${accent} panel ${colors}`);
          assert.ok(contrast(colors[0], colors[2]) >= 4.5, `${theme}/${accent} soft ${colors}`);
          assert.ok(contrast(colors[0], colors[3]) >= 4.5, `${theme}/${accent} button ${colors}`);
        }
      }
      await dialog.getByRole("radio", { name: "Лазурь", exact: true }).check();
      await dialog.getByRole("button", { name: "Готово", exact: true }).click();
      await page.reload();
      assert.equal(await page.locator("html").getAttribute("data-accent"), "blue");
      assert.equal(await page.locator("html").getAttribute("data-appearance"), "folio");
      await page.getByRole("button", { name: "Оформление", exact: true }).click();
      assert.ok(await dialog.getByRole("radio", { name: "Лазурь", exact: true }).isChecked());
      const bounds = await dialog.boundingBox();
      assert.ok(bounds && bounds.x >= 0 && bounds.y >= 0 && bounds.x + bounds.width <= width + 1);
      await dialog.getByRole("radio", { name: "Лазурь", exact: true }).focus();
      await page.keyboard.press("ArrowRight");
      assert.ok(await dialog.getByRole("radio", { name: "Янтарь", exact: true }).isChecked());
      const secondPage = await context.newPage();
      await secondPage.goto(`${origin}/admin`);
      assert.equal(await secondPage.locator("html").getAttribute("data-accent"), "amber");
      await dialog.getByRole("radio", { name: "Мята", exact: true }).check();
      await secondPage.waitForFunction(() => document.documentElement.dataset.accent === "mint");
      await page.evaluate(() => localStorage.setItem("altnet.accent.v1", "unknown"));
      await secondPage.waitForFunction(() => document.documentElement.dataset.accent === "default");
      await page.reload();
      assert.equal(await page.locator("html").getAttribute("data-accent"), "default");
    } finally { await context.close(); }
  }
  console.log("Две темы, пять акцентов, контраст, клавиатура и сохранение проверены на трёх размерах.");
} finally { await browser.close(); }
