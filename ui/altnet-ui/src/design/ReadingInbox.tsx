import { useEffect, useId, useRef, useState } from "react";
import { Bell, Check, CircleDot, MessageCircleReply, Reply, Send, X } from "lucide-react";
import "./reading-inbox.css";

type Mode = "quiet" | "reply";
type Toast = "closed" | "message" | "reply";
type Props = { onDemoReply?: (text: string) => void; onDemoIncoming?: () => void };

const preferenceKey = "altnet.designReview.readingNotificationMode";
const sender = "Майя Ветрова";
const message = "Посмотришь второй выпуск?";

function initialMode(): Mode {
  try {
    return localStorage.getItem(preferenceKey) === "reply" ? "reply" : "quiet";
  } catch {
    return "quiet";
  }
}

export default function ReadingInbox({ onDemoReply, onDemoIncoming }: Props) {
  const [mode, setMode] = useState(initialMode);
  const [unread, setUnread] = useState(false);
  const [toast, setToast] = useState<Toast>("closed");
  const [draft, setDraft] = useState("");
  const bell = useRef<HTMLButtonElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const card = useRef<HTMLElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const id = useId();

  useEffect(() => {
    if (toast === "closed") return;
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || !bell.current?.getClientRects().length || document.querySelector("dialog[open]")) return;
      if (card.current?.contains(document.activeElement)) bell.current.focus({ preventScroll: true });
      setToast("closed");
      event.preventDefault();
    };
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, [toast]);

  function choose(value: Mode) {
    setMode(value);
    try {
      localStorage.setItem(preferenceKey, value);
    } catch {
      // В этом сеансе выбор действует и с отключённым постоянным хранилищем.
    }
  }

  function openSettings() {
    setToast("closed");
    dialog.current?.showModal();
  }

  function simulate() {
    setUnread(true);
    onDemoIncoming?.();
    dialog.current?.close();
    setToast(mode === "reply" ? "message" : "closed");
  }

  function dismissToast() {
    if (card.current?.contains(document.activeElement)) bell.current?.focus({ preventScroll: true });
    setToast("closed");
  }

  function markRead() {
    setUnread(false);
    dismissToast();
    dialog.current?.close();
  }

  function startReply() {
    dialog.current?.close();
    setToast("reply");
    requestAnimationFrame(() => input.current?.focus({ preventScroll: true }));
  }

  function sendReply(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = draft.trim();
    if (!text) return;
    onDemoReply?.(text);
    setDraft("");
    markRead();
  }

  return <div className="ri-notifications">
    <button className="ri-bell" type="button" ref={bell} onClick={openSettings}
      aria-label={unread ? "Уведомления · есть непрочитанное" : "Уведомления"}
      aria-haspopup="dialog" title="Уведомления во время чтения"><Bell size={18} aria-hidden="true"/>
      {unread && <span className="ri-dot" aria-hidden="true"/>}
    </button>
    <span className="ri-announcement" role="status">{toast === "message" ? `Сообщение от Майи Ветровой. ${message}` : ""}</span>
    <dialog ref={dialog} className="ri-dialog" aria-labelledby={id + "-title"} onClick={event => {
      if (event.target !== dialog.current) return;
      const box = dialog.current.getBoundingClientRect();
      if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) dialog.current.close();
    }}>
      <header className="ri-head"><h2 id={id + "-title"}>Уведомления</h2>
        <button className="ri-icon" type="button" autoFocus aria-label="Закрыть настройки уведомлений" onClick={() => dialog.current?.close()}><X size={17}/></button>
      </header>
      {unread && <section className="ri-unread" aria-label="Непрочитанное сообщение">
        <strong>{sender}</strong><p>{message}</p>
        <div className="ri-actions">
          <button className="ri-link" type="button" onClick={markRead}><Check size={15}/>Отметить прочитанным</button>
          {mode === "reply" && <button className="ri-link" type="button" onClick={startReply}><Reply size={15}/>Ответить</button>}
        </div>
      </section>}
      <fieldset className="ri-modes">
        <legend>Пока я читаю сайт</legend>
        <label><input type="radio" name={id + "-mode"} aria-label="Тихий индикатор" checked={mode === "quiet"} onChange={() => choose("quiet")}/>
          <CircleDot size={18} aria-hidden="true"/><span><b>Тихий индикатор</b><small>Точка на колокольчике. Текст откроется по нажатию.</small></span>
        </label>
        <label><input type="radio" name={id + "-mode"} aria-label="Быстрый ответ" checked={mode === "reply"} onChange={() => choose("reply")}/>
          <MessageCircleReply size={18} aria-hidden="true"/><span><b>Быстрый ответ</b><small>Карточка сообщения и ответ поверх страницы.</small></span>
        </label>
      </fieldset>
      <button className="ri-test" type="button" onClick={simulate}><Bell size={15}/>Проверить уведомление</button>
    </dialog>
    {toast !== "closed" && <aside className="ri-toast" aria-label="Входящее сообщение" ref={card}>
      <div className="ri-toast-main">
        <span className="ri-avatar" aria-hidden="true">МВ</span>
        <div className="ri-text"><strong>{sender}</strong><p>{message}</p></div>
        <button className="ri-icon" aria-label="Скрыть уведомление" title="Скрыть уведомление" type="button" onClick={dismissToast}><X size={16}/></button>
      </div>
      {toast === "reply" ? <form className="ri-compose" onSubmit={sendReply}>
        <input ref={input} aria-label="Быстрый ответ для Майи" value={draft} onChange={event => setDraft(event.target.value)} placeholder="Ваш ответ" maxLength={2000}/>
        <button type="submit" className="ri-send" disabled={!draft.trim()} aria-label="Добавить ответ в переписку" title="Добавить ответ в переписку"><Send size={17}/></button>
      </form> : <div className="ri-actions">
        <button className="ri-primary" type="button" onClick={startReply}><Reply size={15}/>Ответить</button>
        <button className="ri-link" type="button" onClick={markRead}><Check size={15}/>Прочитано</button>
      </div>}
    </aside>}
  </div>;
}
