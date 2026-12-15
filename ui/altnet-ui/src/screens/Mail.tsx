import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, Check, ChevronDown, Copy, Download, FilePenLine, Forward, Inbox, Mail as Envelope, MailOpen, Paperclip, Pencil, Reply, Search, Send, SlidersHorizontal, Trash2, X } from "lucide-react";
import "./mail.css";

import type { ContactCapabilities, PrivacyProfile } from "../core/policy/types";
import { checkSendMessage } from "../core/policy/decisions";
import { SecurityCoach } from "../core/security/coach";
import { usePanicMode } from "../core/security/usePanicMode";
import { fileToCid, shortCid } from "../core/content/cid";
import { getBlob, putFile } from "../core/content/blobStore";
import { pushSecurityEvent } from "../core/security/bus";
import { cdrSanitizeUpload, CdrError } from "../core/security/cdr";
import type { MailAttachment, MailFolder, MailMessage, MailStoreV1 } from "../core/mail/types";
import { gcMailStoreByTTL, loadMailStore, saveMailStore, seedMailStore } from "../core/mail/storage";


function folderTitle(f: MailFolder): string {
  switch (f) {
    case "inbox":
      return "Входящие";
    case "sent":
      return "Отправленные";
    case "drafts":
      return "Черновики";
  }
}

