import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { BookmarkCheck, FileText, LockKeyhole, Plus, ScanLine, UserRound, UsersRound } from "lucide-react";
import { accountService, type AccountSnapshot } from "../core/identity/accountService";
import type { PrivacyProfile } from "../core/policy/types";
import type { ReputationEntry, ReputationMark } from "../core/identity/reputation";
import ReputationNetwork from "../components/identity/ReputationNetwork";
import ReputationSend from "../components/identity/ReputationSend";
import ReputationMailbox from "../components/identity/ReputationMailbox";
import { DeviceExchange } from "../components/identity/TorDeviceSync";
import { useMailboxStatus } from "../components/identity/useMailboxStatus";
import PersonalRatings from "../components/identity/PersonalRatings";
import { marks } from "../components/identity/reputationLabels";
import "./reputation.css";

export default function Reputation({profile}: {profile: PrivacyProfile}) {
  const account = useSyncExternalStore(accountService.subscribe, accountService.getSnapshot, accountService.getSnapshot);
  return <Ratings key={profile+":"+account.status+":"+account.profiles?.[profile]?.id} account={account} profile={profile}/>;
}

function Ratings({profile,account}:{profile:PrivacyProfile;account:AccountSnapshot}) {
  const [editing,setEditing]=useState<ReputationEntry>();
  const form=useRef<HTMLElement>(null);
  const personal=useRef<HTMLDivElement>(null);
  const sharingPanel=useRef<HTMLElement>(null);
  const [kind, setKind] = useState<"person"|"content">("person");
  const [contact, setContact] = useState("");
  const [cid, setCid] = useState("");
  const [label, setLabel] = useState("");
  const [mark, setMark] = useState<ReputationMark>("trusted");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [share, setShare] = useState<typeof entries[number] | null>(null);
  const [exported, setExported] = useState("");
  const [incoming, setIncoming] = useState("");
  const [checked, setChecked] = useState<Awaited<ReturnType<typeof accountService.inspectSharedReputation>> | null>(null);
  const [exchangeError, setExchangeError] = useState("");
  const [inspectError, setInspectError] = useState("");
  const [copied, setCopied] = useState(false);
  const persona = account.profiles?.[profile];
  const monitor=useMailboxStatus(profile==="anon" && account.status==="unlocked" && !!persona,account.accountRevision);
  const entries = account.reputation?.[profile] ?? [];
  const currentEntry = share && entries.find(e=>e.kind===share.kind && e.id===share.id);
  const sharing = currentEntry ?? share;
  const selected = persona?.contacts.find(item => item.id === contact);
  const identity = account.status === "unlocked" ? profile + ":" + persona?.id : account.status;
  const scope = useRef({identity, generation:0});
  const sameIdentity = scope.current.identity === identity;
  if (!sameIdentity) scope.current = {identity, generation:scope.current.generation+1};

  useEffect(() => {
    setShare(null); setExported(""); setIncoming(""); setChecked(null); setExchangeError(""); setInspectError(""); setCopied(false); setBusy(false);
  }, [identity]);

  // A background merge can replace the selected opinion or revoke its author.
  useEffect(()=>{
    setChecked(null);setExported("");setCopied(false);
  },[account.accountRevision]);

  function edit(entry?:ReputationEntry) {
    setEditing(entry);setError("");setNotice("");
    setKind(entry?.kind ?? "person");setContact(entry?.kind==="person"?entry.id:"");
    setCid(entry?.kind==="content"?entry.id:"");setLabel(entry?.label ?? "");setMark(entry?.mark ?? "trusted");
    if(entry)focusForm();
  }
  function focusForm(){
    form.current?.scrollIntoView({block:"start"});
    form.current?.querySelector<HTMLElement>("#rep-add")?.focus({preventScroll:true});
  }
  useEffect(()=>{
    if(share)sharingPanel.current?.scrollIntoView({block:"start"});
  },[share]);
  async function save() {
    setError(""); setNotice(""); setBusy(true);
    try {
      if (editing && !entries.some(row=>row.kind===editing.kind && row.id===editing.id && row.label===editing.label && row.mark===editing.mark))
        throw new Error("На другом устройстве отметка изменилась. Отмените правку и откройте её заново.");
      if (kind === "person" && !selected && !editing) throw new Error("Выберите контакт из адресной книги.");
      await accountService.setReputation(profile,kind,editing?.id ?? (kind === "person" ? selected!.id : cid),mark,
        kind === "person" ? selected?.displayName ?? label : label);
      setExported("");setCopied(false);setExchangeError("");
      if(editing)edit();else {setCid("");setLabel("");} setNotice("Личная отметка сохранена.");
    } catch (e) { setError(e instanceof Error ? e.message : "Не удалось сохранить отметку."); }
    finally { setBusy(false); }
  }
  async function remove(entry: typeof entries[number]) {
    setError(""); setNotice(""); setBusy(true);
    try {
      await accountService.setReputation(profile,entry.kind,entry.id,null);
      setExported("");setCopied(false);setExchangeError("");
      setNotice("Личная отметка удалена. Если вы делились ею, отправьте отзыв каждому получателю.");
      if(editing?.kind===entry.kind && editing.id===entry.id){setEditing(undefined);setLabel("");setCid("");setContact("");}
      if(profile==="fast" || account.sharedReputation?.[profile]?.some(row=>row.kind===entry.kind && row.id===entry.id)) {setShare(entry);setExported("");setExchangeError("");}
    } catch (e) { setError(e instanceof Error ? e.message : "Не удалось удалить отметку."); }
    finally { setBusy(false); }
  }
  async function prepareExport() {
    if (!share) return;
    const generation = scope.current.generation;
    setBusy(true); setExchangeError(""); setExported(""); setCopied(false);
    try { const token = await accountService.exportReputation(profile,share.kind,share.id); if (scope.current.generation === generation) setExported(token); }
    catch (e) { if (scope.current.generation === generation) setExchangeError(e instanceof Error ? e.message : "Не удалось подписать отметку."); }
    finally { if (scope.current.generation === generation) setBusy(false); }
  }
  async function prepareHistoryExport() {
    if(!share)return;
    const generation=scope.current.generation;setBusy(true);setExchangeError("");setExported("");setCopied(false);
    try {const token=await accountService.exportReputationGraph(profile,share.kind,share.id);if(scope.current.generation===generation)setExported(token);}
    catch(e){if(scope.current.generation===generation)setExchangeError(e instanceof Error?e.message:"Не удалось подготовить историю.");}
    finally {if(scope.current.generation===generation)setBusy(false);}
  }
  async function inspect() {
    const generation = scope.current.generation;
    setBusy(true); setInspectError(""); setChecked(null);
    try { const result = await accountService.inspectSharedReputation(profile,incoming.trim()); if (scope.current.generation === generation) setChecked(result); }
    catch (e) { if (scope.current.generation === generation) setInspectError(e instanceof Error ? e.message : "Не удалось проверить отметку."); }
    finally { if (scope.current.generation === generation) setBusy(false); }
  }
  async function copyExport() {
    setExchangeError(""); setCopied(false);
    try { await navigator.clipboard.writeText(exported); setCopied(true); }
    catch { setExchangeError("Не удалось скопировать. Выделите текст и скопируйте вручную."); }
  }

  return <div className="rep-scroll"><main className="rep-page">
    <header className="rep-heading">
      <svg className="rep-orbit" aria-hidden="true" viewBox="0 0 510 132" fill="none">
          {Array.from({length:10},(_,i)=><path key={i} d="M-20 116H120L219 17H300L367 84H548" transform={`translate(${i*4} ${i*6-28})`}/>)}
          <path className="rep-trace" d="M-4 112H136L235 13H316L383 80H564"/>
          <g className="rep-nodes">{[[136,112],[235,13],[383,80]].map(([x,y])=><path key={x} transform={`translate(${x} ${y})`} d="M-3 -7H3L7 -3V3L3 7H-3L-7 3V-3Z"/>)}</g>
      </svg>
      <span className="rep-heading-icon" aria-hidden="true">
        <svg width="48" height="48" viewBox="0 0 48 48" fill="none" stroke="currentColor">
          <path d="M24 5 39 11V23L34 34 24 42 14 34 9 23V11Z" strokeWidth="2.5"/>
          <path d="M16 21 22 27 33 16" strokeWidth="4"/>
          <path d="M18 33 24 37 30 33" strokeWidth="2" opacity=".55"/>
        </svg>
      </span>
      <div><h1>Репутация</h1><p>{profile==="anon"?"Анонимный":"Быстрый"} профиль{persona && <> · <b>{persona.callsign}</b></>}</p></div>
      {account.status==="unlocked" && <button className="rep-create" type="button" onClick={focusForm}><Plus size={16}/> {editing?"К правке":"Добавить"}</button>}
      {account.status==="unlocked" && <button type="button" className="rep-jump" onClick={()=>document.getElementById("rep-network-title")?.focus()}>
        <UsersRound size={17}/> Оценки контактов <b title="Полученные документы" aria-label={"Получено документов " + (account.receivedReputationCount?.[profile]??0)}>{account.receivedReputationCount?.[profile]??0}</b></button>}
    </header>
    {account.status !== "unlocked" ? <div className="rep-empty rep-locked"><LockKeyhole size={28}/><strong>Личные отметки скрыты</strong>
      <a href="#section/profile">Открыть профиль</a></div> : <>
      {profile==="anon" && persona && <DeviceExchange persona={persona} monitor={monitor}/>}
      <div className="rep-work">
      <div ref={personal} className="rep-journal">
        <PersonalRatings entries={entries} contacts={persona?.contacts ?? []} busy={busy} onEdit={edit} onRemove={remove}
          onShare={entry=>{setShare({...entry});setExported("");setCopied(false);setExchangeError("");}}/>
      </div>
      <section ref={form} className="rep-composer" aria-labelledby="rep-add">
        <h2 id="rep-add" tabIndex={-1}>{editing?"Изменить отметку":"Добавить отметку"}</h2>
        {!editing && <div className="rep-tabs" aria-label="Что отметить">
          <button type="button" aria-pressed={kind === "person"} onClick={() => setKind("person")}><UserRound size={15}/>Контакт</button>
          <button type="button" aria-pressed={kind === "content"} onClick={() => setKind("content")}><FileText size={15}/>Материал</button>
        </div>}
        {editing?.kind==="person" ? <p>{selected?.displayName || editing.label || editing.id}</p> : kind === "person" ? <label>Контакт
          <select value={selected ? contact : ""} onChange={e => setContact(e.target.value)}>
            <option value="">Выберите контакт</option>
            {persona?.contacts.map(item => <option key={item.id} value={item.id}>{item.displayName} · {item.callsign}</option>)}
          </select>
          {!persona?.contacts.length && <small>Добавьте и подтвердите контакт в профиле.</small>}
        </label> : <>
          <label>CID материала<input readOnly={!!editing} value={cid} onChange={e => setCid(e.target.value)} placeholder="bafy…" autoComplete="off" spellCheck={false}/></label>
          <label>Название для себя <input value={label} maxLength={120} onChange={e => setLabel(e.target.value)} placeholder="Например, название статьи"/></label>
        </>}
        <label>Ваша отметка<select value={mark} onChange={e => setMark(e.target.value as ReputationMark)}>
          {Object.entries(marks).map(([value,text]) => <option key={value} value={value}>{text}</option>)}
        </select></label>
        <button type="button" className="rep-save" disabled={busy} onClick={save}><BookmarkCheck size={17}/> Сохранить</button>
        {editing && <button type="button" className="rep-close" disabled={busy} onClick={()=>edit()}>Отмена</button>}
        <p className="rep-disclosure"><LockKeyhole size={15}/> Личные отметки доступны вам и вашим связанным устройствам. Отправку контакту нужно подтвердить.</p>
        <button type="button" className="rep-back" onClick={()=>{personal.current?.scrollIntoView({block:"start"});personal.current?.querySelector<HTMLElement>("#rep-saved")?.focus({preventScroll:true});}}>К моим отметкам</button>
        {notice && <p role="status">{notice}</p>}{error && <p className="rep-error" role="alert">{error}</p>}
      </section>
      </div>
      {(account.sharedReputation?.[profile] ?? []).some(row=>!entries.some(e=>e.kind===row.kind && e.id===row.id)) &&
        <section className="rep-list" aria-label="Отозванные оценки"><h2>История отправленных отметок</h2>
          <p>Личная отметка удалена. Если вы уже ею делились, отправьте подписанный отзыв каждому получателю.</p>
          {(account.sharedReputation?.[profile] ?? []).filter(row=>!entries.some(e=>e.kind===row.kind && e.id===row.id)).map(row=>
            <article className="rep-item" key={row.kind+row.id} data-reputation-withdrawn={row.id}>
              <div><strong>{row.kind==="person"?"Профиль":"Материал"}</strong><small>{row.id}</small></div>
              <button type="button" onClick={()=>{setShare({...row,mark:"trusted",label:""});setExported("");setExchangeError("");}}>Отправить отзыв</button>
            </article>)}
        </section>}
      {sameIdentity && share && <section ref={sharingPanel} className="rep-exchange" aria-labelledby="rep-share-title">
        <h2 id="rep-share-title">{currentEntry?"Поделиться отметкой":"Отправить отзыв"} · {sharing?.label || sharing?.id}</h2>
        <p>Получатель сможет связать отметку с вашим {profile === "fast" ? "быстрым" : "анонимным"} профилем.
          В подписанную карточку входит история имён, позывных и устройств, публичные ключи и отпечатки сертификатов устройств, если они есть.</p>
        <p>Получатель не увидит ваше личное название. Отправьте изменение или отзыв каждому получателю. До доставки у него останется старая оценка.</p>
        <p>Новую историю понимают только обновлённые клиенты. Старые версии не узнают об отзыве; после восстановления старой копии нужна повторная сверка истории.</p>
        {profile==="fast" && <ReputationSend key={share.kind+share.id+(currentEntry?.mark??"withdraw")} entry={currentEntry??share} contacts={persona?.contacts ?? []} onlyWithdraw={!entries.some(e=>e.kind===share.kind && e.id===share.id)}/>}
        {(account.sharedReputation?.[profile] ?? []).some(row=>row.kind===share.kind && row.id===share.id) &&
          <button data-reputation-export-graph type="button" className="rep-close" disabled={busy} onClick={prepareHistoryExport}>Подготовить подписанную историю</button>}
        {!exported ? <button type="button" className="rep-save" disabled={busy || !entries.some(e=>e.kind===share.kind && e.id===share.id)} onClick={prepareExport}>Подписать в старом формате</button> : <>
          <label>Подписанная отметка<textarea aria-label="Подписанная отметка" value={exported} readOnly rows={4}/></label>
          <button type="button" className="rep-save" onClick={copyExport}>Копировать отметку</button>
          {copied && <p role="status">Отметка скопирована.</p>}
        </>}
        <button type="button" className="rep-close" onClick={() => {setShare(null);setExported("");setExchangeError("");}}>Закрыть</button>
        {exchangeError && <p className="rep-error" role="alert">{exchangeError}</p>}
      </section>}
      {profile==="anon" && persona && <ReputationMailbox key={persona.id} persona={persona} monitor={monitor} entries={entries} entry={sameIdentity?sharing:null}
        withdraw={!!share && !currentEntry}/>}
      <ReputationNetwork profile={profile} account={account}/>
      <section className="rep-exchange" aria-labelledby="rep-inspect-title">
        <h2 id="rep-inspect-title"><ScanLine size={20}/> Проверить полученную отметку</h2>
        <p>Вставьте отметку от проверенного контакта этого профиля. Оценка может быть старой. Карточка автора сверяется с последней локально сохранённой карточкой контакта.</p>
        <label>Полученная отметка<textarea aria-label="Полученная отметка" value={sameIdentity ? incoming : ""} maxLength={6*1024*1024}
          onChange={e => {setIncoming(e.target.value);setChecked(null);setInspectError("");}} rows={4}/></label>
        <button type="button" className="rep-save" disabled={busy || !incoming.trim()} onClick={inspect}>Проверить подпись</button>
        {sameIdentity && inspectError && <p className="rep-error" role="alert">{inspectError}</p>}
        {sameIdentity && checked && <div className="rep-result" role="status">
          <strong>Подпись проверена</strong>
          <p>Автор · {persona?.contacts.find(person => person.id === checked.issuer)?.displayName || checked.issuer}</p>
          <p>Профиль автора · {checked.profile === "fast" ? "Быстрый" : "Анонимный"}</p>
          <p>Отметка · {"state" in checked && checked.state==="conflict" ? "Противоречивые версии" : checked.mark===null ? "Отозвана" : marks[checked.mark]}</p>
          <p>{checked.kind === "person" ? "Отпечаток профиля" : "CID материала"} · <code>{checked.id}</code></p>
          <p>Версия локальной карточки · {checked.checkedRevision}</p>
        </div>}
      </section>
    </>}
  </main></div>;
}
