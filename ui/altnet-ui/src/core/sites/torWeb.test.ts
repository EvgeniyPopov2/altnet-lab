import {describe,it,expect} from "vitest";
import {publicWebsite,torWeb,translateArticle} from "./torWeb";

describe("Подтверждение веб-перехода",()=>{
  it("принимает публичный HTTPS и сохраняет адрес целиком только для перехода",()=>{
    expect(publicWebsite("https://example.org/a?q=s#x").href).toBe("https://example.org/a?q=s#x");
    expect(publicWebsite("https://пример.рф/новости").hostname).toBe("xn--e1afmkfd.xn--p1ai");
  });
  it("отказывает для внутренних имён, числовых адресов, логинов, других схем и портов",()=>{
    for(const input of ["file:///tmp/x","http://example.org","https://user@site.org/","https://example.org:9050/",
      "https://127.0.0.1/","https://[::1]/","https://0177.1/","https://2130706433/","https://localhost/",
      "https://a.onion/","https://a.local/","https://server.home/","https://server.alt/","https://example.com\\@server.org",
      "https://example.org.\n","https://a.b/","https://server.lan/"])expect(()=>publicWebsite(input)).toThrow();
  });
  it("не даёт веб-версии обходить нативный маршрут",async()=>{
    await expect(torWeb("start","https://example.org/")).rejects.toThrow();
  });
  it("ограничивает объём до инициализации движка",async()=>{
    const signal=new AbortController().signal;
    expect(await translateArticle(["123","https://example.org","Привет"],"ru",signal)).toBe("");
    for(const rows of [Array(601).fill("a"),Array(41).fill("a".repeat(1200)),["a".repeat(1201)]]){
      await expect(translateArticle(rows,"ru",signal)).rejects.toThrow();
    }
  });
});
