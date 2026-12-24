import {register,community} from "./qa-accounts.mjs";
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
    localStorage.setItem("altnet.profile.v1","anon");
    localStorage.setItem("altnet.security.dismissed.v1", JSON.stringify(["intro/anon", "intro/fast"]));
  }, { article, title, altAddress, ipfsAddress });
  await page.goto(new URL("/admin#section/profile",url).href);
  await page.locator("[data-identity-state=absent]").waitFor();
  await register(page,[]);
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
  const {room}=await community(page);
  const draft=room.locator("[data-room-text]");
  await draft.fill("Архив выпуска: "+ipfsAddress+" Черновой адрес alt://site/INVALID ещё не готов.");
  await room.locator("[data-room-post-add]").click();
  await room.locator("[data-room-post]").first().waitFor();
  await draft.fill("Первый выпуск уже готов. Вот ссылка: "+altAddress+".");
  await room.locator("[data-room-post-add]").click();
  await room.locator("[data-room-post]").nth(1).waitFor();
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
    await page.locator(".browser-return").click();
    await draft.waitFor();
    assert.equal(await draft.inputValue(), dmDraft);
    await page.waitForFunction(target => document.activeElement?.textContent === target, address);
  }
  // The channel editor must disappear in the private messages view.
  await page.evaluate(()=>{location.hash="#section/messages";});
  await page.locator("[data-dialog-empty]").waitFor();
  assert.equal(await page.locator("[data-room-text]").count(),0);
}
