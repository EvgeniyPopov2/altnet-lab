import { useEffect, useRef, useState } from "react";
import {
  ArrowUpRight, Check, Compass, ExternalLink, Globe2, Layers3, LayoutGrid, Mail, Maximize,
  MessageCircle, Minimize, PanelsTopLeft, RadioTower, Settings2, ShieldCheck,
  SlidersHorizontal, SquareUserRound, UsersRound, X, type LucideIcon,
} from "lucide-react";
import DesignChat from "./DesignChat";
import DesignBrowser from "./DesignBrowser";
import DesignMail from "./DesignMail";
import { motifs, motifPreference, readBrandStyle, type BrandStyle, type RoomContext } from "./brandMotifs";
import { RoomMark } from "./MotifArt";
import "./workspace.css";

type Variant = "signal" | "folio";
type Conversation = "chat" | "server";
type Page = Conversation | "browser" | "mail";
type Sheet = "tools" | "appearance";
const reviewKey = "altnet.designReview.workspace.v1";
type DemoMessage = { id: number; direction: "in" | "out"; text: string };

const sections: { id: Page; label: string; icon: LucideIcon }[] = [
  { id: "chat", label: "Чаты", icon: MessageCircle },
  { id: "server", label: "Серверы", icon: Layers3 },
  { id: "browser", label: "Браузер", icon: Globe2 },
];
const tools = [
  { id: "explore", name: "Путешествия", hint: "Поиск сообществ по интересам", icon: Compass },
  { id: "browser", name: "Мои сайты", hint: "Публикации и просмотр Alt / IPFS", icon: Globe2 },
  { id: "builder", name: "Конструктор", hint: "Страницы, блоки и шаблоны", icon: PanelsTopLeft },
  { id: "security", name: "Безопасность", hint: "Устройства и события", icon: ShieldCheck },
  { id: "profile", name: "Профиль", hint: "Профили связи, звук и видео", icon: SquareUserRound },
  { id: "av-settings", name: "Звук и видео", hint: "Микрофон, камера и шумоподавление", icon: SlidersHorizontal },
  { id: "reputation", name: "Репутация", hint: "Раздел доверия участников", icon: UsersRound },
  { id: "feed", name: "Лента", hint: "Обзор действующего клиента", icon: RadioTower },
];
const directions = [
  { id: "signal", name: "Пульс", description: "Вертикальная навигация и компактные диалоги." },
  { id: "folio", name: "Фолио", description: "Горизонтальное меню и переписка в журнальной вёрстке." },
] as const;

function pageFromAddress(): Page {
  const hash = window.location.hash;
  if (hash === "#browser") return "browser";
  if (hash === "#mail") return "mail";
  return hash === "#server" ? "server" : "chat";
}

function initialPlace() {
  const query = new URLSearchParams(location.search);
  const explicitMotif = readBrandStyle(query.get("motif"));
  const compare = query.get("compare") === "1" && !explicitMotif;
  const explicitVariant = query.get("view");
  const resume = !compare && !explicitVariant && !explicitMotif;
  let motif: BrandStyle = explicitMotif ?? "altnet";
  try { motif = explicitMotif ?? readBrandStyle(localStorage.getItem(motifPreference)) ?? "altnet"; }
  catch { /* Адрес пробы работает и при закрытом хранилище. */ }
  let last: Partial<Record<"variant" | "page" | "conversation" | "origin", unknown>> = {};
  try {
    const saved = resume && JSON.parse(localStorage.getItem(reviewKey) || "null");
    if (saved && typeof saved === "object") last = saved;
  } catch { /* При закрытом хранилище проба работает до закрытия вкладки. */ }
  const knownPage = (p: unknown): Page => p === "browser" || p === "server" || p === "mail" ? p : "chat";
  const page = location.hash ? pageFromAddress() : knownPage(last.page);
  const variant: Variant = (explicitVariant ?? last.variant) === "folio" ? "folio" : "signal";
  const conversation: Conversation = page === "server" || ((page === "mail" || page === "browser") && last.conversation === "server") ? "server" : "chat";
  const origin: Exclude<Page, "browser"> = last.origin === "mail" || last.origin === "server" ? last.origin : "chat";
  return { variant, motif, page, conversation, origin, compare, resume };
}

