import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import type { CSSProperties, FormEvent } from "react";
import {
  ArrowLeft, ArrowUp, ArrowUpRight, Check,
  Hash, Heart, Phone, Pin, Radio, Search, Video, X,
} from "lucide-react";
import "./chat.css";
import { MotifArtwork, RoomMark } from "./MotifArt";
import CallSignEditor from "./CallSignEditor";
import { isSignRoom } from "./callSigns";
import type { BrandMotif, RoomContext } from "./brandMotifs";
import FoldInvitation from "./FoldInvitation";
import { joinedStation, stationChannels, stationKey, stationName } from "./northStation";

type Section = "chat" | "server";
type Variant = "signal" | "folio";

interface Room {
  id: string;
  title: string;
  context: string;
  preview: string;
  time: string;
  pinned?: boolean;
  site?: boolean;
  speaker: string;
  opener: string;
}

const rooms: Record<Section, Room[]> = {
  chat: [
    { id: "air", title: "Полевой эфир", context: "Группа · 4 участника", preview: "Майя · Приглашение в сообщество", time: "10:47", pinned: true, site: true, speaker: "Майя", opener: "Собрала наши записи в один атлас. Открывайте, там уже есть первый выпуск!" },
    { id: "maya", title: "Майя Ветрова", context: "Личная переписка", preview: "Давай оставим этот кадр", time: "09:16", pinned: true, speaker: "Майя", opener: "Давай оставим этот кадр для обложки. Хорошо видно, как рассвет меняет берег." },
    { id: "leo", title: "Лев Грин", context: "Личная переписка", preview: "Записал шум прибоя", time: "Вчера", speaker: "Лев", opener: "Записал шум прибоя у старого маяка. Поищу в архиве наш самый первый дубль." },
    { id: "walk", title: "Пешком по городу", context: "Группа · 3 участника", preview: "Встречаемся у моста", time: "Вчера", speaker: "Соня", opener: "Встречаемся у моста в субботу. Оттуда удобно выйти к набережной." },
    { id: "sonya", title: "Соня Рощина", context: "Личная переписка", preview: "Забрала плёнку", time: "Ср", speaker: "Соня", opener: "Забрала плёнку из лаборатории. Цвет на последних кадрах получился тёплый, почти медовый." },
  ],
  server: [
    { id: "studio-main", title: "Общий эфир", context: "Радиоклуб · текстовый канал", preview: "Обсуждения и новые выпуски", time: "10:42", pinned: true, site: true, speaker: "Майя", opener: "Первый выпуск нашего атласа уже готов. Оставляйте здесь впечатления и идеи для следующего маршрута." },
    { id: "studio-notes", title: "Полевые записи", context: "Радиоклуб · текстовый канал", preview: "Звук, места и маршруты", time: "Вчера", speaker: "Лев", opener: "Сегодня на причале получился редкий дубль: чайки, ветер и одна очень далёкая электричка." },
    { id: "studio-library", title: "Библиотека", context: "Радиоклуб · текстовый канал", preview: "Находки редакции", time: "Ср", speaker: "Соня", opener: "Собираю сюда книги о звуке и старые карты побережья. Начнём с маленького каталога для следующего выхода." },
  ],
};

const navigationKey = "altnet.designReview.chat.v1";
type ChatLocation = { id: string; scroll: number };
type Locations = Record<Section, ChatLocation>;

function locations(restore: boolean): Locations {
  const result = { chat: { id: rooms.chat[0].id, scroll: 0 }, server: { id: rooms.server[0].id, scroll: 0 } };
  if (!restore) return result;
  try {
    const saved = JSON.parse(localStorage.getItem(navigationKey) ?? "null");
    for (const section of ["chat", "server"] as const) {
      const entry = saved?.[section];
      if (rooms[section].some(room => room.id === entry?.id) ||
          (section === "server" && joinedStation() && stationChannels.some(room => room.id === entry?.id))) {
        result[section] = { id: entry.id, scroll: Number.isSafeInteger(entry.scroll) && entry.scroll >= 0 ? entry.scroll : 0 };
      }
    }
  } catch { /* Режим с недоступным хранилищем начинает с первого диалога. */ }
  return result;
}

