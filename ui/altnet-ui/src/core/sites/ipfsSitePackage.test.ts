import { describe, expect, it, vi } from "vitest";
import { CarReader, CarWriter } from "@ipld/car";
import * as cbor from "@ipld/dag-cbor";
import { CID } from "multiformats/cid";
import * as raw from "multiformats/codecs/raw";
import { sha256 } from "multiformats/hashes/sha2";
// Здесь проверяем чтение старых архивов с искусственными блоками A/B/C.
// Проверка настоящих файлов и отказ до хеширования — в publication.test.ts
// и upload-privacy.mjs.
vi.mock("../security/publication",async original=>({
  ...await original<typeof import("../security/publication")>(), cleanPublicationMarkup:async(text:string)=>text
}));
import { createSitePackage, openSitePage, parseSiteRoot, SITE_CHUNK_BYTES, verifySitePackage, verifySiteSlice, mergeSiteSlices } from "./ipfsSitePackage";
import { adaptFromSiteBuilderDoc, exportSingleHtml } from "../../builder/exporter";

async function archive(roots: CID[], blocks: { cid: CID; bytes: Uint8Array }[]) {
  const { writer, out } = CarWriter.create(roots);
  const reading = (async () => {
    const pieces: Uint8Array[] = [];
    let size = 0;
    for await (const p of out) { pieces.push(p); size += p.length; }
    const result = new Uint8Array(size);
    let offset = 0;
    for (const p of pieces) { result.set(p, offset); offset += p.length; }
    return result;
  })();
  for (const block of blocks) await writer.put(block);
  await writer.close();
  return reading;
}

