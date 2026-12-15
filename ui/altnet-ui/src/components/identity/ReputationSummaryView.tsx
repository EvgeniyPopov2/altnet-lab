import type { ReputationSummary } from "../../core/identity/reputationSummary";
import "./reputationSummary.css";

type Props = {
  summary: ReputationSummary;
  contactNames: Readonly<Record<string, string>>;
};

const labels = {
  trusted: "Доверяют",
  caution: "Осторожно",
  blocked: "Избегают",
} as const;

/** Callers supply only a freshly verified summary for the current profile. */
export default function ReputationSummaryView({ summary, contactNames }: Props) {
  const author = (id: string) => contactNames[id] || id.slice(0, 12) + "…";
  return <section className="rep-summary" aria-label="Оценки подтверждённых контактов">
    <h3>Оценки контактов</h3>
    <p>Учтены только ваши подтверждённые контакты текущего профиля. Несколько карточек могут принадлежать одному человеку.</p>
    <p>Проверка использует сохранённые карточки контактов. Они могут отставать от изменений в сети.</p>
    <dl className="rep-summary-counts">
      {(["trusted", "caution", "blocked"] as const).map(mark => <div key={mark} data-reputation-count={mark}>
        <dt>{labels[mark]}</dt><dd>{summary.counts[mark]}</dd>
      </div>)}
    </dl>
    {summary.votes.length > 0 && <ul aria-label="Авторы учтённых оценок">
      {summary.votes.map(vote => <li key={vote.issuer}>
        <span>{author(vote.issuer)}</span><span>{labels[vote.mark]}</span>
      </li>)}
    </ul>}
    {summary.conflictingIssuers.length > 0 && <p data-reputation-conflicts className="rep-summary-conflict" role="status">
      Противоречивые оценки исключены из подсчёта: {summary.conflictingIssuers.map(author).join(", ")}.
    </p>}
    {summary.rejectedDocuments > 0 && <p>Документов не прошло проверку или получено от неизвестного автора: {summary.rejectedDocuments}.</p>}
  </section>;
}
