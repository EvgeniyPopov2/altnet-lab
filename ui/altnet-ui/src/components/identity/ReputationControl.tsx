import { useState, useSyncExternalStore } from "react";
import { accountService } from "../../core/identity/accountService";
import type { PrivacyProfile } from "../../core/policy/types";
import type { ReputationKind, ReputationMark } from "../../core/identity/reputation";

export default function ReputationControl({profile, kind, id, label}: {
  profile: PrivacyProfile; kind: ReputationKind; id: string; label: string;
}) {
  const account = useSyncExternalStore(accountService.subscribe,accountService.getSnapshot,accountService.getSnapshot);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  if (account.status !== "unlocked") return null;
  const current = account.reputation?.[profile].find(row => row.kind === kind && row.id === id);
  async function change(value: string) {
    setBusy(true); setError("");
    try { await accountService.setReputation(profile,kind,id,value ? value as ReputationMark : null,label); }
    catch (e) { setError(e instanceof Error ? e.message : "Не удалось сохранить отметку."); }
    finally { setBusy(false); }
  }
  return <div className="rep-inline" data-reputation-control={kind}>
    <label>Личная отметка
      <select value={current?.mark ?? ""} disabled={busy} onChange={e => void change(e.target.value)}>
        <option value="">Нет отметки</option><option value="trusted">Доверяю</option>
        <option value="caution">Осторожно</option><option value="blocked">Избегать</option>
      </select>
    </label>
    {error && <span role="alert">{error}</span>}
  </div>;
}