function fmtTime(ts: number): string {
  try {
    return new Date(ts).toLocaleString("ru-RU", {
      day: "2-digit",
      month: "2-digit",
      year: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return String(ts);
  }
}

function fmtTtlLeft(expiresAt: number, now: number): string {
  const ms = expiresAt - now;
  if (!Number.isFinite(ms)) return "";
  if (ms <= 0) return "истекло";

  const totalMin = Math.floor(ms / 60000);
  if (totalMin < 1) return "<1м";

  const totalHours = Math.floor(totalMin / 60);
  const days = Math.floor(totalHours / 24);
  const hours = totalHours % 24;
  const mins = totalMin % 60;

  if (days > 0) return `${days}д ${hours}ч`;
  if (totalHours > 0) return `${totalHours}ч ${mins}м`;
  return `${totalMin}м`;
}


function deliveryText(d?: MailMessage["delivery"]): string {
  switch (d) {
    case "queued":
      return "⏳ в очереди";
    case "sent":
      return "✓ отправлено";
    case "delivered":
      return "✓✓ доставлено";
    case "failed":
      return "⚠️ ошибка";
    default:
      return "";
  }
}

function previewText(body: string): string {
  const s = String(body ?? "")
    .replace(/\s+/g, " ")
    .trim();
  if (!s) return "";
  return s.length > 90 ? s.slice(0, 90) + "…" : s;
}

function parseRecipients(raw: string): string[] {
  const s = String(raw ?? "").trim();
  if (!s) return [];
  return s
    .split(/[,;\n]/g)
    .map((x) => x.trim())
    .filter((x) => x.length > 0)
    .slice(0, 12);
}

const MAX_ATTACHMENTS_PER_MAIL = 6;

function fmtBytes(n: number): string {
  const v = Math.max(0, n || 0);
  if (v < 1024) return `${v} B`;
  const kb = v / 1024;
  if (kb < 1024) return `${kb.toFixed(kb < 10 ? 1 : 0)} KB`;
  const mb = kb / 1024;
  return `${mb.toFixed(mb < 10 ? 1 : 0)} MB`;
}

function isImageMime(mime: string): boolean {
  const m = (mime || "").toLowerCase();
  return m.startsWith("image/") && m !== "image/svg+xml";
}

const mailFolders: MailFolder[] = ["inbox", "sent", "drafts"];

function newId(): string {
  try {
    return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  } catch {
    return `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  }
}

export default function Mail({ profile }: { profile: PrivacyProfile }) {
  const [store, setStore] = useState<MailStoreV1>(() => loadMailStore() ?? seedMailStore());
  const [folder, setFolder] = useState<MailFolder>("inbox");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [reading, setReading] = useState(false);
  const [showFilters, setShowFilters] = useState(false);
  const openedFrom = useRef<HTMLButtonElement | null>(null);
  const readerTitle = useRef<HTMLHeadingElement | null>(null);
  const composeTo = useRef<HTMLInputElement | null>(null);
  const [now, setNow] = useState(() => Date.now());
    // Поиск/фильтры списка (Шаг 4)
  const [listQuery, setListQuery] = useState("");
  const [filterUnread, setFilterUnread] = useState(false);
  const [filterHasAttachments, setFilterHasAttachments] = useState(false);
  const [filterExpiringSoon, setFilterExpiringSoon] = useState(false);

  const filtersActive = useMemo(() => {
    return listQuery.trim().length > 0 || filterUnread || filterHasAttachments || filterExpiringSoon;
  }, [listQuery, filterUnread, filterHasAttachments, filterExpiringSoon]);

  const clearListFilters = () => {
    setListQuery("");
    setFilterUnread(false);
    setFilterHasAttachments(false);
    setFilterExpiringSoon(false);
  };

  const [composeOpen, setComposeOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftTo, setDraftTo] = useState("");
  const [draftSubject, setDraftSubject] = useState("");
  const [draftBody, setDraftBody] = useState("");

  const [pendingAttachments, setPendingAttachments] = useState<MailAttachment[]>([]);
  const [attachBusy, setAttachBusy] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [panic] = usePanicMode();

  // Пока реальные состояния безопасности не подключены, отправка закрыта.
  const e2eReady = false;
  const anonPathReady = false;

  // Почтовый “контакт” (MVP): считаем, что почтовый транспорт доступен и в Anon, и в Fast.
  const mailCaps: ContactCapabilities = useMemo(
    () => ({ contactId: "mail-relay", supportsAnon: true, supportsFast: true }),
    []
  );

  // Persist (UI-mok)
  useEffect(() => {
    saveMailStore(store);
  }, [store]);

  // TTL: обновляем "текущее время" и чистим истёкшие письма раз в минуту.
  useEffect(() => {
    const id = window.setInterval(() => {
      const t = Date.now();
      setNow(t);
      setStore((prev) => gcMailStoreByTTL(prev, t));
    }, 60_000);
    return () => window.clearInterval(id);
  }, []);

  const totalInFolder = useMemo(() => {
    return store.messages.filter((m) => m.folder === folder).length;
  }, [store, folder]);

  const messagesInFolder = useMemo(() => {
    const raw = listQuery.trim().toLowerCase();
    const tokens = raw ? raw.split(/\s+/g).filter(Boolean) : [];
    const soonMs = 24 * 60 * 60 * 1000; // "истекают скоро" = TTL <= 24ч

    const list = store.messages
      .filter((m) => m.folder === folder)
      .filter((m) => {
        // 1) Непрочитанные (имеет смысл только во Входящих)
        if (filterUnread && folder === "inbox" && typeof m.readAt !== "undefined") return false;

        // 2) С вложениями
        if (filterHasAttachments && !(Array.isArray(m.attachments) && m.attachments.length > 0)) return false;

        // 3) Истекают скоро (TTL <= 24ч)
        if (filterExpiringSoon) {
          const exp = (m as MailMessage).expiresAt;
          if (typeof exp !== "number" || !Number.isFinite(exp)) return false;
          const msLeft = exp - now;
          if (!(msLeft > 0 && msLeft <= soonMs)) return false;
        }

        // 4) Поиск: subject/from/to/body/+имена вложений
        if (tokens.length > 0) {
          const parts: string[] = [];
          parts.push(String(m.subject ?? ""));
          parts.push(String(m.from ?? ""));
          if (Array.isArray(m.to)) parts.push(m.to.join(" "));
          parts.push(String(m.body ?? ""));
          if (Array.isArray(m.attachments) && m.attachments.length > 0) {
            parts.push(m.attachments.map((a) => `${a.name} ${a.cid}`).join(" "));
          }

          const hay = parts.join(" ").toLowerCase();
          if (!tokens.every((t) => hay.includes(t))) return false;
        }

        return true;
      })
      .slice()
      .sort((a, b) => (b.updatedAt ?? b.createdAt) - (a.updatedAt ?? a.createdAt));

    return list;
  }, [store, folder, listQuery, filterUnread, filterHasAttachments, filterExpiringSoon, now]);


  const unreadInInbox = useMemo(() => {
    return store.messages.filter((m) => m.folder === "inbox" && typeof m.readAt === "undefined").length;
  }, [store]);

  const currentLetter = store.messages.find(m => m.folder === folder && m.id === selectedId);
  const selected = reading && currentLetter ? currentLetter : messagesInFolder[0];
  useEffect(() => {
    if (composeOpen) composeTo.current?.focus({ preventScroll: true });
    else if (reading) readerTitle.current?.focus({ preventScroll: true });
  }, [composeOpen, reading, selectedId]);

  const markRead = (id: string) => {
    setStore((prev) => {
      const next = prev.messages.map((m) => {
        if (m.id !== id) return m;
        if (typeof m.readAt !== "undefined") return m;
        const now = Date.now();
        return { ...m, readAt: now, updatedAt: now };
      });
      return { ...prev, messages: next };
    });
  };

  const openMessage = (id: string, trigger: HTMLButtonElement) => {
    openedFrom.current = trigger;
    setReading(true);
    setSelectedId(id);
    markRead(id);
  };

  const resetCompose = () => {
    setEditingId(null);
    setDraftTo("");
    setDraftSubject("");
    setDraftBody("");
    setPendingAttachments([]);
    setAttachBusy(false);
    if (fileInputRef.current) fileInputRef.current.value = "";
  };

  const saveDraft = () => {
    const now = Date.now();
    const to = parseRecipients(draftTo);
    const msg: MailMessage = {
      id: editingId ?? newId(),
      folder: "drafts",
      createdAt: store.messages.find(m => m.id === editingId)?.createdAt ?? now,
      updatedAt: now,
      from: "you@local",
      to: to.length ? to : [""],
      subject: draftSubject.trim() ? draftSubject.trim() : "(черновик)",
      body: draftBody,
      attachments: pendingAttachments.length > 0 ? pendingAttachments : undefined,
    };

    setStore((prev) => ({ ...prev, messages: [msg, ...prev.messages.filter(m => m.id !== msg.id)] }));
    setComposeOpen(false);
    resetCompose();
    setFolder("drafts");
    clearListFilters();
    setReading(true);
    setSelectedId(msg.id);
  };

  function denyByUi(reason: string) {
    SecurityCoach.deniedByPolicy({
      ok: false,
      code: "PANIC_MODE",
      title: "Действие заблокировано",
      message: reason,
      details: ["Выключите «Панику», чтобы продолжить."],
    });
  }

  function canSendOrCoach(): boolean {
    if (panic) {
      denyByUi("Паника включена: отправка заблокирована (fail-closed).");
      return false;
    }

    const decision = checkSendMessage({
      localProfile: profile,
      contact: mailCaps,
      e2eReady,
      anonPathReady,
    });

    if (!decision.ok) {
      SecurityCoach.deniedByPolicy(decision);
      return false;
    }

    return true;
  }

  function setDelivery(messageId: string, d: NonNullable<MailMessage["delivery"]>) {
    setStore((prev) => {
      const rank = (x?: MailMessage["delivery"]) =>
        x === "delivered" ? 4 : x === "failed" ? 3 : x === "sent" ? 2 : x === "queued" ? 1 : 0;
      const next = prev.messages.map((m) => {
        if (m.id !== messageId) return m;
        if (rank(m.delivery) >= rank(d)) return m;
        const now = Date.now();
        return { ...m, delivery: d, updatedAt: now };
      });
      return { ...prev, messages: next };
    });
  }

  async function copyText(text: string) {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      // fallback: старая среда
      window.prompt("Скопируйте текст:", text);
    }
  }

  function notifyAttachmentBlocked(fileName: string, err: unknown) {
    const title = "Вложение заблокировано";

    if (err instanceof CdrError) {
      const details = [
        `Файл: ${fileName}`,
        err.details ? `Детали: ${err.details}` : undefined,
        "MVP: CDR поддерживает только изображения (PNG/JPEG/WEBP/GIF) и перекодирует их в PNG.",
        "По доктрине безопасности неподдерживаемые форматы должны блокироваться (fail-closed).",
      ].filter(Boolean) as string[];

      pushSecurityEvent({
        severity: "warning",
        code: `CDR_${err.code}`,
        title,
        message: err.message,
        details,
        ttlMs: 12000,
      });
      return;
    }

    const msg = err instanceof Error ? err.message : String(err);
    pushSecurityEvent({
      severity: "warning",
      code: "CDR_UNKNOWN",
      title,
      message: "Не удалось обработать файл для безопасного вложения.",
      details: [`Файл: ${fileName}`, msg],
      ttlMs: 12000,
    });
  }

  async function addAttachments(files: FileList | null) {
    const list = Array.from(files ?? []);
    if (list.length === 0) return;

    // Сбрасываем значение input, чтобы повторный выбор того же файла снова триггерил onChange.
    if (fileInputRef.current) fileInputRef.current.value = "";

    setAttachBusy(true);
    try {
      const existing = new Set(pendingAttachments.map((a) => a.cid));
      const added: MailAttachment[] = [];

      for (const raw of list) {
        if (pendingAttachments.length + added.length >= MAX_ATTACHMENTS_PER_MAIL) {
          pushSecurityEvent({
            severity: "warning",
            code: "MAIL_ATTACH_LIMIT",
            title: "Слишком много вложений",
            message: `MVP лимит: ${MAX_ATTACHMENTS_PER_MAIL} вложений на письмо.`,
            details: ["Разбейте на несколько писем."],
            ttlMs: 10000,
          });
          break;
        }

        try {
          // 1) CDR/очистка
          const cleaned = await cdrSanitizeUpload(raw);

          // 2) CID считаем от очищенного результата
          const cid = await fileToCid(cleaned.file);

          if (existing.has(cid) || added.some((a) => a.cid === cid)) continue;
          existing.add(cid);

          // 3) кладём в локальный blob store для предпросмотра
          putFile(cid, cleaned.file);

          added.push({
            cid,
            name: cleaned.file.name,
            mime: cleaned.file.type || "application/octet-stream",
            size: cleaned.file.size,
          });
        } catch (e) {
          notifyAttachmentBlocked(raw.name || "(без имени)", e);
        }
      }

      if (added.length > 0) {
        setPendingAttachments((prev) => [...prev, ...added]);
      }
    } finally {
      setAttachBusy(false);
    }
  }

  function sendNow() {
    const to = parseRecipients(draftTo);
    if (to.length === 0) {
      SecurityCoach.deniedByPolicy({
        ok: false,
        code: "MAIL_TO_REQUIRED",
        title: "Адресат не указан",
        message: "Укажите хотя бы одного адресата, чтобы отправить письмо.",
        details: ["Можно перечислять несколько адресов через запятую или перенос строки."],
      });
      return;
    }

    if (!canSendOrCoach()) return;

    const now = Date.now();
    const msg: MailMessage = {
      id: newId(),
      folder: "sent",
      createdAt: now,
      updatedAt: now,
      from: "you@local",
      to,
      subject: draftSubject.trim() ? draftSubject.trim() : "(без темы)",
      body: draftBody,
      attachments: pendingAttachments.length > 0 ? pendingAttachments : undefined,
      readAt: now,
      delivery: "queued",
    };

    setStore((prev) => ({ ...prev, messages: [msg, ...prev.messages.filter(m => m.id !== editingId)] }));
    setComposeOpen(false);
    resetCompose();
    setFolder("sent");
    clearListFilters();
    setReading(true);
    setSelectedId(msg.id);

    // мок: прогресс доставки
    window.setTimeout(() => setDelivery(msg.id, "sent"), 250);
    window.setTimeout(() => setDelivery(msg.id, "delivered"), 1100);
  }

  function chooseFolder(next: MailFolder) {
    setFolder(next);
    setReading(false);
    setSelectedId(null);
    if (next !== "inbox") setFilterUnread(false);
  }

  function backToList() {
    setReading(false);
    requestAnimationFrame(() => {
      if (openedFrom.current?.isConnected) openedFrom.current.focus({ preventScroll: true });
      else document.querySelector<HTMLButtonElement>('.an-mail-folders [aria-current]')?.focus();
    });
  }

  function startCompose(kind: "new" | "edit" | "reply" | "forward") {
    resetCompose();
    if (selected && kind !== "new") {
      if (kind === "edit") {
        setEditingId(selected.id);
        setDraftTo(selected.to.filter(Boolean).join(", "));
        setDraftSubject(selected.subject);
        setDraftBody(selected.body);
        setPendingAttachments(selected.attachments ?? []);
      } else if (kind === "reply") {
        setDraftTo(selected.from === "you@local" ? selected.to.filter(Boolean).join(", ") : selected.from);
        setDraftSubject(/^Re:/i.test(selected.subject) ? selected.subject : "Re: " + selected.subject);
      } else {
        setDraftSubject(/^Fwd:/i.test(selected.subject) ? selected.subject : "Fwd: " + selected.subject);
        setDraftBody(selected.body);
        setPendingAttachments(selected.attachments ?? []);
      }
    }
    setComposeOpen(true);
  }

  function moveLetter(next: MailFolder) {
    if (!selected) return;
    const id = selected.id;
    const changed = Date.now();
    setStore(prev => ({ ...prev, messages: prev.messages.map(m => m.id === id ? { ...m, folder: next, updatedAt: changed } : m) }));
    chooseFolder(next);
    clearListFilters();
    setSelectedId(id);
    setReading(true);
  }

  function removeLetter() {
    if (!selected || !window.confirm("Удалить письмо без возможности восстановления?")) return;
    setStore(prev => ({ ...prev, messages: prev.messages.filter(m => m.id !== selected.id) }));
    setSelectedId(null);
    backToList();
  }

  function toggleRead() {
    if (!selected) return;
    const changed = Date.now();
    setStore(prev => ({ ...prev, messages: prev.messages.map(m => m.id === selected.id
      ? { ...m, readAt: m.readAt === undefined ? changed : undefined, updatedAt: changed } : m) }));
  }

  function attachmentRow(att: MailAttachment, composing = false) {
    const url = getBlob(att.cid)?.url;
    return <li key={att.cid} className="an-mail-attachment">
      {isImageMime(att.mime) && url
        ? <a href={url} target="_blank" rel="noopener noreferrer" aria-label={"Открыть " + att.name}><img src={url} alt="" /></a>
        : <Paperclip size={20} aria-hidden="true"/>}
      <div><strong>{att.name}</strong><small>{shortCid(att.cid)} · {fmtBytes(att.size)}{!url && " · превью недоступно"}</small></div>
      {composing
        ? <button type="button" className="an-mail-icon" aria-label={"Убрать вложение " + att.name} onClick={() => setPendingAttachments(items => items.filter(a => a.cid !== att.cid))}><X size={16}/></button>
        : <>
          <button type="button" className="an-mail-icon" title="Скопировать CID" aria-label={"Скопировать CID " + att.name} onClick={() => copyText(att.cid)}><Copy size={16}/></button>
          {url && <a className="an-mail-icon" href={url} download={att.name} aria-label={"Скачать " + att.name} title="Скачать"><Download size={16}/></a>}
        </>}
    </li>;
  }

  return <section className="an-mail" aria-label="Почтовый ящик" data-pane={composeOpen ? "compose" : reading && currentLetter ? "read" : "list"}>
    <header className="an-mail-head">
      <div className="an-mail-emblem" aria-hidden="true"><Envelope size={26}/></div>
      <div className="an-mail-identity"><h1>Почтовый ящик</h1><p>Локальная почта · доставка отключена</p></div>
      <button type="button" className="an-mail-primary" disabled={composeOpen} onClick={() => startCompose("new")}><Pencil size={16}/><span>Написать</span></button>
    </header>
    <div className="an-mail-work">
      <aside className="an-mail-index" aria-label="Папки и письма" inert={composeOpen}>
        <nav className="an-mail-folders" aria-label="Почтовые папки">
          {mailFolders.map(f => <button key={f} type="button" aria-current={folder === f ? "page" : undefined} onClick={() => chooseFolder(f)}>
            {folderTitle(f)}{f === "inbox" && unreadInInbox > 0 && <span aria-label={`Непрочитанных: ${unreadInInbox}`}>{unreadInInbox}</span>}
          </button>)}
        </nav>
        <div className="an-mail-index-tools">
          <label className="an-mail-search"><Search size={16} aria-hidden="true"/><input type="search" aria-label="Поиск по письмам" placeholder="Поиск по письмам" value={listQuery}
            onChange={e => { setListQuery(e.target.value); setReading(false); }} onKeyDown={e => { if (e.key === "Escape") setListQuery(""); }}/></label>
          <button type="button" className="an-mail-icon" aria-label="Фильтры писем" title="Фильтры писем" aria-controls="an-mail-filters" aria-expanded={showFilters} data-on={showFilters || filtersActive} onClick={() => setShowFilters(!showFilters)}><SlidersHorizontal size={17}/></button>
        </div>
        {showFilters && <div className="an-mail-filters" id="an-mail-filters">
          <button type="button" disabled={folder !== "inbox"} aria-pressed={folder === "inbox" && filterUnread} onClick={() => { setFilterUnread(!filterUnread); setReading(false); }}>Непрочитанные</button>
          <button type="button" aria-pressed={filterHasAttachments} onClick={() => { setFilterHasAttachments(!filterHasAttachments); setReading(false); }}>С вложениями</button>
          <button type="button" title="Срок хранения истекает в ближайшие 24 часа" aria-pressed={filterExpiringSoon} onClick={() => { setFilterExpiringSoon(!filterExpiringSoon); setReading(false); }}>Истекают скоро</button>
          {filtersActive && <button type="button" onClick={clearListFilters}>Очистить фильтры</button>}
        </div>}
        <div className="an-mail-count">{folderTitle(folder)}<span>{messagesInFolder.length}{filtersActive && ` из ${totalInFolder}`}</span></div>
        <div className="an-mail-rows">
          {messagesInFolder.map(m => {
            const unread = m.folder === "inbox" && m.readAt === undefined;
            return <button key={m.id} type="button" className="an-mail-row" aria-current={selected?.id === m.id ? "true" : undefined} onClick={e => openMessage(m.id, e.currentTarget)}>
              <span className="an-mail-row-head"><span>{m.folder === "inbox" ? m.from : m.to.filter(Boolean).join(", ") || "Без получателя"}</span>
                <time title={fmtTime(m.createdAt)}>{new Date(m.createdAt).toLocaleDateString("ru-RU", { day: "numeric", month: "short" })}</time></span>
              <strong>{unread && <i className="an-mail-unread" aria-label="Непрочитанное"/>}{m.subject || "(без темы)"}</strong>
              <small>{(m.attachments?.length ?? 0) > 0 && <Paperclip size={12} aria-label="Есть вложения"/>}{previewText(m.body)}</small>
              {typeof m.expiresAt === "number" && <small className="an-mail-expiry" title={fmtTime(m.expiresAt)}>Истекает через {fmtTtlLeft(m.expiresAt, now)}</small>}
              {m.folder === "sent" && <small>{deliveryText(m.delivery ?? "queued")}</small>}
            </button>;
          })}
          {!messagesInFolder.length && <div className="an-mail-empty"><Inbox size={23}/><p>{totalInFolder ? "Ничего не найдено" : "В папке пока пусто"}</p>
            {filtersActive && <button type="button" onClick={clearListFilters}>Очистить фильтры</button>}</div>}
        </div>
        <details className="an-mail-dev"><summary>Демонстрационные данные</summary><p>Письма и черновики хранятся на устройстве. Сетевая доставка и статусы писем имитируются.</p>
          <button type="button" onClick={() => {
            if (!window.confirm("Заменить локальные письма и черновики демонстрационными?")) return;
            setStore(seedMailStore()); chooseFolder("inbox"); clearListFilters();
          }}>Восстановить примеры</button>
        </details>
      </aside>
      <section className="an-mail-sheet" aria-label={composeOpen ? "Редактор письма" : "Просмотр письма"}>
        {composeOpen ? <div className="an-mail-compose">
          <div className="an-mail-reader-bar"><span><FilePenLine size={16}/> Черновик</span>
            <button type="button" disabled={attachBusy} className="an-mail-icon" aria-label="Отменить редактирование" title="Отменить редактирование" onClick={() => { setComposeOpen(false); resetCompose(); }}><X size={18}/></button></div>
          <h2>{editingId ? "Редактирование письма" : "Новое письмо"}</h2>
          <label>Кому<input ref={composeTo} value={draftTo} onChange={e => setDraftTo(e.target.value)} placeholder="alice@local, bob@local" autoCapitalize="off" spellCheck={false}/></label>
          <label>Тема<input value={draftSubject} onChange={e => setDraftSubject(e.target.value)} placeholder="О чём письмо"/></label>
          <label>Текст<textarea value={draftBody} onChange={e => setDraftBody(e.target.value)} placeholder="Напишите сообщение…"/></label>
          <input ref={fileInputRef} type="file" hidden multiple accept="image/png,image/jpeg,image/webp,image/gif" onChange={e => addAttachments(e.target.files)}/>
          {pendingAttachments.length > 0 && <ul className="an-mail-attachments">{pendingAttachments.map(att => attachmentRow(att, true))}</ul>}
          <button type="button" className="an-mail-action" disabled={attachBusy} onClick={() => fileInputRef.current?.click()} title="Изображения обрабатываются и сохраняются в PNG"><Paperclip size={16}/>{attachBusy ? "Обработка…" : "Прикрепить изображение"}</button>
          <p className="an-mail-note">Защищённая сессия и маршрут ещё не подключены. Доступно сохранение черновика на устройстве.</p>
          <div className="an-mail-actions"><button type="button" className="an-mail-primary" disabled={attachBusy} onClick={saveDraft}><Check size={16}/>Сохранить черновик</button>
            <button type="button" className="an-mail-action" disabled={attachBusy} onClick={sendNow}><Send size={15}/>Отправить</button></div>
        </div> : selected ? <article className="an-mail-letter" key={selected.id}>
          <div className="an-mail-reader-bar"><button type="button" className="an-mail-back" onClick={backToList}><ArrowLeft size={16}/>К списку писем</button>
            <span className="an-mail-desktop-folder"><Envelope size={16}/>{folderTitle(selected.folder)}</span>
            <time>{fmtTime(selected.createdAt)}</time></div>
          <div className="an-mail-heading"><h2 tabIndex={-1} ref={readerTitle}>{selected.subject || "(без темы)"}</h2><span aria-hidden="true" className="an-mail-stamp"><Envelope size={24}/></span></div>
          <dl className="an-mail-addresses"><dt>От</dt><dd>{selected.from}</dd><dt>Кому</dt><dd>{selected.to.filter(Boolean).join(", ") || "Без получателя"}</dd></dl>
          <div className="an-mail-body">{selected.body}</div>
          {(selected.attachments?.length ?? 0) > 0 && <section><h3>Вложения</h3><ul className="an-mail-attachments">{selected.attachments?.map(att => attachmentRow(att))}</ul></section>}
          <div className="an-mail-actions">
            {selected.folder === "drafts" ? <button type="button" className="an-mail-primary" onClick={() => startCompose("edit")}><Pencil size={15}/>Продолжить черновик</button>
              : <button type="button" className="an-mail-action" onClick={() => startCompose("reply")}><Reply size={15}/>Ответить</button>}
            <button type="button" className="an-mail-action" onClick={() => startCompose("forward")}><Forward size={15}/>Переслать</button>
          </div>
          <details className="an-mail-details"><summary>Сведения и действия <ChevronDown size={15}/></summary><dl className="an-mail-addresses"><dt>Профиль</dt><dd>{profile === "anon" ? "Анонимный" : "Приватный быстрый"}</dd>
            {selected.folder === "sent" && <><dt>Доставка</dt><dd>{deliveryText(selected.delivery ?? "queued")} · имитация</dd></>}
            {typeof selected.expiresAt === "number" && <><dt>Хранить до</dt><dd>{fmtTime(selected.expiresAt)} · {fmtTtlLeft(selected.expiresAt, now)}</dd></>}</dl>
            <div className="an-mail-actions"><button type="button" className="an-mail-action" onClick={toggleRead}><MailOpen size={15}/>{selected.readAt === undefined ? "Пометить прочитанным" : "Пометить непрочитанным"}</button>
              <label className="an-mail-move">Переместить<select aria-label="Переместить в папку" value={folder} onChange={e => moveLetter(e.target.value as MailFolder)}>{mailFolders.map(f => <option key={f} value={f}>{folderTitle(f)}</option>)}</select></label>
              <button type="button" className="an-mail-action" onClick={removeLetter}><Trash2 size={15}/>Удалить</button></div>
          </details>
        </article> : <div className="an-mail-empty"><Envelope size={28}/><p>Выберите письмо</p></div>}
      </section>
    </div>
  </section>;
}