function remember(section: Section, room: string, scroll: number) {
  try {
    const saved = locations(true);
    saved[section] = { id: room, scroll: Math.max(0, Math.floor(scroll)) };
    localStorage.setItem(navigationKey, JSON.stringify(saved));
  } catch { /* Ограниченный профиль по-прежнему работает в памяти окна. */ }
}

function SiteCard({ onOpenSite }: { onOpenSite: () => void }) {
  return (
    <button type="button" className="dc-publication" onClick={onOpenSite} aria-label="Открыть сайт «Атлас эфира» в браузере">
      <span className="dc-cover">
        <span className="dc-cover-grid" aria-hidden="true" />
        <span className="dc-contours" aria-hidden="true">
          {Array.from({ length: 22 }, (_, i) => <i key={i} style={{ "--i": i } as CSSProperties} />)}
        </span>
        <span className="dc-cover-kicker"><Radio size={13} /> Радиоклуб</span>
        <strong className="dc-cover-title">Атлас<br />эфира<span>.</span></strong>
        <span className="dc-cover-edition">Выпуск 01 / Берег</span>
      </span>
      <span className="dc-publication-foot"><span><b>alt://site/atlas</b><small>Журнал полевых записей</small></span><ArrowUpRight size={18} /></span>
    </button>
  );
}

interface Message {
  text: string;
  time?: string;
  id: string;
  direction: "in" | "out";
  order: number;
}

interface ChatProps {
  section: Section;
  variant: Variant;
  motif: BrandMotif;
  onOpenSite: () => void;
  onOpenInvitedChannel: () => void;
  onReturnFromInvitation: () => void;
  onRoomChange?: (room: RoomContext) => void;
  resume?: boolean;
  visible?: boolean;
  demoMailEvents?: readonly { id: number; direction: "in" | "out"; text: string }[];
}

