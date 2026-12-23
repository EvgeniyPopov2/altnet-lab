import { useMailboxStatus } from "./identity/useMailboxStatus";
const phases: Record<string,string>={
  starting:"Подключаемся к Tor…",listening:"Приём через Tor включён.",retry:"Повторяем подключение к Tor.",
  bridge:"Идёт проверка моста Tor…",policy:"Ожидаем рабочий мост Tor.",idle:"Нет активных маршрутов приёма Tor.",
};
import type { PrivacyProfile } from "../core/policy/types";
import { Network } from "lucide-react";

export default function NetStatus({ profile, available, panic, onChangeProfile }: {
  available?:boolean; panic?:boolean; profile: PrivacyProfile; onChangeProfile?: (p: PrivacyProfile) => void;
}) {
  const anon = profile === "anon";
  const {status,refresh,supported}=useMailboxStatus(!!available&&anon&&!panic);
  const known=status && Object.hasOwn(phases,status.phase);
  const report=panic?"Сетевые действия приостановлены в режиме паники.":
    !available?"Профиль закрыт. Состояние соединения неизвестно.":
    !anon?"Качество маршрута Yggdrasil проверяется в «Эфире» перед звонком.":
    !supported?"Состояние приёма Tor доступно в приложении AltNet.":
    known?phases[status.phase]:"Нет подтверждённых сведений о приёме Tor.";
  const rules = [
    ["Транспорт", anon ? "Tor" : "Yggdrasil"],
    ["Смена профиля", "Вручную"], ["Метрики", "Только локально"],
  ];
  return <div className="an-net">
    <header><Network size={20}/><h2>Состояние сети</h2></header>
    {onChangeProfile&&<div className="an-filters" role="group" aria-label="Профиль связи">
      <button type="button" onClick={() => onChangeProfile?.("anon")} aria-pressed={anon}>Анонимный</button>
      <button type="button" onClick={() => onChangeProfile?.("fast")} aria-pressed={!anon}>Приватный быстрый</button>
    </div>}
    <p className="an-network-note" role="status">{report}</p>
    {supported&&<button type="button" className="an-text-action" onClick={refresh}>Проверить приём</button>}
    <details><summary>Правила профиля</summary><dl>{rules.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>
      <p>Состояние приёма не подтверждает доставку сообщения или соединение с собеседником.</p>
    </details>
  </div>;
}
