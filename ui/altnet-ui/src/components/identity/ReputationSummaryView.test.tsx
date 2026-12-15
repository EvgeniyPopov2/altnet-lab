import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import ReputationSummaryView from "./ReputationSummaryView";
import type { ReputationSummary } from "../../core/identity/reputationSummary";

describe("Пояснение оценок контактов", () => {
  it("показывает источники, конфликты и ограничение уникальности", () => {
    const summary: ReputationSummary = {
      kind: "person", id: "c".repeat(64),
      votes: [{ issuer: "a".repeat(64), mark: "trusted" }],
      counts: { trusted: 1, caution: 0, blocked: 0 },
      conflictingIssuers: ["b".repeat(64)], rejectedDocuments: 2,
    };
    const html = renderToStaticMarkup(<ReputationSummaryView summary={summary}
      contactNames={{ ["a".repeat(64)]: "Луна", ["b".repeat(64)]: "Маяк" }}/>);
    expect(html).toContain("Луна");
    expect(html).toContain("Маяк");
    expect(html).toContain("Противоречивые оценки исключены");
    expect(html).toContain("могут принадлежать одному человеку");
    expect(html).toContain("могут отставать");
    expect(html).toContain("не прошло проверку");
  });
});
