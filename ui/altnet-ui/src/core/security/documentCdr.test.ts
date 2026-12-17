import { afterEach, describe, expect, it, vi } from "vitest";
import { createHash, webcrypto } from "node:crypto";
import { attachmentAccept, prepareAttachment } from "./cdr";
import { fileToCid } from "../content/cid";
import { putFile } from "../content/blobStore";

const state = vi.hoisted(() => ({session: new AbortController()}));
vi.mock("../identity/accountService", () => ({
  accountService: {uploadSignal: () => state.session.signal},
}));

function native(result: unknown) {
  const batch = vi.fn(async () => [result]);
  vi.stubGlobal("window", {
    location: {protocol: "resource:", hostname: "altnet-workspace"},
    altNetRecords: {linuxSites: true, batch},
  });
  return batch;
}

const input = () => new File(["private"], "private.docx", {
  type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
});

describe("Карантин документов", () => {
  afterEach(() => {vi.unstubAllGlobals();state.session = new AbortController();});

  it("выход из профиля отзывает до вычисления CID даже готовую копию", async () => {
    native(new TextEncoder().encode("%PDF-1.4").buffer);
    const {file} = await prepareAttachment(input());
    state.session.abort();
    await expect(fileToCid(file)).rejects.toThrow("очистите");
    expect(() => putFile("id",file)).toThrow("очистите");
    await expect(prepareAttachment(input())).rejects.toMatchObject({code:"SCAN_UNAVAILABLE"});
  });

  it("доверяет только результату установленного обработчика, даёт нейтральное имя и CID копии", async () => {
    vi.stubGlobal("crypto", webcrypto);
    const original = input();
    const converted = "%PDF-1.4\nconverted";
    const batch = native(new TextEncoder().encode(converted).buffer);
    expect(attachmentAccept()).toContain(".docx");
    const {file} = await prepareAttachment(original);
    expect(batch).toHaveBeenCalledWith("document-cdr", [{op:"sanitize", key:"docx", value:await original.arrayBuffer()}]);
    expect(file.name).toBe("document.pdf");
    expect(file.type).toBe("application/pdf");
    expect(file.lastModified).toBe(0);
    expect(await fileToCid(file)).toBe("cidv1-sha256-"+createHash("sha256").update(converted).digest("hex"));
    await expect(fileToCid(original)).rejects.toThrow("очистите");
    expect(() => putFile("id",original)).toThrow("очистите");
    await expect(fileToCid(new File([file],file.name))).rejects.toThrow("очистите");
  });

  it("нет обхода через обычную веб-страницу", async () => {
    const batch = native(null);
    vi.stubGlobal("window", {location: {protocol:"https:",hostname:"altnet-workspace"}, altNetRecords:{linuxSites:true,batch}});
    expect(attachmentAccept()).not.toContain(".zip");
    await expect(prepareAttachment(input())).rejects.toMatchObject({code:"SCAN_UNAVAILABLE"});
    expect(batch).not.toHaveBeenCalled();
  });

  it("не передаёт неизвестный тип, подмену расширения или слишком большой файл", async () => {
    const batch=native(null);
    for (const raw of [new File(["x"],"archive.exe",{type:"application/zip"}),
      new File(["x"],"report.pdf",{type:"text/plain"}), new File(["x"],"x.docm",{type:input().type}),
      new File([new Uint8Array(10*1024*1024+1)],"a.txt",{type:"text/plain"})]) {
      await expect(prepareAttachment(raw)).rejects.toThrow();
    }
    expect(batch).not.toHaveBeenCalled();
  });

  it("отклоняет любой сбой сканера и неверный контейнер", async () => {
    for (const response of ["unavailable","blocked",undefined,new ArrayBuffer(0),new ArrayBuffer(60)]) {
      native(response);
      await expect(prepareAttachment(input())).rejects.toThrow();
    }
    native(null).mockRejectedValueOnce(new Error("locked"));
    await expect(prepareAttachment(input())).rejects.toMatchObject({code:"SCAN_UNAVAILABLE"});
  });
});
