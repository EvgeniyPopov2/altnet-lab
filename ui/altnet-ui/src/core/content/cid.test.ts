import { afterEach, describe, expect, it, vi } from "vitest";
import { createHash, webcrypto } from "node:crypto";
import { fileToCid, shortCid } from "./cid";

import {cdrSanitizeUpload} from "../security/cdr";
const png=()=>new Blob([Uint8Array.from(atob("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="),x=>x.charCodeAt(0))],{type:"image/png"});

async function clean(){
  vi.stubGlobal("createImageBitmap",async()=>({width:1,height:1,close(){}}));
  vi.stubGlobal("document",{createElement:()=>({
    getContext:()=>({drawImage(){}}),toBlob:(done:(p:Blob)=>void)=>done(png())
  })});
  return (await cdrSanitizeUpload(png())).file;
}

describe("временный идентификатор содержимого", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("вычисляет известный SHA-256 для содержимого файла", async () => {
    vi.stubGlobal("crypto", webcrypto);
    expect(await fileToCid(await clean())).toBe(
      "cidv1-sha256-"+createHash("sha256").update(new Uint8Array(await png().arrayBuffer())).digest("hex"),
    );
  });

  it("не вычисляет CID исходного файла даже с правильной сигнатурой",async()=>{
    await expect(fileToCid(png())).rejects.toThrow("очистите");
  });

  it("даёт одинаковый результат для одинакового содержимого", async () => {
    vi.stubGlobal("crypto", webcrypto);
    const first = await fileToCid(await clean());
    const second = await fileToCid(await clean());
    expect(first).toBe(second);
  });

  it("отказывает в добавлении файла, если хеширование недоступно", async () => {
    vi.stubGlobal("crypto", undefined);
    await expect(fileToCid(await clean())).rejects.toThrow("Хеширование недоступно");
  });

  it("сокращает длинный идентификатор для отображения", () => {
    expect(shortCid("cidv1-sha256-abcdefghijklmnopqrstuvwxyz")).toBe("cidv1-sha256-a…uvwxyz");
  });
});
