import assert from "node:assert/strict";
import { buffer } from "node:stream/consumers";
import { CarWriter } from "@ipld/car";
import { CID } from "multiformats/cid";
import { sha256 } from "multiformats/hashes/sha2";

const title = "Полевой журнал";
const headline = "На берегу до рассвета";
const altAddress = "alt://site/journal";
const article = `<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>${title}</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f7f1e5;color:#213b33;font:17px/1.55 Georgia,serif}
main{width:min(800px,100%);padding:clamp(20px,5vw,60px);margin:auto}
header{font:600 13px/1.4 system-ui,sans-serif;border-bottom:1px solid #a3aa94;padding-bottom:15px}
h1{font:normal clamp(40px,6vw,76px)/1.05 Georgia,serif;margin:.45em 0}
p{max-width:52ch}time{color:#785035;font:14px system-ui,sans-serif}
blockquote{margin:2em 0;border-left:3px solid #b16b40;padding-left:16px;font-style:italic}
</style></head><body><main><header>${title}</header>
<h1>${headline}</h1><time datetime="2026-11-26">26 ноября</time>
<p>Утром мы вышли к воде с приёмником и блокнотом. У самого берега среди коротких волн ещё слышен далёкий голос.</p>
<blockquote>Карта начинается с места, где хочется остановиться и послушать.</blockquote>
</main></body></html>`;

async function articleArchive() {
  const bytes = new TextEncoder().encode(article);
  const root = CID.createV1(0x55, await sha256.digest(bytes));
  const { writer, out } = CarWriter.create([root]);
  const data = buffer(out);
  await writer.put({ cid: root, bytes });
  await writer.close();
  return { cid: root.toString(), data: await data };
}

async function verifyReadingSpace(page, frame) {
  const bounds = await frame.boundingBox();
  const viewport = page.viewportSize();
  assert.ok(bounds && bounds.width >= viewport.width * 0.95, `Ширина сайта: ${JSON.stringify(bounds)}`);
  assert.ok(bounds.y >= 0 && bounds.height >= viewport.height * 0.65
    && bounds.y + bounds.height <= viewport.height + 2, `Высота сайта: ${JSON.stringify(bounds)}`);
  assert.equal(await page.getByRole("textbox", { name: "Адрес сайта" }).count(), 1);
  assert.equal(await page.locator(".altnet-sidebar").isVisible(), false);
  assert.equal(await page.getByRole("navigation", { name: "Основные разделы" }).isVisible(), false);
}

export async function checkConversationBrowser({ page, url, width, screenshots }) {
  const archive = await articleArchive();
  const ipfsAddress = `ipfs://${archive.cid}`;
  const btn = (name) => page.getByRole("button", { name, exact: true });
  await page.evaluate(({ article, title, altAddress, ipfsAddress }) => {
    const key = "altnet.sites.published.index.v1";
    const sites = JSON.parse(localStorage.getItem(key) ?? "[]");
    sites.push({ slug: "journal", title, createdAt: 1, updatedAt: 2 });
    localStorage.setItem(key, JSON.stringify(sites));
    localStorage.setItem("altnet.sites.published.site.v1:journal", article);
    localStorage.setItem("altnet.dm.henk.journal.v1", JSON.stringify({
      version: 1, dmId: "henk", entries: [
        { id: "field:1", createdAt: 1000, author: "them", text: `Архив выпуска: ${ipfsAddress}\nЧерновой адрес alt://site/INVALID ещё не готов.` },
        { id: "field:2", createdAt: 2000, author: "them", text: `Первый выпуск уже готов. Вот ссылка: ${altAddress}.` },
      ],
    }));
    localStorage.setItem("altnet.security.dismissed.v1", JSON.stringify(["intro/anon", "intro/fast"]));
  }, { article, title, altAddress, ipfsAddress });
  await page.goto(url);
  if (width < 768) await btn("Ещё").click();
  await btn("Браузер .alt").click();
  await page.getByText("Открыть IPFS-пакет CAR с устройства", { exact: true }).click();
  await page.getByLabel("CID сайта для импорта").fill(archive.cid);
  await page.getByLabel("Файл CAR").setInputFiles({ name: "journal.car", mimeType: "application/vnd.ipld.car", buffer: archive.data });
  await btn("Проверить и открыть").click();
  const frame = page.locator("iframe").filter({ visible: true });
  const articleHeading = frame.contentFrame().getByRole("heading", { name: headline, exact: true });
  await articleHeading.waitFor();
  assert.equal(await page.getByLabel("Адрес сайта").inputValue(), ipfsAddress);
  await page.locator(".browser-return").click();
  await btn(width < 768 ? "Чаты" : "Сообщения").click();
  await page.locator(".altnet-sidebar").getByRole("button", { name: /^Henk/ }).click();
  const draft = page.getByPlaceholder("Написать сообщение…", { exact: true });
  const dmDraft = "Вернусь к заметке после чтения.";
  await draft.fill(dmDraft);
  await page.getByText(/Черновой адрес alt:\/\/site\/INVALID/).waitFor();
  assert.equal(await btn("alt://site/INVALID").count(), 0);
  if (screenshots) await page.screenshot({ path: `${screenshots}/chat-${width}.png`, animations: "disabled" });
  for (const address of [altAddress, ipfsAddress]) {
    const link = btn(address);
    await link.focus();
    await link.press("Enter");
    await articleHeading.waitFor();
    assert.equal(await page.getByLabel("Адрес сайта").inputValue(), address);
    assert.equal(await frame.getAttribute("sandbox"), "allow-scripts");
    await verifyReadingSpace(page, frame);
    if (screenshots && address === altAddress) await page.screenshot({ path: `${screenshots}/site-${width}.png`, animations: "disabled" });
    await btn("Henk").click();
    await draft.waitFor();
    assert.equal(await draft.inputValue(), dmDraft);
    await page.waitForFunction(target => document.activeElement?.textContent === target, address);
  }
  await page.goto(url);
  await btn("Серверы").click();
  await page.locator(".altnet-sidebar").getByRole("button", { name: /^War Thunder/ }).click();
  const channelPicker = btn("Каналы сервера");
  const general = page.getByRole("button", { name: /general.*Общий чат/ });
  await channelPicker.or(general).first().waitFor();
  if (await channelPicker.isVisible()) await channelPicker.click();
  await general.click();
  const channelHistory = page.getByRole("region", { name: "Переписка канала #general" });
  await channelHistory.waitFor();
  const channelDraft = "Дополню заметку в общем канале";
  await draft.fill(channelDraft);
  if (width < 768) {
    const channel = await draft.evaluate(element => element.closest("section").getBoundingClientRect().width);
    assert.ok(channel > width * 0.8, `Переписка канала зажата списком: ${channel}px`);
  }
  await btn("Открыть браузер").click();
  await btn("War Thunder").click();
  await channelHistory.waitFor();
  assert.equal(await draft.inputValue(), channelDraft);
  await page.waitForFunction(() => document.activeElement?.getAttribute("aria-label") === "Открыть браузер");
}
