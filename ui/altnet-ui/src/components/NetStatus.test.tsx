import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import NetStatus from "./NetStatus";

describe("состояние сети до подключения транспорта", () => {
  it.each(["anon", "fast"] as const)("не выдаёт неподтверждённую сеть за работающую: %s", (profile) => {
    const html = renderToStaticMarkup(<NetStatus profile={profile} />);
    expect(html).toContain("Состояние соединения неизвестно");
    expect(html).not.toContain("Приём через Tor включён");
    expect(html).not.toContain("<button");
    expect(html).toContain("Правила профиля");
    expect(html).not.toContain("Hot-failover: готов");
  });
});
