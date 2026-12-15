import type { PrivacyProfile } from "../core/policy/types";
import { Network } from "lucide-react";

export default function NetStatus({ profile, onChangeProfile }: {
  profile: PrivacyProfile; onChangeProfile?: (p: PrivacyProfile) => void;
}) {
  const anon = profile === "anon";
  const rules = [
    ["Транспорт", anon ? "Tor" : "Yggdrasil"],
    ["Публичный DHT", anon ? "Отключён" : "Отключён или локальный"],
    ["mDNS", anon ? "Отключён" : "В LAN или mesh"],
    ["Ретрансляторы", anon ? "Свои доверенные" : "Свои внутри оверлея"],
    ["Содержимое", "Сквозное шифрование"], ["Метрики", "Только локально"],
  ];
  return <div className="an-net">
    <header><Network size={20}/><h2>Состояние сети</h2></header>
    <div className="an-filters" role="group" aria-label="Профиль связи">
      <button type="button" onClick={() => onChangeProfile?.("anon")} aria-pressed={anon}>Анонимный</button>
      <button type="button" onClick={() => onChangeProfile?.("fast")} aria-pressed={!anon}>Приватный быстрый</button>
    </div>
    <p className="an-network-note" role="status">Сеть ещё не подключена. Маршрут и шифрование не подтверждены. Измерения недоступны.</p>
    <ul className="an-network-paths"><li>Путь: не подтверждён</li><li>Резервный маршрут: не проверен</li></ul>
    <details><summary>Запланированные правила профиля</summary><dl>{rules.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl></details>
  </div>;
}
