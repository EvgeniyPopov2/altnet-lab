import { afterEach, describe, expect, it, vi } from "vitest";
import { cdrSanitizeUpload } from "./cdr";

const png=()=>new Blob([Uint8Array.from(atob("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="),x=>x.charCodeAt(0))],{type:"image/png"});
describe("проверка вложений", () => {
  afterEach(() => vi.unstubAllGlobals());

  it.each([
    ["опасный.svg", "image/svg+xml"],
    ["документ.pdf", "application/pdf"],
    ["архив.zip", "application/zip"],
    ["файл.exe", "application/octet-stream"],
    ["без-типа", ""],
    ["страница.html", "text/html"],
  ])("не пропускает неподдерживаемое вложение %s", async (name, type) => {
    const file = new File(["данные"], name, { type });
    await expect(cdrSanitizeUpload(file)).rejects.toMatchObject({ code: "UNSUPPORTED_TYPE" });
  });

  it("блокирует несовпадение сигнатуры и MIME до декодирования", async () => {
    const decode=vi.fn();
    vi.stubGlobal("createImageBitmap",decode);
    await expect(cdrSanitizeUpload(new Blob([png()],{type:"image/jpeg"}))).rejects.toMatchObject({code:"DECODE_FAILED"});
    expect(decode).not.toHaveBeenCalled();
  });

  it("отклоняет файл больше установленного ограничения", async () => {
    const file = new File(["12345"], "фото.png", { type: "image/png" });
    await expect(cdrSanitizeUpload(file, 4)).rejects.toMatchObject({ code: "TOO_LARGE" });
  });

  it("отклоняет изображение, которое не удалось декодировать", async () => {
    vi.stubGlobal("createImageBitmap", vi.fn().mockRejectedValue(new Error("ошибка декодирования")));
    const file = png();
    await expect(cdrSanitizeUpload(file)).rejects.toMatchObject({ code: "DECODE_FAILED" });
  });

  it("не возвращает исходное изображение при ошибке перекодирования", async () => {
    vi.stubGlobal("createImageBitmap", vi.fn().mockResolvedValue({ width: 1, height: 1, close:vi.fn() }));
    vi.stubGlobal("document", { createElement: () => ({ getContext: () => null }) });
    const file = png();
    await expect(cdrSanitizeUpload(file)).rejects.toMatchObject({ code: "ENCODE_FAILED" });
  });
});
