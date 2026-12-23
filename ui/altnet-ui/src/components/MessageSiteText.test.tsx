import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import {SiteLinkContext} from "./siteLinkContext";
import MessageSiteText from "./MessageSiteText";

const root = "bafyreigtyjaoj5k2suhsp5ntybwqu6m7ljsn2dawfsvnctymnj4p3muv3i";
const render = (text: string) => renderToStaticMarkup(<MessageSiteText text={text} onOpenSite={() => {}} />);

describe("Внутренние ссылки в сообщениях", () => {
  it("оставляет исходный текст, переносы и пунктуацию и выделяет только сайты Alt/IPFS", () => {
    const text = `«alt://site/atlas/index.html#top», на второй строке\n(ipfs://${root}/about.html). Ещё alt://site/atlas!`;
    const html = render(text);
    expect(html.match(/<button type="button"/g)).toHaveLength(3);
    expect(html).toContain("alt://site/atlas/index.html#top</button>");
    expect(html).toContain(`ipfs://${root}/about.html</button>).`);
    expect(html).toContain('title="Открыть в браузере AltNet · alt://site/atlas#top"');
    expect(html.replace(/<\/?button\b[^>]*>/g, "")).toBe(renderToStaticMarkup(<>{text}</>));
    expect(html).not.toContain("href=");
  });

  it("открывает одноразовое приглашение внутри клиента и скрывает его содержимое в тексте кнопки",()=>{
    const link="alt://join/v1/"+"A".repeat(160);
    expect(render(link)).toContain("Открыть приглашение в AltNet</button>");
    expect(render(link)).not.toContain(link);
    expect(render(link.slice(0,-1))).not.toContain("<button");
  });

  it("не выделяет внешние, вложенные или неполные адреса", () => {
    const text = [
      "alt://home", "alt://site/atlas?x=1", "https://outside.invalid/?next=alt://site/atlas",
      "salt://site/atlas", "site/atlas", "https://outside.invalid/ipfs://" + root,
      "ipfs://unknown", "ipfs://" + root + "/pages/..", "ipfs://" + root + "/module.js",
      "alt://site/atlas/more.html/invalid", "alt://site/a#fragment%20bad",
    ].join("\n");
    expect(render(text)).toBe(renderToStaticMarkup(<>{text}</>));
  });

  it("подключает почту и чаты только к проверяемым адресам без автоперехода",()=>{
    const html=renderToStaticMarkup(<SiteLinkContext.Provider value={()=>{throw Error();}}>
      <MessageSiteText text={"ipld://"+root+" alt://site/test http://example.invalid javascript:bad"}/>
    </SiteLinkContext.Provider>);
    expect(html.match(/<button/g)).toHaveLength(2);
    expect(html).toContain("ipfs://"+root);
    expect(html).not.toContain("href=");
  });

  it("сохраняет обычный текст в экранах без обработчика открытия", () => {
    const text = "alt://site/atlas\n<тег>";
    expect(renderToStaticMarkup(<MessageSiteText text={text} />)).toBe(renderToStaticMarkup(<>{text}</>));
  });
});
