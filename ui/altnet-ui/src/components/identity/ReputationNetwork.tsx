import { useEffect, useState } from "react";
import { accountService, type AccountSnapshot } from "../../core/identity/accountService";
import type { PrivacyProfile } from "../../core/policy/types";
import type { ReputationKind } from "../../core/identity/reputation";
import type { ReputationSummary } from "../../core/identity/reputationSummary";
import ReputationSummaryView from "./ReputationSummaryView";

type Props = { profile:PrivacyProfile; account:AccountSnapshot };
export default function ReputationNetwork({profile,account}:Props) {
  const [kind,setKind]=useState<ReputationKind>("person");
  const [contact,setContact]=useState("");
  const [cid,setCid]=useState("");
  const [target,setTarget]=useState<{kind:ReputationKind;id:string}>();
  const [result,setResult]=useState<ReputationSummary>();
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const persona=account.profiles?.[profile];
  const names=Object.fromEntries((persona?.contacts ?? []).map(item=>[item.id,item.displayName]));
  const revision=account.accountRevision;
  useEffect(()=>{
    if(!target || account.status!=="unlocked") {setResult(undefined);setBusy(false);return;}
    let active=true;
    setResult(undefined);setError("");setBusy(true);
    accountService.getReputationSummary(profile,target.kind,target.id).then(value=>{
      if(active)setResult(value);
    },failure=>{
      if(active)setError(failure instanceof Error ? failure.message : "Не удалось проверить оценки.");
    }).finally(()=>{if(active)setBusy(false);});
    return ()=>{active=false;};
  },[profile,target,revision,account.status]);
  function show() {
    setError("");
    const id=kind==="person" ? contact : cid.trim();
    if(!id) {setError(kind==="person" ? "Выберите контакт." : "Укажите CID материала.");return;}
    setTarget({kind,id});
  }
  async function remove(id:string) {
    setError("");setBusy(true);
    try {await accountService.removeReceivedReputation(profile,id);}
    catch(failure){setError(failure instanceof Error ? failure.message : "Не удалось удалить оценку.");}
    finally {setBusy(false);}
  }
  return <section data-reputation-network className="rep-exchange" aria-labelledby="rep-network-title">
    <h2 tabIndex={-1} id="rep-network-title">Оценки контактов</h2>
    <p>Оценки приходят от проверенных контактов. Перед подсчётом подписи сверяются с их сохранёнными карточками.</p>
    {account.reputationDeliveryError && profile==="fast" && <p role="alert" className="rep-error">{account.reputationDeliveryError}</p>}
    <label>Объект
      <select data-reputation-subject value={kind} onChange={event=>{setKind(event.target.value as ReputationKind);setTarget(undefined);}}>
        <option value="person">Контакт</option><option value="content">Материал IPFS</option>
      </select>
    </label>
    {kind==="person" ? <label>Контакт
      <select data-reputation-target-contact value={contact} onChange={event=>{setTarget(undefined);setError("");setContact(event.target.value);}}>
        <option value="">Выберите контакт</option>
        {persona && <option value={persona.id}>Моя карточка · {persona.displayName}</option>}
        {(persona?.contacts ?? []).map(item=><option key={item.id} value={item.id}>{item.displayName} · {item.callsign}</option>)}
      </select>
    </label> : <label>CID материала
      <input data-reputation-target-cid value={cid} onChange={event=>{setTarget(undefined);setError("");setCid(event.target.value);}} placeholder="bafy…" autoComplete="off" spellCheck={false}/>
    </label>}
    <button data-reputation-summary type="button" className="rep-save" disabled={busy} onClick={show}>Показать оценки контактов</button>
    {error && <p role="alert" className="rep-error">{error}</p>}
    {busy && <p role="status">Проверяем подписи…</p>}
    {result && <ReputationSummaryView summary={result} contactNames={names}/>}
    <details>
      <summary data-reputation-received-count>Полученные документы · {account.receivedReputationCount?.[profile] ?? 0}</summary>
      <p>Старый документ можно удалить. События подписанной истории сохраняются, чтобы повтор старой оценки не отменил отзыв.</p>
      {(account.receivedReputation?.[profile] ?? []).map(row=><div className="rep-received" key={row.id}>
        <span>{names[row.sender] || row.sender.slice(0,12)+"…"} · <code>{row.id.slice(0,12)}…</code></span>
        {row.history ? <small>История защищена от повтора</small> : <button type="button" disabled={busy} onClick={()=>void remove(row.id)} aria-label={"Удалить полученную оценку "+row.id.slice(0,12)}>Удалить</button>}
      </div>)}
    </details>
  </section>;
}