export default function DesignChat({ section, variant, motif, onOpenSite, onRoomChange, onOpenInvitedChannel, onReturnFromInvitation, resume = false, visible = true, demoMailEvents = [] }: ChatProps) {
  const [joined, setJoined] = useState(joinedStation);
  const [expanded, setExpanded] = useState(() => new URLSearchParams(location.search).get("invite") === "north");
  const revealInvite = useRef(expanded);
  const [initial] = useState(() => locations(resume));
  const [selected, setSelected] = useState({ chat: initial.chat.id, server: initial.server.id });
  const [directories, setDirectories] = useState({ chat: false, server: false });
  const [filters, setFilters] = useState({ chat: "", server: "" });
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [sent, setSent] = useState<Record<string, Message[]>>({});
  const [reacted, setReacted] = useState<Record<string, boolean>>({});
  const scroll = useRef<HTMLDivElement>(null);
  const focusNext = useRef<"channel" | "card" | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const positions = useRef<Record<string, number>>({ [initial.chat.id]: initial.chat.scroll, [initial.server.id]: initial.server.scroll });
  const editor = useRef<HTMLTextAreaElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const callDialog = useRef<HTMLDialogElement>(null);
  const callTrigger = useRef<HTMLButtonElement>(null);
  const callTitle = useId();
  const counter = useRef(0);
  const list: Room[] = section === "server" && joined ? [...rooms.server, ...stationChannels] : rooms[section];
  const filter = filters[section];
  const drawer = directories[section];
  const current = list.find(room => room.id === selected[section]) ?? list[0];
  const draft = drafts[current.id] ?? "";
  const query = filter.trim().toLocaleLowerCase("ru");
  const matching = list.filter(room => (room.title + " " + room.preview).toLocaleLowerCase("ru").includes(query));
  const isServer = section === "server";
  const stationRooms = isServer && joined ? matching.filter(room => stationChannels.some(channel => channel.id === room.id)) : [];
  const otherRooms = matching.filter(room => !stationRooms.includes(room));
  const invitedChannel = isServer && stationChannels.some(channel => channel.id === current.id);
  // Быстрые ответы возникают между обычными сообщениями. Их порядок остаётся
  // общим, даже когда пользователь пишет с двух поверхностей одного окна.
  const mayaFeed: Message[] = [
    ...(sent.maya ?? []),
    ...demoMailEvents.map((entry, index) => ({ ...entry, id: "notice-" + entry.id, order: index * 2 + 1 })),
  ].sort((a, b) => a.order - b.order);
  const messages: Record<string, Message[]> = { ...sent, maya: mayaFeed };

  useEffect(() => {
    onRoomChange?.({ id: current.id, title: isServer ? "# " + current.title : current.title });
  }, [onRoomChange, current.id, current.title, isServer]);

  useLayoutEffect(() => {
    const element = scroll.current;
    if (!visible || !element?.clientHeight) return;
    element.scrollTop = positions.current[current.id] ?? 0;
    function save() {
      remember(section, current.id, positions.current[current.id] ?? 0);
    }
    save();
    element.addEventListener("scrollend", save);
    window.addEventListener("pagehide", save);
    return () => {
      element.removeEventListener("scrollend", save);
      window.removeEventListener("pagehide", save);
      save();
    };
  }, [current.id, section, visible, drawer]);

  useEffect(() => {
    if (!visible || drawer || !revealInvite.current || current.id !== "air") return;
    let cancelled = false;
    void document.fonts.ready.then(() => {
      if (cancelled) return;
      revealInvite.current = false;
      scroll.current?.querySelector(".fi-card")?.scrollIntoView({ block: "nearest" });
    });
    return () => { cancelled = true; };
  }, [current.id, visible, drawer]);

  useEffect(() => {
    function sync(event: StorageEvent) {
      if (event.key === null || event.key === stationKey) setJoined(joinedStation());
    }
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, []);

  useLayoutEffect(() => {
    if (!visible) return;
    if (invitedChannel && focusNext.current === "channel") heading.current?.focus({ preventScroll: true });
    else if (current.id === "air" && focusNext.current === "card") scroll.current?.querySelector<HTMLButtonElement>(".fi-action")?.focus({ preventScroll: true });
    else return;
    focusNext.current = null;
  }, [current.id, invitedChannel, visible]);

  function acceptInvitation() {
    setJoined(true);
    try { localStorage.setItem(stationKey, "joined"); } catch { /* Достаточно текущего окна. */ }
  }
  function visitChannel() {
    if (!joined) return;
    focusNext.current = "channel";
    setSelected(value => ({ ...value, server: stationChannels[0].id }));
    setDirectories(value => ({ ...value, server: false }));
    setFilters(value => ({ ...value, server: "" }));
    onOpenInvitedChannel();
  }
  function backToInvite() {
    focusNext.current = "card";
    setSelected(value => ({ ...value, chat: "air" }));
    setDirectories(value => ({ ...value, chat: false }));
    setExpanded(true);
    onReturnFromInvitation();
  }
  function setFilter(value: string) {
    setFilters(previous => ({ ...previous, [section]: value }));
  }

  function setDrawer(value: boolean) {
    setDirectories(previous => ({ ...previous, [section]: value }));
  }

  function choose(room: Room) {
    setSelected(value => ({ ...value, [section]: room.id }));
    setDrawer(false);
  }

  function send(event?: FormEvent) {
    event?.preventDefault();
    const text = draft.trim();
    if (!text) return;
    const msg: Message = {
      id: "local-" + ++counter.current, direction: "out", order: demoMailEvents.length * 2,
      text, time: new Date().toLocaleTimeString("ru", { hour: "2-digit", minute: "2-digit" }),
    };
    setSent(value => ({ ...value, [current.id]: [...(value[current.id] ?? []), msg] }));
    setDrafts(value => ({ ...value, [current.id]: "" }));
    requestAnimationFrame(() => { if (scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight; });
    editor.current?.focus();
  }

  function roomButton(room: Room) {
    const latest = messages[room.id]?.at(-1);
    const hasDraft = Boolean(drafts[room.id]?.trim());
    return (
      <button type="button" className="dc-room" key={room.id} aria-current={room.id === current.id ? "true" : undefined} onClick={() => choose(room)}>
        <RoomMark motif={motif} roomId={room.id}/>
        <span className="dc-room-copy"><strong>{room.title}</strong><small>{hasDraft ? <><em>Черновик</em> · {drafts[room.id]}</> : latest ? (latest.direction === "out" ? "Вы · " : "") + latest.text : room.preview}</small></span>
        {!isServer && (!latest || latest.time) && <time>{latest?.time ?? room.time}</time>}
      </button>
    );
  }

  return (
    <section className={`dc-chat dc-chat--${variant}${drawer ? " dc-chat--list" : ""}`} aria-label={isServer ? (joined ? "Сообщества" : "Радиоклуб") : "Переписка"}>
      <aside className="dc-directory" aria-label={isServer ? "Каналы сервера" : "Диалоги"}>
        <div className="dc-directory-head"><h2>{isServer ? (joined ? "Сообщества" : "Радиоклуб") : "Сообщения"}</h2><span className="dc-total">{list.length.toString().padStart(2, "0")}</span></div>
        <div className="dc-search"><Search size={15} /><input ref={search} aria-label={isServer ? "Найти канал" : "Найти диалог"} placeholder={isServer ? "Найти канал" : "Найти диалог"} value={filter} onChange={event => setFilter(event.target.value)} />
          {filter && <button type="button" aria-label="Очистить поиск" onClick={() => { setFilter(""); search.current?.focus(); }}><X size={14} /></button>}
        </div>
        <div className="dc-rooms">
          {isServer && joined ? <>
            {otherRooms.length > 0 && <div className="dc-list-label">Радиоклуб</div>}
            {otherRooms.map(roomButton)}
            {stationRooms.length > 0 && <div className="dc-list-label">{stationName}</div>}
            {stationRooms.map(roomButton)}
          </> : <>
            {matching.some(room => room.pinned) && <div className="dc-list-label"><Pin size={12} /> Закреплённые</div>}
            {matching.filter(room => room.pinned).map(roomButton)}
            {matching.some(room => !room.pinned) && <div className="dc-list-label">{isServer ? "Текстовые каналы" : "Остальные диалоги"}</div>}
            {matching.filter(room => !room.pinned).map(roomButton)}
          </>}
          {!matching.length && <p className="dc-empty">{isServer ? "Каналы не найдены" : "Диалоги не найдены"}</p>}
        </div>
      </aside>
      <div className="dc-conversation">
        <header className="dc-thread-head">
          <button type="button" className="dc-list-toggle" aria-label={isServer ? "К списку каналов" : "К списку диалогов"} onClick={() => setDrawer(true)}><ArrowLeft size={20} /></button>
          <RoomMark motif={motif} roomId={current.id}/>
          <div className="dc-thread-title">
            <div className="cs-title-row"><h2 ref={heading} tabIndex={-1}>{isServer && <Hash size={17} />}{current.title}</h2>
              {visible && isSignRoom(current.id) && <CallSignEditor key={current.id} room={current.id} title={current.title} motif={motif}/>}
            </div><p>{current.context}</p>
          </div>
          <span className="bm-room-banner" key={current.id + motif}><MotifArtwork motif={motif} roomId={current.id} narrow/></span>
          {current.site && <div className="dc-team" aria-hidden="true"><RoomMark motif={motif} roomId="maya"/><RoomMark motif={motif} roomId="leo"/><RoomMark motif={motif} roomId="sonya"/></div>}
          <button type="button" ref={callTrigger} className="dc-call" aria-label="Звонки и видео" title="Звонки и видео" aria-haspopup="dialog" onClick={() => callDialog.current?.showModal()}><Phone size={18} /></button>
        </header>
        <div className="dc-thread" ref={scroll} onScroll={event => { if (visible && event.currentTarget.clientHeight) positions.current[current.id] = event.currentTarget.scrollTop; }} tabIndex={0} aria-label="История сообщений">
          <div className="dc-stream" key={current.id}>
            <div className="dc-day"><span />{current.time === "Вчера" ? "Вчера" : current.time === "Ср" ? "Среда" : "Сегодня"}<span /></div>
            {current.site && <article className="dc-entry dc-intro"><RoomMark motif={motif} roomId="leo"/><div className="dc-message"><div className="dc-byline"><b>Лев</b><time>10:38</time></div><p>Как там наш первый выпуск?</p></div></article>}
            <article className="dc-entry"><RoomMark motif={motif} roomId={current.speaker === "Майя" ? "maya" : current.speaker === "Лев" ? "leo" : "sonya"}/>
              <div className="dc-message"><div className="dc-byline"><b>{current.speaker}</b><time>{current.site ? "10:42" : current.time.includes(":") ? current.time : "16:15"}</time></div>
                <p>{current.opener}</p>
                {invitedChannel && <button type="button" className="fi-return" onClick={backToInvite}><ArrowLeft size={15}/>К приглашению в «Полевом эфире»</button>}
                {current.site && <>
                  <SiteCard onOpenSite={onOpenSite} />
                  <button type="button" className="dc-reaction" aria-label="Нравится" aria-pressed={Boolean(reacted[current.id])} onClick={() => setReacted(value => ({ ...value, [current.id]: !value[current.id] }))}><Heart size={13} fill={reacted[current.id] ? "currentColor" : "none"} /> {reacted[current.id] ? 3 : 2}</button>
                </>}
              </div>
            </article>
            {current.id === "air" && <article className="dc-entry dc-entry--sent"><RoomMark motif={motif} roomId="me"/><div className="dc-message"><div className="dc-byline"><b>Вы</b><time>10:45</time></div><p>Послушаю запись с мыса. Мы там тогда еле удержали микрофон на ветру!</p></div></article>}
            {current.id === "air" && <div className="dc-entry fi-entry">
              <RoomMark motif={motif} roomId="maya"/>
              <div className="dc-message"><div className="dc-byline"><b>Майя</b><time>10:47</time></div>
                <FoldInvitation joined={joined} expanded={expanded} onExpand={() => setExpanded(previous => !previous)} onJoin={acceptInvitation} onOpen={visitChannel}/>
              </div>
            </div>}
            <div className="dc-sent" role="log" aria-label="Новые сообщения">
              {(messages[current.id] ?? []).map(message => {
                const own = message.direction === "out";
                return <article className={"dc-entry" + (own ? " dc-entry--sent" : "")} key={message.id}>
                  <RoomMark motif={motif} roomId={own ? "me" : "maya"}/><div className="dc-message"><div className="dc-byline">
                    <b>{own ? "Вы" : "Майя"}</b>{message.time && <time>{message.time}</time>}{own && <Check size={12} aria-label="Добавлено в демо" />}
                  </div><p>{message.text}</p></div>
                </article>;
              })}
            </div>
          </div>
        </div>
        <div className="dc-compose-wrap"><form className="dc-composer" onSubmit={send}>
          <textarea rows={1} ref={editor} value={draft} aria-label="Текст сообщения" placeholder={isServer ? `Сообщение в # ${current.title}` : "Написать сообщение…"} onChange={event => setDrafts(value => ({ ...value, [current.id]: event.target.value }))} onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); send(); } }} />
          <button type="submit" disabled={!draft.trim()} aria-label="Добавить сообщение в демо"><ArrowUp size={18} strokeWidth={2.5} /></button>
        </form></div>
      </div>
      <dialog className="dc-call-dialog" ref={callDialog} aria-labelledby={callTitle} onClose={() => callTrigger.current?.focus()}
        onClick={event => {
          if (event.target !== callDialog.current) return;
          const bounds = callDialog.current.getBoundingClientRect();
          if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) callDialog.current.close();
        }}>
        <div className="dc-call-head"><span className="dc-call-mark"><Video size={22} /></span><button type="button" aria-label="Закрыть настройки звонков" onClick={() => callDialog.current?.close()}><X size={18} /></button></div>
        <h3 id={callTitle}>Звонки и видео</h3>
        <p>Участники «{current.title}» вымышлены. Камеру, микрофон и вывод звука можно настроить в действующем клиенте AltNet.</p>
        <a href="/admin#section/av-settings" target="_blank" rel="noopener noreferrer">Открыть настройки звука и видео в клиенте <ArrowUpRight size={16} /></a>
      </dialog>
    </section>
  );
}
