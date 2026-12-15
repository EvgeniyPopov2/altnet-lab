import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AttachmentCard, ConversationText, ReplyExcerpt } from "./MessageParts";
import { messageParagraphs, quoteIntoDraft } from "./quoteText";

describe("Оформление переписки", () => {
  it("сохраняет абзацы, пустые строки и границы цитат", () => {
    expect(messageParagraphs("Проверка > 2\r\n> один\r>\n> два\n>literal")).toEqual([
      { quote: false, lines: ["Проверка > 2"] },
      { quote: true, lines: ["один", "", "два"] },
      { quote: false, lines: [">literal"] },
    ]);
  });

  it("дописывает в существующий черновик каждую строку выбранного сообщения", () => {
    expect(quoteIntoDraft("Текст\n", "один\r\n\r\nдва")).toBe("Текст\n> один\n> \n> два\n");
    expect(quoteIntoDraft("Текст", "  ")).toBe("Текст");
  });

  it("сохраняет действие AltNet и экранирует HTML внутри цитаты", () => {
    const html = renderToStaticMarkup(
      <ConversationText text={"> alt://site/atlas <i>текст</i>\nОстальное"} onOpenSite={() => {}}/>
    );
    expect(html).toMatch(/<blockquote[^>]*>[\s\S]*alt:\/\/site\/atlas<\/button>/);
    expect(html).toContain("&lt;i&gt;текст&lt;/i&gt;");
    expect(html).toContain("</blockquote><p>Остальное</p>");
  });

  it("предлагает переход только для доступного исходного сообщения", () => {
    expect(renderToStaticMarkup(<ReplyExcerpt author="Ира" text="Схема" onJump={() => {}}/>))
      .toContain("Перейти к исходному сообщению");
    expect(renderToStaticMarkup(<ReplyExcerpt text="Исходное сообщение недоступно"/>))
      .not.toContain("<button");
  });

  it("показывает метаданные файла при отсутствии байтов в локальном кэше", () => {
    const file = { name: "Карта.pdf", mime: "application/pdf", size: 2048, cid: "неизвестный" };
    const html = renderToStaticMarkup(<AttachmentCard attachment={file}/>);
    expect(html).toContain("Карта.pdf");
    expect(html).toContain("PDF · 2 КБ · Нет локальной копии");
    expect(html).not.toMatch(/<a\s|<img\s/);
  });
});