export default function DesignWorkspace() {
  const [entry] = useState(initialPlace);
  const [variant, setVariant] = useState(entry.variant);
  const [motif, setMotif] = useState(entry.motif);
  const roomMotif = motif === "altnet" ? "callsign" : motif;
  const coverMotif = motif === "altnet" ? "fold" : motif;
  const [page, setPage] = useState(entry.page);
  const [conversation, setConversation] = useState(entry.conversation);
  const [room, setRoom] = useState<RoomContext>({ id: "air", title: "Полевой эфир" });
  const originPage = useRef(entry.origin);
  const [sampleMessages, setSampleMessages] = useState<DemoMessage[]>([]);
  const sequence = useRef(0);
  const [requests, setRequests] = useState(0);
  const [compare, setCompare] = useState(entry.compare);
  const [sheet, setSheet] = useState<Sheet | null>(() => compare ? "appearance" : null);
  const [full, setFull] = useState(Boolean(document.fullscreenElement));
  const [screenError, setScreenError] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const browserView = useRef<HTMLElement>(null);
  const previousFocus = useRef<HTMLElement | null>(null);
  const wasBrowser = useRef(page === "browser");

  useEffect(() => {
    if (compare) return;
    try {
      localStorage.setItem(reviewKey, JSON.stringify({ variant, page, conversation, origin: originPage.current }));
    } catch { /* Режим без локального хранилища. */ }
    if (!location.hash) {
      const url = new URL(location.href);
      url.hash = page;
      history.replaceState(history.state, "", url);
    }
  }, [compare, variant, page, conversation]);
  function addSample(direction: DemoMessage["direction"], text: string) {
    const message = { id: ++sequence.current, direction, text };
    setSampleMessages(previous => [...previous, message]);
  }

  useEffect(() => {
    const fromAddress = () => {
      const next = pageFromAddress();
      const query = new URLSearchParams(window.location.search);
      const view = query.get("view");
      const theme = readBrandStyle(query.get("motif"));
      if (theme) setMotif(theme);
      if (view === "signal" || view === "folio") setVariant(view);
      setPage(next);
      if (next === "chat" || next === "server") setConversation(next);
      setSheet(null);
    };
    const fullscreenChanged = () => setFull(Boolean(document.fullscreenElement));
    window.addEventListener("popstate", fromAddress);
    window.addEventListener("hashchange", fromAddress);
    document.addEventListener("fullscreenchange", fullscreenChanged);
    return () => {
      window.removeEventListener("popstate", fromAddress);
      window.removeEventListener("hashchange", fromAddress);
      document.removeEventListener("fullscreenchange", fullscreenChanged);
    };
  }, []);
  useEffect(() => {
    if (sheet && !dialog.current?.open) dialog.current?.showModal();
    if (!sheet && dialog.current?.open) dialog.current.close();
  }, [sheet]);
  useEffect(() => {
    const motionAllowed = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let motion: Animation | undefined;
    if (page === "browser" && !wasBrowser.current) {
      browserView.current?.focus({ preventScroll: true });
      if (motionAllowed) motion = browserView.current?.animate(
        [{ opacity: .75, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }],
        { duration: 190, easing: "cubic-bezier(.19,1,.22,1)" }
      );
    }
    if (page !== "browser" && wasBrowser.current && previousFocus.current?.isConnected) {
      previousFocus.current.focus({ preventScroll: true });
      if (motionAllowed && previousFocus.current.closest(".dc-publication")) {
        motion = previousFocus.current.animate(
          [{ outline: "2px solid var(--accent)", outlineOffset: "4px" }, { outline: "2px solid transparent", outlineOffset: "0px" }],
          { duration: 650, easing: "ease-out" }
        );
      }
    }
    wasBrowser.current = page === "browser";
    return () => motion?.cancel();
  }, [page]);
  function go(next: Page) {
    if (next === page) {
      setSheet(null);
      return;
    }
    if (next === "browser" && page !== "browser") {
      originPage.current = page;
      if (document.activeElement instanceof HTMLElement) previousFocus.current = document.activeElement;
    }
    const url = new URL(window.location.href);
    url.hash = next;
    window.history.pushState({ designFrom: page }, "", url);
    if (next === "chat" || next === "server") setConversation(next);
    setSheet(null);
    setPage(next);
  }
  function returnToConversation() {
    if (window.history.state?.designFrom === originPage.current) window.history.back();
    else go(originPage.current);
  }
  function changeVariant(value: Variant) {
    if (compare && !document.fullscreenElement) void toggleFullscreen();
    setCompare(false);
    setVariant(value);
    const url = new URL(window.location.href);
    url.searchParams.delete("compare");
    url.searchParams.delete("view");
    url.hash = page;
    window.history.replaceState(window.history.state, "", url);
    setSheet(null);
  }
  function changeMotif(value: BrandStyle) {
    setMotif(value);
    try { localStorage.setItem(motifPreference, value); } catch { /* Достаточно памяти окна. */ }
    if (!compare) {
      const url = new URL(window.location.href);
      url.searchParams.delete("motif");
      url.searchParams.delete("view");
      window.history.replaceState(window.history.state, "", url);
    }
  }
  function dismissSheet() {
    if (compare) {
      const url = new URL(window.location.href);
      url.searchParams.delete("compare");
      url.hash = page;
      window.history.replaceState(window.history.state, "", url);
      setCompare(false);
    }
    setSheet(null);
  }
  async function toggleFullscreen() {
    setScreenError("");
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else if (document.documentElement.requestFullscreen) await document.documentElement.requestFullscreen();
      else setScreenError("Этот браузер управляет полным экраном через своё меню.");
    } catch {
      setScreenError("Браузер отклонил полный экран. На компьютере используйте F11.");
    }
  }
  const fullLabel = full ? "Выйти из полного экрана" : "На весь экран";
  const FullIcon = full ? Minimize : Maximize;
  const fullScreenButton = <button type="button" className="dw-action" onClick={toggleFullscreen} title={fullLabel} aria-label={fullLabel}>
    <FullIcon size={18} aria-hidden="true"/><span>{fullLabel}</span>
  </button>;
  return (
    <div className="dw" data-variant={variant} data-style={motif} data-motif={roomMotif}>
      <div className="dw-communication" hidden={page === "browser"}>
        <nav className="dw-nav" aria-label="Разделы AltNet">
          <button type="button" className="dw-brand" aria-label="AltNet — оформление пространства" title="Оформление пространства" onClick={() => setSheet("appearance")}>
            <img src="/altnet-logo.png" width="34" height="34" alt="" /><b>AltNet</b>
          </button>
          <div className="dw-pages">
            {sections.map(({ id, label, icon: Icon }) =>
              <button type="button" key={id} className="dw-tab" aria-current={id === page ? "page" : undefined} onClick={() => go(id)}>
                <Icon aria-hidden="true"/><span>{label}</span>
              </button>
            )}
            <button type="button" className="dw-tab" aria-current={page === "mail" ? "page" : undefined} onClick={() => setSheet("tools")} aria-haspopup="dialog">
              <LayoutGrid aria-hidden="true"/><span>Ещё</span>
            </button>
          </div>
          <div className="dw-utilities">
            {fullScreenButton}
            <button type="button" className="dw-action" title="Варианты оформления" aria-label="Варианты оформления" onClick={() => setSheet("appearance")}><SlidersHorizontal size={19}/><span>Оформление</span></button>
          </div>
        </nav>
        <main className="dw-chat-frame" hidden={page === "mail"}>
          <DesignChat section={conversation} variant={variant} motif={roomMotif} resume={entry.resume} visible={!compare && page === conversation}
            onOpenInvitedChannel={() => go("server")} onReturnFromInvitation={() => {
              if (window.history.state?.designFrom === "chat") window.history.back();
              else go("chat");
            }}
            demoMailEvents={sampleMessages} onRoomChange={setRoom} onOpenSite={() => { setRequests(n => n + 1); go("browser"); }}/>
        </main>
        <main className="dw-chat-frame" hidden={page !== "mail"}><DesignMail variant={variant} resume={entry.resume} visible={!compare && page === "mail"} onReturn={() => go(conversation)}/></main>
      </div>
      <section className="dw-browser-frame" ref={browserView} tabIndex={-1} hidden={page !== "browser"} aria-label="Рабочая область браузера">
        <DesignBrowser variant={variant} motif={roomMotif} homeMotif={coverMotif} siteRequest={requests} onReturn={returnToConversation}
          resume={entry.resume} visible={!compare && page === "browser"} returnRoomId={originPage.current === "mail" ? "mail" : room.id} returnLabel={originPage.current === "mail" ? "Почта" : room.title}
          onDemoIncoming={() => addSample("in", "Посмотришь второй выпуск?")} onDemoReply={text => addSample("out", text)}/>
      </section>
      {screenError && <p className="dw-screen-error" role="status">{screenError} <button type="button" aria-label="Закрыть подсказку" onClick={() => setScreenError("")}><X size={16}/></button></p>}
      <dialog ref={dialog} className="dw-dialog" onCancel={dismissSheet} onClose={dismissSheet}
        onClick={e => { if (e.target === dialog.current) { const r = dialog.current.getBoundingClientRect(); if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) dismissSheet(); } }} aria-labelledby="dw-sheet-title">
        <header className="dw-sheet-head">
          <h2 id="dw-sheet-title">{sheet === "tools" ? "Весь AltNet" : "Ваше пространство"}</h2>
          <button type="button" className="dw-icon" aria-label="Закрыть окно" onClick={dismissSheet}><X size={20}/></button>
        </header>
        {sheet === "tools" ? <>
          <button type="button" className="dw-sheet-action" onClick={() => go("mail")}><Mail size={18}/>Почта</button>
          <p className="dw-intro dw-directory-note">В действующем клиенте · Открываются в отдельной вкладке</p>
          <div className="dw-directory">
            {tools.map(({ id, name, hint, icon: Icon }) =>
              <a key={id} href={`/admin#section/${id}`} target="_blank" rel="noopener noreferrer">
                <Icon className="dw-tool-icon" size={19}/><span><strong>{name}</strong><small>{hint}</small></span><ArrowUpRight size={14}/>
              </a>
            )}
          </div>
          <button type="button" className="dw-sheet-action" onClick={() => setSheet("appearance")}><Settings2 size={18}/>Оформление и полный экран</button>
        </> : <>
          <p className="dw-intro">{compare ? "Выберите вариант, чтобы открыть переписку на весь экран." : "Примерьте обе компоновки к одной и той же переписке."}</p>
          <div className="dw-choices">
            {directions.map(v => <button type="button" key={v.id} onClick={() => changeVariant(v.id)} aria-pressed={variant === v.id}>
              <span className={`dw-mini dw-mini-${v.id}`} aria-hidden="true"><i/><i/><i/><i/></span>
              <span className="dw-choice-label"><strong>{v.name}</strong>{variant === v.id && <Check size={17}/>}</span>
              <small>{v.description}</small>
            </button>)}
          </div>
          <fieldset className="bm-controls">
            <legend>Фирменный стиль</legend>
            <label className="bm-option bm-platform-option">
              <input type="radio" name="brand-motif" aria-label="Стиль AltNet" checked={motif === "altnet"} onChange={() => changeMotif("altnet")}/>
              <img src="/altnet-logo.png" alt="" width="36" height="36"/><span><b>AltNet</b><small>Сгиб в браузере, позывные в беседах</small></span>
            </label>
            <div className="bm-options">{motifs.map(item =>
              <label key={item.id} className="bm-option">
                <input type="radio" name="brand-motif" aria-label={item.label} checked={motif === item.id} onChange={() => changeMotif(item.id)}/>
                <RoomMark motif={item.id} roomId={room.id}/><b>{item.label}</b><small>{item.detail}</small>
              </label>
            )}</div>
          </fieldset>
          {!compare && <button type="button" className="dw-sheet-action" onClick={dismissSheet}><Check size={18}/>Готово</button>}
          <button type="button" className="dw-sheet-action" onClick={() => { setSheet(null); void toggleFullscreen(); }}><FullIcon size={18}/>{fullLabel}</button>
          <footer className="dw-foot"><span>Дизайн-проба · Пример переписки</span><a href="/admin" target="_blank" rel="noopener noreferrer">Клиент <ExternalLink size={13}/></a></footer>
        </>}
      </dialog>
    </div>
  );
}