describe("проверяемый IPLD-пакет сайта", () => {
  const pages = [
    { path: "index.html", title: "Главная", html: "<h1>Привет, AltNet</h1>" },
    { path: "about.html", title: "О нас", html: "<p>" + "x".repeat(SITE_CHUNK_BYTES + 11) + "</p>" },
  ];
  it("создаёт воспроизводимый CAR с настоящими ссылками IPLD и восстанавливает страницы", async () => {
    const first = await createSitePackage("Проверка", pages);
    const second = await createSitePackage("Проверка", [...pages].reverse());
    expect(first.root).toBe(second.root);
    expect(first.car).toEqual(second.car);
    const reader = await CarReader.fromBytes(first.car);
    const root = parseSiteRoot(first.root);
    const manifest = cbor.decode((await reader.get(root))!.bytes) as { pages: { chunks: unknown[] }[] };
    expect(CID.asCID(manifest.pages[0].chunks[0])).not.toBeNull();
    const result = await verifySitePackage(first.car, first.root);
    expect(result).toEqual({root:first.root,title:"Проверка",pages:[pages[1],pages[0]]});
  });
  it("отклоняет подмену содержимого, несовпадающий корень и посторонние блоки", async () => {
    const site = await createSitePackage("Проверка", pages);
    const reader = await CarReader.fromBytes(site.car);
    const root = (await reader.getRoots())[0];
    const blocks = [];
    for await (const block of reader.blocks()) blocks.push(block);
    const altered = blocks.map((block, index) => index === 1 ? { ...block, bytes: block.bytes.slice() } : block);
    altered[1].bytes[0] ^= 1;
    await expect(verifySitePackage(await archive([root], altered), site.root)).rejects.toThrow(/целостности/);
    await expect(verifySitePackage(await archive([root], blocks.slice(0, -1)), site.root)).rejects.toThrow(/отсутствует/);
    const other = await createSitePackage("Другое", pages);
    await expect(verifySitePackage(site.car, other.root)).rejects.toThrow(/не совпадает/);
    const extraBytes = new TextEncoder().encode("extra");
    const extra = {cid:CID.createV1(raw.code,await sha256.digest(extraBytes)),bytes:extraBytes};
    await expect(verifySitePackage(await archive([root], [...blocks,extra]), site.root)).rejects.toThrow(/лишние/);
    await expect(verifySitePackage(await archive([root], [...blocks,blocks[0]]), site.root)).rejects.toThrow(/набор блоков/);
  });
  it("отклоняет опасные пути, дубли, отсутствующую главную и неправильные CID", async () => {
    await expect(createSitePackage("x", [{path:"../index.html",title:"x",html:"x"}])).rejects.toThrow();
    await expect(createSitePackage("x", [{path:"x.html",title:"x",html:"x"}])).rejects.toThrow(/главная/);
    await expect(createSitePackage("x", [pages[0],pages[0]])).rejects.toThrow();
    expect(() => parseSiteRoot("cidv1-sha256-not-a-real-cid")).toThrow();
    const cid = CID.createV1(raw.code,await sha256.digest(new TextEncoder().encode("x")));
    expect(() => parseSiteRoot(cid.toString())).toThrow(/формат CID/);
  });
  it("собирает диапазон в исходном порядке и отбрасывает подмену, пропуски и дубли",async()=>{
    const site=await createSitePackage("Материалы",pages);
    const reader=await CarReader.fromBytes(site.car);
    const [root]=await reader.getRoots();
    const rows=[];
    for await(const row of reader.blocks())rows.push(row);
    const [head,a,b,c]=rows;
    const ids=[a,b,c].map(row=>row.cid.toString());
    const left=await archive([root],[head,a,c]),right=await archive([root],[head,b]);
    const combined=await mergeSiteSlices([right.slice().buffer,left.slice().buffer],site.root,ids);
    await verifySiteSlice(new Uint8Array(combined),site.root,ids,true);
    const ordered=await CarReader.fromBytes(new Uint8Array(combined));
    const received=[];
    for await(const row of ordered.blocks())received.push(row.cid.toString());
    expect(received).toEqual([site.root,...ids]);
    await expect(verifySiteSlice(left,site.root,[ids[0]],true)).rejects.toThrow();
    await expect(mergeSiteSlices([left.slice().buffer],site.root,ids)).rejects.toThrow();
    await expect(mergeSiteSlices([left.slice().buffer,left.slice().buffer],site.root,ids)).rejects.toThrow();
    const damaged=right.slice();damaged[damaged.length-1]^=1;
    await expect(mergeSiteSlices([left.slice().buffer,damaged.buffer],site.root,ids)).rejects.toThrow();
  });
  it("проверяет схему манифеста даже при правильном хеше", async () => {
    const bytes = cbor.encode({format:"altnet-site",version:1,title:"x",pages:[],hidden:"лишнее"});
    const cid = CID.createV1(cbor.code,await sha256.digest(bytes));
    await expect(verifySitePackage(await archive([cid],[{cid,bytes}]),cid.toString())).rejects.toThrow(/описание сайта/);
  });
  it("открывает текст до вложений и не выдаёт частичный ответ за полную копию", async () => {
    const photo = "data:image/jpeg;base64," + "A".repeat(4096);
    const video = "data:video/webm;base64," + "B".repeat(SITE_CHUNK_BYTES * 2);
    const html = `<h1>Текст</h1><video poster="${photo}" src="${video}"></video><img src='${photo}'>`;
    const material = { path: "index.html", title: "Тест", html };
    const site = await createSitePackage("Галерея", [pages[1], material]);
    const reader = await CarReader.fromBytes(site.car);
    const [root] = await reader.getRoots();
    const all = [];
    for await (const block of reader.blocks()) all.push(block);
    const [head, body, ...rest] = all;
    const first = await archive([root], [head, body]);
    expect(first.length).toBeLessThan(2048);
    await expect(verifySiteSlice(first,site.root,[body.cid.toString()])).resolves.toBeUndefined();
    await expect(verifySiteSlice(first,site.root,[rest[0].cid.toString()])).rejects.toThrow(/вложение/);
    await expect(verifySitePackage(first, site.root)).rejects.toThrow(/отсутствует/);
    expect((await verifySitePackage(site.car, site.root)).pages[1]).toEqual(material);
    const fetch = vi.fn(async (ids: "start" | string[]) => ids === "start" ? first :
      archive([root], [head, ...rest.filter(b => ids.includes(b.cid.toString()))]));
    const view = await openSitePage(site.root, "index.html", fetch);
    expect(view.pages[1].html).toContain("<h1>Текст</h1>");
    expect(view.pages[1].html).not.toContain("base64");
    expect(view.complete).toBe(false);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(await view.loadMedia!([0], () => true)).toEqual([photo]);
    expect(await view.loadMedia!([2], () => true)).toEqual([photo]);
    expect(fetch).toHaveBeenCalledTimes(2);
    await expect(view.loadMedia!([3], () => true)).rejects.toThrow();
    await expect(view.loadMedia!([1], () => false)).rejects.toThrow(/закрыта/);
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(await view.loadMedia!([1], () => true)).toEqual([video]);
    const other = await openSitePage(site.root, "about.html", fetch);
    expect(other.pages[0]).toEqual(pages[1]);
    expect(other.loadMedia).toBeUndefined();
    const corrupted = await openSitePage(site.root, "index.html", async ids => {
      const bytes = await fetch(ids);
      if (ids !== "start") bytes[bytes.length - 1] ^= 1;
      return bytes;
    });
    await expect(corrupted.loadMedia!([0], () => true)).rejects.toThrow(/целостности/);
  });
  it("не меняет текст с зарезервированной строкой и читает старый формат целиком", async () => {
    const page = { ...pages[0], html: "<b>alt-media:0:</b>" };
    const site = await createSitePackage("Тест", [page]);
    const view = await openSitePage(site.root, page.path, async () => site.car);
    expect(view.pages[0]).toEqual(page);
    expect(view.complete).toBe(true);
    expect(view.loadMedia).toBeUndefined();
  });
  it("сверяет CID диапазонов, включая несовпадающие границы base64, и исключает повторное чтение", async () => {
    const data = Uint8Array.from({ length: SITE_CHUNK_BYTES * 5 + 2 }, (_,i) => (i * 13 + Math.floor(i / 16381)) & 255);
    const url = "data:video/webm;base64," + Buffer.from(data).toString("base64");
    const site = await createSitePackage("Кино", [{...pages[0],html:`<video src="${url}"></video>`}]);
    const reader = await CarReader.fromBytes(site.car);
    const blocks: { cid: CID; bytes: Uint8Array }[] = [];
    for await (const block of reader.blocks()) blocks.push(block);
    let corrupt = false;
    const fetch = vi.fn(async (ids: "start" | string[]) => {
      const result = await archive(await reader.getRoots(), blocks.filter((b,i) => !i || (ids==="start" ? i===1 : ids.includes(b.cid.toString()))));
      if (corrupt) result[result.length-1] ^= 1;
      return result;
    });
    const view = await openSitePage(site.root, "index.html", fetch);
    let active = true;
    const file = (await view.loadMedia!.video!(0,()=>active))!;
    expect(file.size).toBe(data.length);
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(fetch.mock.calls[1][0]).toHaveLength(2);
    const boundary = SITE_CHUNK_BYTES * 3 / 4;
    for (const [a,b] of [[0,5],[boundary-21,boundary+5],[data.length-9,data.length],[boundary-19,boundary+1]]) {
      expect(await file.read(a,b)).toEqual(data.slice(a,b));
    }
    expect(fetch).toHaveBeenCalledTimes(3);
    await expect(file.read(-1,4)).rejects.toThrow();
    await expect(file.read(1,data.length+1)).rejects.toThrow();
    corrupt=true;
    await expect(file.read(boundary*3,boundary*3+80)).rejects.toThrow(/целостности/);
    corrupt=false;
    expect(await file.read(boundary*3,boundary*3+80)).toEqual(data.slice(boundary*3,boundary*3+80));
    // Соседние блоки при просмотре, но без новой передачи по попаданию в кэш.
    file.planRead!(Number.MAX_SAFE_INTEGER);
    const before=fetch.mock.calls.length;
    expect(await file.read(0,8)).toEqual(data.slice(0,8));
    expect(fetch).toHaveBeenCalledTimes(before);
    const where=boundary*4;
    expect(await file.read(where,where+20)).toEqual(data.slice(where,where+20));
    const requested=fetch.mock.calls.at(-1)![0];
    expect(Array.isArray(requested) && requested.length).toBe(2);
    expect(await file.read(boundary*5,boundary*5+2)).toEqual(data.slice(boundary*5,boundary*5+2));
    expect(fetch).toHaveBeenCalledTimes(before+1);
    file.planRead!(0);
    expect(await file.read(boundary*2,boundary*2+8)).toEqual(data.slice(boundary*2,boundary*2+8));
    expect(fetch.mock.calls.at(-1)![0]).toHaveLength(1);
    active=false;
    await expect(file.read(0,8)).rejects.toThrow(/закрыта/);
  });
  it("выносит фото, постер и ролик из настоящего экспорта конструктора", async () => {
    const photo = "data:image/jpeg;base64," + "A".repeat(8192);
    const video = "data:video/webm;base64," + "C".repeat(65536);
    const doc = adaptFromSiteBuilderDoc({title:"Тест",blocks:[
      {id:"title",type:"p",text:"Текст до загрузки"},
      {id:"cover",type:"image",src:photo,alt:"Обложка"},
      {id:"clip",type:"video",src:video,poster:photo,controls:true},
    ]});
    const html = await (await exportSingleHtml(doc,{bundleAssets:true,restrictExternalMedia:true,deterministic:true})).text();
    const site = await createSitePackage("Тест", [{...pages[0],html}]);
    const reader = await CarReader.fromBytes(site.car);
    const blocks: { cid: CID; bytes: Uint8Array }[] = [];
    for await (const block of reader.blocks()) blocks.push(block);
    const view = await openSitePage(site.root, "index.html", async ids => {
      return archive(await reader.getRoots(), blocks.filter((block,i) => i===0 || (ids==="start" ? i===1 : ids.includes(block.cid.toString()))));
    });
    expect(view.assetCount).toBe(3);
    expect(view.pages[0].html).toContain("Текст до загрузки");
    expect(view.pages[0].html).not.toContain(photo);
    expect(view.pages[0].html).not.toContain(video);
    expect((await view.loadMedia!([0,1,2],()=>true)).sort()).toEqual([photo,photo,video].sort());
    expect((await verifySitePackage(site.car,site.root)).pages[0].html).toBe(html);
  });
  it("сохраняет CID при повторной сборке неизменённой страницы в другое время", async () => {
    vi.useFakeTimers();
    try {
      const model = adaptFromSiteBuilderDoc({title:"Тест",blocks:[{id:"p",type:"p",text:"Без изменений"}]});
      vi.setSystemTime(new Date("2025-01-01T00:00:00Z"));
      const html1 = await (await exportSingleHtml(model,{bundleAssets:false,deterministic:true})).text();
      vi.setSystemTime(new Date("2026-11-24T00:00:00Z"));
      const html2 = await (await exportSingleHtml(model,{bundleAssets:false,deterministic:true})).text();
      expect(html2).toBe(html1);
      expect((await createSitePackage("Тест",[{path:"index.html",title:"Тест",html:html1}])).root)
        .toBe((await createSitePackage("Тест",[{path:"index.html",title:"Тест",html:html2}])).root);
    } finally { vi.useRealTimers(); }
  });
  it("отклоняет архив с чрезмерным числом блоков без построения полного индекса", async () => {
    const site = await createSitePackage("Проверка", [pages[0]]);
    const reader = await CarReader.fromBytes(site.car);
    const root = (await reader.getRoots())[0];
    const blocks = [];
    for await (const block of reader.blocks()) blocks.push(block);
    for (let i=0;i<1030;i++) {
      const bytes = new TextEncoder().encode("лишний блок " + i);
      blocks.push({cid:CID.createV1(raw.code,await sha256.digest(bytes)),bytes});
    }
    await expect(verifySitePackage(await archive([root],blocks),site.root)).rejects.toThrow(/набор блоков/);
  });
});
