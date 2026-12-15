import {describe,expect,it} from "vitest";
import {inspectStoredIntroForNativeQa} from "../../../../../browser/tor-browser/native/AccountStoredIntroVerifier.experimental";

describe("Неподключённая проверка секретного intro",()=>{
  it("не раскрывает байты повреждённого секретного blob в ошибке",async()=>{
    const marker="SYNTHETIC_CLIENTAUTH_SECRET_FOR_TEST";
    const record={revision:1,vault:"a.b.c.d.e",book:"f.g.h.i.j"};
    let leaked="";
    try {await inspectStoredIntroForNativeQa(record,"synthetic-password",new TextEncoder().encode(marker),
      "a".repeat(64),"b".repeat(64),1800000000,new AbortController().signal);}
    catch(error){leaked=String(error);}
    expect(leaked).not.toBe("");
    expect(leaked).not.toContain(marker.slice(0,8));
  });
});
