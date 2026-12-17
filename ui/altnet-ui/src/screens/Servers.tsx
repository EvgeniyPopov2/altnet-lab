import { isRecord } from "../core/records";
import { AttachmentCard, ConversationText, ReplyExcerpt } from "../components/conversation/MessageParts";
import { quoteIntoDraft } from "../components/conversation/quoteText";
import { Clapperboard, Paperclip, Quote, Reply, Send, Shield, X } from "lucide-react";
import "./channelConversation.css";
import { RoomMark } from "../design/MotifArt";
import { useEffect, useMemo, useRef, useState } from "react";
import type { ContactCapabilities, PrivacyProfile } from "../core/policy/types";
import { computeEsm } from "../core/policy/esm";
import { checkSendMessage, checkStartCall } from "../core/policy/decisions";
import { computeRtcPolicy } from "../core/policy/rtc";
import { SecurityCoach } from "../core/security/coach";
import { usePanicMode } from "../core/security/usePanicMode";
import { useVoiceVideoSettings } from "../core/settings/voiceVideo";
import { GuardedActionButton } from "../components/policy/GuardedActionButton";
import type { CallWindowModel } from "../components/rtc/CallWindow";
import VoiceAirRoom from "../components/rtc/VoiceAirRoom";
import { nativeVoiceRoom } from "../core/rtc/nativeVoice";
import { fileToCid, shortCid } from "../core/content/cid";
import { getBlob, putFile } from "../core/content/blobStore";
import { cdrSanitizeUpload, CdrError } from "../core/security/cdr";
import { pushSecurityEvent } from "../core/security/bus";


export type ServerItem = {
  id: string;
  title: string;
  callsign?: string;
  subtitle?: string;
  community?: import("../core/communities/directory").Community;
};

type ChannelKind = "text" | "wiki" | "files" | "voice";

type Role = "guest" | "member" | "mod" | "admin" | "owner";

type Channel = {
  id: string;
  kind: ChannelKind;
  title: string;
  desc?: string;
  minRole?: Role;
};

type ServerAttachment = {
  cid: string;
  name: string;
  mime: string;
  size: number;
};

type ChatMsg = {
  id: string;
  from: "me" | "them" | "sys";
  who: string;
  time: string;
  text: string;
  replyTo?: string;
  attachments?: ServerAttachment[];
};

type ChannelDraft = { text: string; replyTo?: string; files: ServerAttachment[] };
const emptyDraft: ChannelDraft = { text: "", files: [] };
const sampleArtworkId = "s_altdev_gen_artwork";

function excerpt(message: ChatMsg) {
  return message.text.trim() || message.attachments?.[0]?.name || "Вложение";
}

const ACCEPT_IMAGES = "image/png,image/jpeg,image/webp,image/gif";
const MAX_ATTACHMENTS_PER_MESSAGE = 4;
const MAX_SHELF_ITEMS = 200;




function nowHHMM(): string {
  const now = new Date();
  const hh = String(now.getHours()).padStart(2, "0");
  const mm = String(now.getMinutes()).padStart(2, "0");
  return `${hh}:${mm}`;
}

function fmtBytes(n: number): string {
  if (!Number.isFinite(n)) return "0 B";
  const u = ["B", "KB", "MB", "GB"];
  let v = n;
  let i = 0;
  while (v >= 1024 && i < u.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v.toFixed(i === 0 ? 0 : 1)} ${u[i]}`;
}

function isImageMime(mime: string): boolean {
  return /^image\//i.test(mime || "");
}

async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    // fail-silent
  }
}

function badgeClass(kind: "ok" | "warn" | "deny") {
  switch (kind) {
    case "ok":
      return "bg-emerald-500/15 border-emerald-500/30 text-emerald-200";
    case "warn":
      return "bg-amber-500/15 border-amber-500/30 text-amber-200";
    case "deny":
    default:
      return "bg-red-500/15 border-red-500/30 text-red-200";
  }
}

function Badge({
  kind,
  children,
  title,
}: {
  kind: "ok" | "warn" | "deny";
  children: React.ReactNode;
  title?: string;
}) {
  return (
    <span
      title={title}
      className={[
        "inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs",
        badgeClass(kind),
      ].join(" ")}
    >
      {children}
    </span>
  );
}

const ROLE_LEVEL: Record<Role, number> = {
  guest: 0,
  member: 1,
  mod: 2,
  admin: 3,
  owner: 4,
};

function roleLabel(r: Role): string {
  switch (r) {
    case "guest":
      return "Гость";
    case "member":
      return "Участник";
    case "mod":
      return "Модератор";
    case "admin":
      return "Админ";
    case "owner":
      return "Владелец";
    default:
      return r;
  }
}

function kindIcon(k: ChannelKind): string {
  switch (k) {
    case "text":
      return "#";
    case "wiki":
      return "📚";
    case "files":
      return "🗂️";
    case "voice":
      return "🔊";
    default:
      return "•";
  }
}

function seedChannels(serverId: string): Channel[] {
  // MVP: фиксированные каналы, роли — моки
  if (serverId === "mid") {
    return [
      { id: "ann", kind: "text", title: "announcements", desc: "Новости и правила", minRole: "guest" },
      { id: "gen", kind: "text", title: "general", desc: "Общий чат", minRole: "member" },
      { id: "voice", kind: "voice", title: "voice", desc: "Голосовой (мок)", minRole: "member" },
    ];
  }

  return [
    { id: "ann", kind: "text", title: "announcements", desc: "Правила, новости", minRole: "guest" },
    { id: "gen", kind: "text", title: "general", desc: "Общий чат", minRole: "member" },
    { id: "ops", kind: "text", title: "ops", desc: "Только модераторы", minRole: "mod" },
    { id: "wiki", kind: "wiki", title: "wiki", desc: "CRDT-вики (позже)", minRole: "member" },
    { id: "files", kind: "files", title: "files", desc: "CID-полка (позже)", minRole: "member" },
    { id: "voice", kind: "voice", title: "voice", desc: serverId === "altdev" ? "Голосовой канал" : "Голосовой (мок)", minRole: "member" },
  ];
}

function seedMessages(server: Pick<ServerItem, "id" | "title">, channels: Channel[]): Record<string, ChatMsg[]> {
  const base: Record<string, ChatMsg[]> = {};
  for (const ch of channels) {
    if (ch.kind !== "text") continue;

    if (server.id === "altdev" && ch.id === "gen") {
      base[ch.id] = [
        { id: "s_altdev_gen_intro", from: "sys", who: "Система", time: "10:00", text: "Пример переписки · мастерская сообщества" },
        { id: "s_altdev_gen_question", from: "them", who: "Майя", time: "10:12", text: "Какой знак берём для карточки AltNet?" },
        { id: sampleArtworkId, from: "me", who: "Вы", time: "10:14", replyTo: "s_altdev_gen_question",
          text: "Оставляем самолётик. Вот строка из задания:\n> Силуэт должен читаться даже на телефоне." },
      ];
      continue;
    }
    base[ch.id] = [
      {
        id: `s_${server.id}_${ch.id}_1`,
        from: "sys",
        who: "Система",
        time: "12:00",
        text: `Добро пожаловать в ${server.title} → #${ch.title}. (MVP: моки)`,
      },
      {
        id: `s_${server.id}_${ch.id}_2`,
        from: "them",
        who: "Alice",
        time: "12:03",
        text: "Тут будут каналы/права/CRDT журналы. Сейчас — UI + политика (fail-closed).",
      },
      {
        id: `s_${server.id}_${ch.id}_3`,
        from: "me",
        who: "Вы",
        time: "12:06",
        text: "Ок. Дальше делаем серверные каналы и голос (моки).",
      },
    ];
  }
  return base;
}

function canAccess(role: Role, ch: Channel): boolean {
  const min = ch.minRole ?? "guest";
  return ROLE_LEVEL[role] >= ROLE_LEVEL[min];
}

type FileShelfItem = ServerAttachment & {
  pinned?: boolean;
  addedAt: number;
};

function shelfKey(serverId: string): string {
  return `altnet.server.shelf.v1:${serverId}`;
}

function loadShelf(serverId: string): FileShelfItem[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(shelfKey(serverId));
    if (!raw) return [];
    const arr = JSON.parse(raw);
    if (!Array.isArray(arr)) return [];
    return arr
      .slice(0, MAX_SHELF_ITEMS)
      .filter(isRecord)
      .map(x => {
        const cid = typeof x?.cid === "string" ? x.cid : "";
        if (!cid) return null;
        return {
          cid,
          name: typeof x?.name === "string" ? x.name : "file",
          mime: typeof x?.mime === "string" ? x.mime : "application/octet-stream",
          size: typeof x?.size === "number" ? x.size : 0,
          pinned: !!x?.pinned,
          addedAt: typeof x?.addedAt === "number" ? x.addedAt : Date.now(),
        } as FileShelfItem;
      })
      .filter(Boolean) as FileShelfItem[];
  } catch {
    return [];
  }
}

function saveShelf(serverId: string, items: FileShelfItem[]): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(shelfKey(serverId), JSON.stringify(items));
  } catch {
    // ignore
  }
}

export default function Servers({
  profile,
  server,
  channelLink,
  onChannelLinkHandled,
  onStartCall,
  onOpenVoiceVideoSettings,
  onOpenSite,
  onVideo,
}: {
  profile: PrivacyProfile;
  server: ServerItem;
  channelLink?: { serverId: string; channelId: string } | null;
  onChannelLinkHandled?: () => void;
  onStartCall: (call: CallWindowModel) => void;
  onOpenVoiceVideoSettings?: () => void;
  onVideo?: () => void;
  onOpenSite?: (address: string, trigger: HTMLButtonElement) => void;
}) {
  const [panic, setPanic] = usePanicMode();

  // Пока реальные состояния безопасности не подключены, действия закрыты.
  const e2eReady = false;
  const anonPathReady = false;
  const hasTurnAllowList = false;
  const [vv] = useVoiceVideoSettings(profile);
  // Вложения в текстовый канал (CID, через CDR)
  const [busyChannels, setBusyChannels] = useState<Record<string, boolean>>({});
  const attachInputRef = useRef<HTMLInputElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const historyRef = useRef<HTMLDivElement>(null);
  const [sampleArtwork, setSampleArtwork] = useState<ServerAttachment>();

  // Файловая полка (CID) — сохраняем метаданные в localStorage (без blob).
  const [shelfItems, setShelfItems] = useState<FileShelfItem[]>(() => loadShelf(server.id));
  const [shelfBusy, setShelfBusy] = useState(false);
  const shelfInputRef = useRef<HTMLInputElement | null>(null);

  // Роль пользователя в этом сервере (мок)
  const [myRole, setMyRole] = useState<Role>("member");
  const [showLocked, setShowLocked] = useState(true);

  // Капабилити сервера (пока мок: в будущем это будет из профиля/ТАЛ/объявления сервера)
  const caps: ContactCapabilities = useMemo(() => {
    switch (server.id) {
      case "cheb":
        return { contactId: `sv:${server.id}`, supportsAnon: true, supportsFast: false };
      case "mid":
        return { contactId: `sv:${server.id}`, supportsAnon: false, supportsFast: true };
      default:
        return { contactId: `sv:${server.id}`, supportsAnon: true, supportsFast: true };
    }
  }, [server.id]);

  const esm = useMemo(() => computeEsm(profile, caps), [profile, caps]);

  const channels = useMemo(() => seedChannels(server.id), [server.id]);
  const [channelId, setChannelId] = useState<string>(() => channels[0]?.id ?? "gen");
  const [channelsOpen, setChannelsOpen] = useState(false);
  const channelToggle = useRef<HTMLButtonElement>(null);

  const selectedChannel = useMemo(() => {
    return channels.find((c) => c.id === channelId) ?? channels[0];
  }, [channels, channelId]);

  const [drafts, setDrafts] = useState<Record<string, ChannelDraft>>({});
  const draftKey = server.id + "/" + channelId;
  const { text: draft, files: pendingAttachments, replyTo } = drafts[draftKey] ?? emptyDraft;
  const attachBusy = Boolean(busyChannels[draftKey]);
  function updateDraft(change: (value: ChannelDraft) => ChannelDraft) {
    setDrafts(current => ({ ...current, [draftKey]: change(current[draftKey] ?? emptyDraft) }));
  }

  const [messagesByCh, setMessagesByCh] = useState<Record<string, ChatMsg[]>>(() => seedMessages(server, channels));

  const activeServer = useRef(server.id);
  // При смене сервера — сбросить состояние
  useEffect(() => {
    if (server.id === activeServer.current) return;
    activeServer.current = server.id;
    const chs = channels;
    setChannelId(chs[0]?.id ?? "gen");
    setChannelsOpen(false);
    setMessagesByCh(seedMessages({ id: server.id, title: server.title }, chs));
    setShelfItems(loadShelf(server.id));
    setShelfBusy(false);
  }, [server.id, server.title, channels]);

  useEffect(() => {
    if (!channelLink || channelLink.serverId !== server.id) return;
    const target = channels.find(channel => channel.id === channelLink.channelId);
    if (target && canAccess(myRole, target)) {
      setChannelId(target.id);
      setChannelsOpen(false);
    }
    onChannelLinkHandled?.();
  }, [channelLink, channels, myRole, onChannelLinkHandled, server.id]);


  const channelMessageCount = messagesByCh[selectedChannel?.id ?? ""]?.length;
  // Прокручиваем только историю канала; положение общего окна не меняется.
  useEffect(() => {
    const pane = historyRef.current;
    if (pane) pane.scrollTop = pane.scrollHeight;
  }, [selectedChannel, channelMessageCount]);

  const showSample = server.id === "altdev" && channelId === "gen" && selectedChannel && canAccess(myRole, selectedChannel);
  useEffect(() => {
    if (!showSample || sampleArtwork) return;
    const abort = new AbortController();
    void (async () => {
      const response = await fetch("/altnet-logo.png", { mode: "same-origin", credentials: "omit", redirect: "error", signal: abort.signal });
      if (!response.ok) return;
      const image = await response.blob();
      if (image.type !== "image/png") return;
      const file = new File([image], "Знак AltNet.png", { type: image.type });
      const cid = await fileToCid(file);
      if (abort.signal.aborted) return;
      if (!getBlob(cid)) putFile(cid, file);
      setSampleArtwork({ cid, name: file.name, mime: file.type, size: file.size });
    })().catch(() => { /* Текст примера доступен и без локальной иллюстрации. */ });
    return () => abort.abort();
  }, [showSample, sampleArtwork]);

  const e2eBadge = e2eReady ? (
    <Badge kind="ok" title="Сквозное шифрование установлено">
      🔒 E2E
    </Badge>
  ) : (
    <Badge kind="deny" title="Без E2E отправка/звонки запрещены (fail-closed)">
      ⛔ E2E
    </Badge>
  );

  const sessionBadge = esm.commonPath ? (
    <Badge kind={esm.family === "anon" ? "warn" : "ok"} title={esm.reason}>
      {esm.family === "anon" ? "🕶️" : "⚡"} Маршрут (мок): {esm.family.toUpperCase()}
      {esm.compat ? " (compat)" : ""}
    </Badge>
  ) : (
    <Badge kind="deny" title={esm.reason}>
      ⛔ Нет пути
    </Badge>
  );

  const nativeVoice = nativeVoiceRoom(window.location, window.altNetVoice, profile, server.id, selectedChannel?.id ?? "");
  const roleBadge = (
    <Badge kind="ok" title="Роль влияет на видимость каналов (мок)">
      👤 {roleLabel(myRole)}
    </Badge>
  );

  const panicBadge = panic ? (
    <button
      type="button"
      onClick={() => setPanic(false)}
      className="inline-flex items-center gap-1 rounded-full border border-red-500/30 bg-red-500/15 px-2.5 py-1 text-xs text-red-200 hover:bg-red-500/20"
      title="Паника включена: сетевые действия блокируются. Нажмите, чтобы выключить."
    >
      🛑 Паника
    </button>
  ) : null;

  // Превью-проверка звонков в голосовом канале
  // (нужно для disabled-state кнопок + popover "почему заблокировано")
  const voiceCallPreview = useMemo(() => {
    const ch = selectedChannel;
    if (!ch || ch.kind !== "voice") {
      return {
        ok: false as const,
        code: "NO_CHANNEL",
        title: "Канал не выбран",
        message: "Выберите голосовой канал, чтобы начать звонок.",
      };
    }
    if (!canAccess(myRole, ch)) {
      return {
        ok: false as const,
        code: "NO_PERMISSION",
        title: "Нет доступа к каналу",
        message: `Нужна роль: ${roleLabel(ch.minRole ?? "guest")} (текущая: ${roleLabel(myRole)}).`,
        details: [
          "Попросите администратора повысить роль (мок).",
          "Либо выберите другой канал.",
        ],
      };
    }
    if (panic) {
      return {
        ok: false as const,
        code: "PANIC_MODE",
        title: "Действие заблокировано",
        message: "Паника включена: звонок заблокирован (fail-closed).",
        details: ["Выключите «Панику», чтобы продолжить."],
      };
    }
    return checkStartCall({
      kind: "voice",
      localProfile: profile,
      contact: caps,
      e2eReady,
      anonPathReady,
      hasTurnAllowList,
      allowVideoInAnon: vv.allowVideoInAnon,
    });
  }, [
    selectedChannel,
    myRole,
    panic,
    profile,
    caps,
    e2eReady,
    anonPathReady,
    hasTurnAllowList,
    vv.allowVideoInAnon,
  ]);

  const videoCallPreview = useMemo(() => {
    const ch = selectedChannel;
    if (!ch || ch.kind !== "voice") {
      return {
        ok: false as const,
        code: "NO_CHANNEL",
        title: "Канал не выбран",
        message: "Выберите голосовой канал, чтобы начать звонок.",
      };
    }
    if (!canAccess(myRole, ch)) {
      return {
        ok: false as const,
        code: "NO_PERMISSION",
        title: "Нет доступа к каналу",
        message: `Нужна роль: ${roleLabel(ch.minRole ?? "guest")} (текущая: ${roleLabel(myRole)}).`,

        details: [
          "Попросите администратора повысить роль (мок).",
          "Либо выберите другой канал.",
        ],
      };
    }
    if (panic) {
      return {
        ok: false as const,
        code: "PANIC_MODE",
        title: "Действие заблокировано",
        message: "Паника включена: звонок заблокирован (fail-closed).",
        details: ["Выключите «Панику», чтобы продолжить."],
      };
    }
    return checkStartCall({
      kind: "video",
      localProfile: profile,
      contact: caps,
      e2eReady,
      anonPathReady,
      hasTurnAllowList,
      allowVideoInAnon: vv.allowVideoInAnon,
    });
  }, [
    selectedChannel,
    myRole,
    panic,
    profile,
    caps,
    e2eReady,
    anonPathReady,
    hasTurnAllowList,
    vv.allowVideoInAnon,
  ]);

  function denyByUi(reason: string) {
    SecurityCoach.deniedByPolicy({
      ok: false,
      code: "PANIC_MODE",
      title: "Действие заблокировано",
      message: reason,
      details: ["Выключите «Панику», чтобы продолжить."],
    });
  }

  function denyNoAccess(ch: Channel) {
    const min = ch.minRole ?? "guest";
    SecurityCoach.deniedByPolicy({
      ok: false,
      code: "NO_PERMISSION",
      title: "Нет доступа к каналу",
      message: `Канал «${ch.title}» доступен только для роли: ${roleLabel(min)} (и выше).`,
      details: ["В MVP роли — моки. Позже тут будут реальные права сервера."],
    });
  }

  function onSelectChannel(ch: Channel) {
    if (!canAccess(myRole, ch)) {
      denyNoAccess(ch);
      return;
    }
    setChannelId(ch.id);
    setChannelsOpen(false);
    if (channelToggle.current?.getClientRects().length) channelToggle.current.focus({ preventScroll: true });
  }

  function commitShelf(next: FileShelfItem[]) {
    setShelfItems(next);
    saveShelf(server.id, next);
  }

  async function addMessageAttachments(files: FileList | null) {
    if (!files || files.length === 0) return;
    if (!selectedChannel || selectedChannel.kind !== "text") return;

    if (!canAccess(myRole, selectedChannel)) {
      denyNoAccess(selectedChannel);
      return;
    }

    if (panic) {
      denyByUi("Паника включена: прикрепление файлов заблокировано (fail-closed).");
      return;
    }

    const decision = checkSendMessage({
      localProfile: profile,
      contact: caps,
      e2eReady,
      anonPathReady,
    });

    if (!decision.ok) {
      SecurityCoach.deniedByPolicy(decision);
      return;
    }

    const existing = pendingAttachments.length;
    if (existing >= MAX_ATTACHMENTS_PER_MESSAGE) {
      pushSecurityEvent({
        severity: "warning",
        code: "ATTACH_LIMIT",
        title: "Лимит вложений",
        message: `В одном сообщении можно прикрепить до ${MAX_ATTACHMENTS_PER_MESSAGE} файлов.`,
        ttlMs: 8000,
      });
      return;
    }

    setBusyChannels(current => ({ ...current, [draftKey]: true }));
    try {
      const next: ServerAttachment[] = [];
      for (const file of Array.from(files)) {
        if (existing + next.length >= MAX_ATTACHMENTS_PER_MESSAGE) break;

        try {
          const res = await cdrSanitizeUpload(file);
          const cleaned = res.file;
          const cid = await fileToCid(cleaned);
          putFile(cid, cleaned);

          next.push({
            cid,
            name: cleaned.name,
            mime: cleaned.type || file.type || "application/octet-stream",
            size: cleaned.size,
          });
        } catch (e) {
          const reason =
            e instanceof CdrError ? e.message : "Файл заблокирован политикой безопасности.";
          pushSecurityEvent({
            severity: "warning",
            code: "CDR_BLOCKED",
            title: "Вложение заблокировано",
            message: `${file.name}: ${reason}`,
            details: [
              "MVP: разрешаем только изображения (PNG/JPEG/WEBP/GIF) и пересохраняем их (CDR).",
              "Остальные типы блокируются (fail-closed).",
            ],
            ttlMs: 12000,
          });
        }
      }

      if (next.length > 0) {
        updateDraft(current => {
          const merged = [...current.files];
          for (const a of next) {
            if (!merged.some((x) => x.cid === a.cid)) merged.push(a);
          }
          return { ...current, files: merged.slice(0, MAX_ATTACHMENTS_PER_MESSAGE) };
        });
      }
    } finally {
      setBusyChannels(current => ({ ...current, [draftKey]: false }));
    }
  }

  async function addShelfFiles(files: FileList | null) {
    if (!files || files.length === 0) return;
    if (!selectedChannel || selectedChannel.kind !== "files") return;

    if (!canAccess(myRole, selectedChannel)) {
      denyNoAccess(selectedChannel);
      return;
    }

    if (panic) {
      denyByUi("Паника включена: загрузка файлов заблокирована (fail-closed).");
      return;
    }

    const decision = checkSendMessage({
      localProfile: profile,
      contact: caps,
      e2eReady,
      anonPathReady,
    });

    if (!decision.ok) {
      SecurityCoach.deniedByPolicy(decision);
      return;
    }

    if (shelfItems.length >= MAX_SHELF_ITEMS) {
      pushSecurityEvent({
        severity: "warning",
        code: "SHELF_LIMIT",
        title: "Лимит файловой полки",
        message: `Лимит: до ${MAX_SHELF_ITEMS} файлов в полке (MVP).`,
        ttlMs: 9000,
      });
      return;
    }

    setShelfBusy(true);
    try {
      const added: FileShelfItem[] = [];
      for (const file of Array.from(files)) {
        if (shelfItems.length + added.length >= MAX_SHELF_ITEMS) break;

        try {
          const res = await cdrSanitizeUpload(file);
          const cleaned = res.file;
          const cid = await fileToCid(cleaned);
          putFile(cid, cleaned);

          added.push({
            cid,
            name: cleaned.name,
            mime: cleaned.type || file.type || "application/octet-stream",
            size: cleaned.size,
            pinned: false,
            addedAt: Date.now(),
          });
        } catch (e) {
          const reason =
            e instanceof CdrError ? e.message : "Файл заблокирован политикой безопасности.";
          pushSecurityEvent({
            severity: "warning",
            code: "CDR_BLOCKED",
            title: "Файл заблокирован",
            message: `${file.name}: ${reason}`,
            details: [
              "MVP: разрешаем только изображения (PNG/JPEG/WEBP/GIF) и пересохраняем их (CDR).",
              "Остальные типы блокируются (fail-closed).",
            ],
            ttlMs: 12000,
          });
        }
      }

      if (added.length > 0) {
        commitShelf(
          [...shelfItems, ...added]
            .reduce((acc: FileShelfItem[], item) => {
              if (!acc.some((x) => x.cid === item.cid)) acc.push(item);
              return acc;
            }, [])
            .slice(0, MAX_SHELF_ITEMS)
        );
      }
    } finally {
      setShelfBusy(false);
      if (shelfInputRef.current) shelfInputRef.current.value = "";
    }
  }

  function togglePin(cid: string) {
    commitShelf(shelfItems.map((i) => (i.cid === cid ? { ...i, pinned: !i.pinned } : i)));
  }

  function removeFromShelf(cid: string) {
    const it = shelfItems.find((x) => x.cid === cid);
    if (it?.pinned) {
      pushSecurityEvent({
        severity: "warning",
        code: "PINNED_IMMUTABLE",
        title: "Пин защищает файл",
        message: "Снимите «пин», чтобы удалить файл из полки.",
        ttlMs: 9000,
      });
      return;
    }
    commitShelf(shelfItems.filter((x) => x.cid !== cid));
  }

  function clearShelf() {
    const pinned = shelfItems.filter((x) => x.pinned);
    if (pinned.length > 0) {
      pushSecurityEvent({
        severity: "warning",
        code: "PINNED_IMMUTABLE",
        title: "Нельзя очистить полку",
        message: "В полке есть закреплённые (pinned) файлы. Снимите пины и повторите.",
        ttlMs: 10000,
      });
      return;
    }
    commitShelf([]);
  }


  function onSend() {
    if (!selectedChannel || selectedChannel.kind !== "text") return;

    if (!canAccess(myRole, selectedChannel)) {
      denyNoAccess(selectedChannel);
      return;
    }

    if (panic) {
      denyByUi("Паника включена: отправка заблокирована (fail-closed).");
      return;
    }

    const decision = checkSendMessage({
      localProfile: profile,
      contact: caps,
      e2eReady,
      anonPathReady,
    });

    if (!decision.ok) {
      SecurityCoach.deniedByPolicy(decision);
      return;
    }

    const text = draft.trim();
    if (text.length === 0 && pendingAttachments.length === 0) return;

    setMessagesByCh((prev) => {
      const curr = prev[selectedChannel.id] ?? [];
      const msg: ChatMsg = {
        id: `m-${Date.now()}`,
        from: "me",
        who: "Вы",
        time: nowHHMM(),
        text,
        replyTo,
        attachments: pendingAttachments.length ? pendingAttachments : undefined,
      };
      return { ...prev, [selectedChannel.id]: [...curr, msg] };
    });

    updateDraft(() => emptyDraft);
  }


  function onCall(kind: "voice" | "video") {
    if (!selectedChannel || selectedChannel.kind !== "voice") return;

    if (!canAccess(myRole, selectedChannel)) {
      denyNoAccess(selectedChannel);
      return;
    }

    if (panic) {
      denyByUi("Паника включена: звонки заблокированы (fail-closed).");
      return;
    }

    const decision = checkStartCall({
      kind,
      localProfile: profile,
      contact: caps,
      e2eReady,
      anonPathReady,
      hasTurnAllowList,
      allowVideoInAnon: vv.allowVideoInAnon,
    });

    if (!decision.ok) {
      SecurityCoach.deniedByPolicy(decision);
      return;
    }

    onStartCall({
      kind,
      title: `${server.title} · ${selectedChannel.title}`,
      policy: {
        esm: decision.esm,
        rtc: decision.rtc ?? computeRtcPolicy(decision.esm),
      },
      group: true,
      participants: [{ id: "me", name: "Вы", callsign: "me", label: roleLabel(myRole) }],
    });
  }

  const visibleChannels = useMemo(() => {
    return showLocked ? channels : channels.filter((c) => canAccess(myRole, c));
  }, [channels, showLocked, myRole]);

  const textMsgs = selectedChannel?.kind === "text" && activeServer.current === server.id ? messagesByCh[selectedChannel.id] ?? [] : [];
  const messagesById = new Map(textMsgs.map(message => [message.id, message]));
  const replySource = replyTo ? messagesById.get(replyTo) : undefined;
  function messageDomId(id: string) { return "channel-message:" + draftKey + ":" + id; }
  function jumpTo(id: string) {
    const target = document.getElementById(messageDomId(id));
    if (!target || !historyRef.current?.contains(target)) return;
    target.focus({ preventScroll: true });
    target.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "instant" });
  }

  return (
    <div className="altnet-server h-full min-h-0 flex flex-col gap-4" data-channel-kind={selectedChannel?.kind}>
      {/* Заголовок сервера */}
      <div className="rounded-2xl border border-white/10 bg-white/5 px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="altnet-conversation-heading">
            {server.callsign && <RoomMark motif="callsign" roomId={server.callsign} />}
            <div className="min-w-0">
              <div className="text-white/90 font-semibold">{server.title}</div>
              {selectedChannel?.kind === "text" ? <div className="cc-channel-line">
                <span>#{selectedChannel.title}</span>{showSample && <small>Пример</small>}
              </div> : server.subtitle && <div className="text-xs text-white/60">{server.subtitle}</div>}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {selectedChannel?.kind === "text" ? <details className="cc-status">
              <summary title="Статус канала" aria-label="Статус канала"><Shield size={16}/><span>Режим канала</span></summary>
              <div>{panicBadge}{e2eBadge}{sessionBadge}{roleBadge}</div>
            </details> : <>{panicBadge}{nativeVoice ? <Badge kind="ok" title="Канал голосовой связи для двух участников">Личный звонок</Badge> : <>{e2eBadge}{sessionBadge}</>}{roleBadge}</>}
            <button type="button" ref={channelToggle} className="altnet-channel-toggle"
              aria-expanded={channelsOpen} aria-controls="altnet-server-channels" onClick={() => setChannelsOpen(!channelsOpen)}>
              {channelsOpen ? "К каналу" : "Каналы сервера"}
            </button>
          </div>
        </div>
      </div>

      {/* Две колонки: каналы / контент */}
      <div className="altnet-server-body flex-1 min-h-0 flex gap-4 overflow-hidden" data-choosing-channel={channelsOpen}>
        <aside id="altnet-server-channels" className="w-[260px] shrink-0 rounded-2xl border border-white/10 bg-white/5 flex flex-col min-h-0">
          <div className="px-4 py-3 border-b border-white/10">
            <div className="text-sm font-semibold text-white/90">Каналы</div>
            <div className="text-xs text-white/60 mt-0.5">Видимость зависит от роли (мок)</div>
          </div>

          <div className="flex-1 min-h-0 overflow-y-auto p-2 space-y-1">
            {onVideo && <button type="button" className="an-text-action px-3" data-server-video onClick={onVideo}>
              <Clapperboard size={17}/> Видео · #{server.id}
            </button>}
            {visibleChannels.map((ch) => {
              const allowed = canAccess(myRole, ch);
              const active = selectedChannel?.id === ch.id;
              return (
                <button
                  key={ch.id}
                  type="button"
                  aria-current={active ? "page" : undefined}
                  onClick={() => onSelectChannel(ch)}
                  className={[
                    "w-full text-left rounded-xl px-3 py-2 border transition",
                    active ? "bg-indigo-600/20 border-indigo-400/20" : "bg-transparent border-transparent hover:bg-white/5 hover:border-white/10",
                    allowed ? "text-white/90" : "text-white/40 opacity-70",
                  ].join(" ")}
                  title={allowed ? ch.desc : `Нет доступа (нужна роль: ${roleLabel(ch.minRole ?? "guest")})`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="min-w-0">
                      <div className="text-sm font-semibold truncate">
                        <span className="text-white/60 mr-2">{kindIcon(ch.kind)}</span>
                        {ch.title}
                      </div>
                      {ch.desc && <div className="text-xs text-white/50 truncate mt-0.5">{ch.desc}</div>}
                    </div>
                    {!allowed && <div className="text-xs">🔒</div>}
                  </div>
                </button>
              );
            })}
          </div>

          <div className="px-4 py-3 border-t border-white/10">
            <div className="text-xs text-white/60">Вы: {roleLabel(myRole)}</div>
          </div>
        </aside>

        <section className="flex-1 min-w-0 min-h-0 flex flex-col gap-4 overflow-hidden">
          {/* Заголовок канала */}
          {selectedChannel && selectedChannel.kind !== "text" && (
            <div className="rounded-2xl border border-white/10 bg-white/5 px-4 py-3">
              <div className="flex items-center justify-between gap-2">
                <div className="min-w-0">
                  <div className="text-white/90 font-semibold truncate">
                    {kindIcon(selectedChannel.kind)} {selectedChannel.title}
                  </div>
                  {selectedChannel.desc && <div className="text-xs text-white/60 truncate">{selectedChannel.desc}</div>}
                </div>

                {selectedChannel.kind === "voice" && (
                  <div className="flex items-center gap-2">
                    {!nativeVoice && <><GuardedActionButton
                      icon="📞"
                      title="Голосовой звонок (групповой)"
                      decision={voiceCallPreview}
                      onAllowed={() => onCall("voice")}

                    />
                    <GuardedActionButton
                      icon="🎥"
                      title="Видео (групповой)"
                      decision={videoCallPreview}
                      onAllowed={() => onCall("video")}
                    /></>}
                    <button
                      type="button"
                      onClick={() => onOpenVoiceVideoSettings?.()}
                      disabled={!onOpenVoiceVideoSettings}
                      className="inline-flex items-center justify-center rounded-lg border border-white/10 bg-white/10 text-white/90 hover:bg-white/20 disabled:opacity-60 disabled:cursor-not-allowed h-9 w-9"
                      title="Голос и видео"
                    >
                      ⚙️
                    </button>

                  </div>
                )}
              </div>
            </div>
          )}

          {/* Контент */}
          {selectedChannel?.kind === "text" && canAccess(myRole, selectedChannel) && (
            <>
              <div className="cc-history" ref={historyRef} role="region" aria-label={"Переписка канала #" + selectedChannel.title}>
                <div className="cc-history-inner">
                  {textMsgs.map(m => {
                    const source = m.replyTo ? messagesById.get(m.replyTo) : undefined;
                    const files = m.attachments ?? (m.id === sampleArtworkId && sampleArtwork ? [sampleArtwork] : []);
                    return <article className="cc-entry" key={m.id} id={messageDomId(m.id)} tabIndex={-1} data-from={m.from} aria-label={m.who + ", " + m.time}>
                      <header><b>{m.who}</b><time>{m.time}</time>
                        {m.from !== "sys" && <span className="cc-tools">
                          <button type="button" title="Ответить" aria-label={"Ответить — " + m.who}
                            onClick={() => { updateDraft(value => ({ ...value, replyTo: m.id })); inputRef.current?.focus(); }}><Reply size={15}/></button>
                          {m.text.trim() && <button type="button" title="Цитировать" aria-label={"Цитировать — " + m.who}
                            onClick={() => { updateDraft(value => ({ ...value, text: quoteIntoDraft(value.text, m.text) })); inputRef.current?.focus(); }}><Quote size={15}/></button>}
                        </span>}
                      </header>
                      {m.replyTo && <ReplyExcerpt author={source?.who} text={source ? excerpt(source) : "Исходное сообщение недоступно"} onJump={source && (() => jumpTo(source.id))}/>}
                      <ConversationText text={m.text} onOpenSite={onOpenSite}/>
                      {files.map(file => <AttachmentCard key={file.cid} attachment={file} onCopy={() => void copyText(file.cid)}/>)}
                    </article>;
                  })}
                </div>
              </div>
              <div className="cc-composer">
                {replyTo && <div className="cc-reply-draft"><ReplyExcerpt author={replySource?.who} text={replySource ? excerpt(replySource) : "Исходное сообщение недоступно"}
                  onJump={replySource && (() => jumpTo(replySource.id))}/><button type="button" title="Отменить ответ" aria-label="Отменить ответ" onClick={() => { updateDraft(value => ({ ...value, replyTo: undefined })); inputRef.current?.focus(); }}><X size={16}/></button></div>}
                {pendingAttachments.map(file => <AttachmentCard key={file.cid} attachment={file} onCopy={() => void copyText(file.cid)}
                  onRemove={() => updateDraft(value => ({ ...value, files: value.files.filter(item => item.cid !== file.cid) }))}/>)}
                <div className="cc-write-row">
                  <input key={draftKey} ref={attachInputRef} type="file" multiple accept={ACCEPT_IMAGES} hidden
                    onChange={event => { void addMessageAttachments(event.target.files); event.target.value = ""; }}/>
                  <button className="cc-attach" type="button" disabled={attachBusy} onClick={() => attachInputRef.current?.click()}
                    title="Прикрепить изображение (CDR, метаданные удаляются)" aria-label="Прикрепить изображение"><Paperclip size={18}/></button>
                  <textarea ref={inputRef} value={draft} aria-label="Текст сообщения в канале" placeholder="Написать сообщение…" rows={1}
                    onChange={event => { const text = event.target.value; updateDraft(value => ({ ...value, text })); }}/>
                  <button type="button" className="cc-send" title="Отправить" aria-label="Отправить" onClick={onSend}
                    disabled={(!draft.trim() && !pendingAttachments.length) || attachBusy}><Send size={16}/><span>Отправить</span></button>
                </div>
                {!e2eReady && <small>Локальный черновик · отправка без E2E заблокирована</small>}
              </div>
            </>
          )}

          {selectedChannel?.kind === "voice" && (
            <VoiceAirRoom key={server.id + ":" + selectedChannel.id + ":" + profile + ":" + panic + ":" + myRole}
              server={server.title} channel={selectedChannel.title} callsign={server.callsign} native={nativeVoice} profile={profile}
              panic={panic} allowed={canAccess(myRole, selectedChannel)}/>
          )}

          {selectedChannel?.kind === "wiki" && (
            <div className="flex-1 min-h-0 overflow-y-auto rounded-2xl border border-white/10 bg-white/5 p-4 text-white/80">
              <div className="text-sm font-semibold text-white/90">Вики (CRDT) — позже</div>
              <div className="mt-2 text-sm text-white/70">
                Здесь будет совместное редактирование (CRDT), права на страницы и история изменений.
              </div>
            </div>
          )}

          {selectedChannel?.kind === "files" && (
            <div className="flex-1 min-h-0 overflow-y-auto rounded-2xl border border-white/10 bg-white/5 p-4 text-white/80">
              <input
                ref={shelfInputRef}
                type="file"
                multiple
                accept={ACCEPT_IMAGES}
                className="hidden"
                onChange={(e) => void addShelfFiles(e.target.files)}
              />

              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="text-sm font-semibold text-white/90">Файловая полка (CID) — MVP</div>
                  <div className="mt-2 text-sm text-white/70">
                    Загрузка → CDR (удаляем метаданные) → CID от очищенного файла. Неподдерживаемые форматы блокируются
                    (fail-closed).
                  </div>
                  <div className="mt-2 text-xs text-white/60">
                    Превью держим только в памяти (blob store). После перезагрузки страницы останутся CID и метаданные.
                  </div>
                </div>

                <div className="flex items-center gap-2 shrink-0">
                  <button
                    type="button"
                    onClick={() => shelfInputRef.current?.click()}
                    className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-semibold disabled:opacity-60"
                    disabled={shelfBusy}
                    title="Загрузить изображения"
                  >
                    + Загрузить
                  </button>
                  <button
                    type="button"
                    onClick={clearShelf}
                    className="px-3 py-1.5 rounded-lg bg-white/10 hover:bg-white/20 text-white/90 text-sm disabled:opacity-60"
                    disabled={shelfItems.length === 0}
                    title="Очистить полку (кроме pinned)"
                  >
                    Очистить
                  </button>
                </div>
              </div>

              <div className="mt-4 space-y-2">
                {shelfItems.length === 0 ? (
                  <div className="text-sm text-white/60">Пока пусто. Нажмите «Загрузить».</div>
                ) : (
                  shelfItems
                    .slice()
                    .sort((a, b) => b.addedAt - a.addedAt)
                    .map((it) => {
                      const blob = getBlob(it.cid);
                      const img = isImageMime(it.mime);

                      return (
                        <div
                          key={it.cid}
                          className="rounded-xl border border-white/10 bg-white/5 px-3 py-2 flex items-start justify-between gap-3"
                        >
                          <div className="flex items-start gap-3 min-w-0">
                            {img && blob?.url ? (
                              <img
                                src={blob.url}
                                alt={it.name}
                                className="h-12 w-12 object-cover rounded-lg border border-white/10"
                              />
                            ) : (
                              <div className="h-12 w-12 rounded-lg border border-white/10 bg-white/10 flex items-center justify-center text-white/70">
                                📎
                              </div>
                            )}

                            <div className="min-w-0">
                              <div className="text-sm text-white/90 truncate">{it.name}</div>
                              <div className="text-xs text-white/60 truncate">
                                {shortCid(it.cid)} · {fmtBytes(it.size)}{it.pinned ? " · 📌 pinned" : ""}
                              </div>
                            </div>
                          </div>

                          <div className="flex items-center gap-2 shrink-0">
                            <button
                              type="button"
                              onClick={() => void copyText(it.cid)}
                              className="px-2 py-1 rounded-lg bg-white/10 hover:bg-white/20 text-xs text-white/80"
                              title="Скопировать CID"
                            >
                              CID
                            </button>

                            {blob?.url && (
                              <a
                                href={blob.url}
                                download={it.name}
                                className="px-2 py-1 rounded-lg bg-white/10 hover:bg-white/20 text-xs text-white/80"
                                title="Скачать"
                              >
                                ⬇
                              </a>
                            )}

                            <button
                              type="button"
                              onClick={() => togglePin(it.cid)}
                              className="px-2 py-1 rounded-lg bg-white/10 hover:bg-white/20 text-xs text-white/80"
                              title={it.pinned ? "Снять пин" : "Закрепить (pin)"}
                            >
                              {it.pinned ? "📌" : "📍"}
                            </button>

                            <button
                              type="button"
                              onClick={() => removeFromShelf(it.cid)}
                              className="px-2 py-1 rounded-lg bg-white/10 hover:bg-white/20 text-xs text-white/80"
                              title={it.pinned ? "Pinned: сначала снимите пин" : "Удалить"}
                            >
                              ✕
                            </button>
                          </div>
                        </div>
                      );
                    })
                )}
              </div>
            </div>
          )}

        </section>
      </div>

      {/* Моки-переключатели для проверки политики */}
      <details className="rounded-2xl border border-white/10 bg-white/5 p-4">
        <summary className="cursor-pointer text-sm text-white/80">Моки (для разработки)</summary>
        <div className="mt-3 grid sm:grid-cols-2 gap-3 text-sm">
          <p className="sm:col-span-2 text-white/70">
            Защищённая сессия и сетевой путь ещё не подключены. Отправка и звонки заблокированы.
          </p>
          <div className="sm:col-span-2 flex items-center justify-between gap-3 rounded-xl border border-white/10 bg-white/5 px-3 py-2">
            <div className="text-sm text-white/80">
              Видео в Anon: <span className="font-semibold text-white">{vv.allowVideoInAnon ? "разрешено" : "выключено"}</span>
            </div>
            <button
              type="button"
              onClick={() => onOpenVoiceVideoSettings?.()}
              className="px-3 py-1.5 rounded-lg bg-white/10 hover:bg-white/20 text-white/90 text-sm"
              disabled={!onOpenVoiceVideoSettings}
              title="Открыть настройки микрофона/видео"
            >
              ⚙️ Голос и видео
            </button>
          </div>

          <label className="flex items-center gap-2">
            <span className="text-white/70">Моя роль:</span>
            <select
              value={myRole}
              onChange={e => {
                const role = e.target.value as Role;
                setMyRole(role);
                if (selectedChannel && !canAccess(role, selectedChannel)) {
                  const accessible = channels.find(channel => canAccess(role, channel));
                  if (accessible) setChannelId(accessible.id);
                }
              }}
              className="rounded-lg bg-white/5 border border-white/10 px-2 py-1 text-sm"
            >
              <option value="guest">Гость</option>
              <option value="member">Участник</option>
              <option value="mod">Модератор</option>
              <option value="admin">Админ</option>
              <option value="owner">Владелец</option>
            </select>
          </label>

          <label className="flex items-center gap-2">
            <input type="checkbox" checked={showLocked} onChange={(e) => setShowLocked(e.target.checked)} />
            <span>Показывать закрытые каналы</span>
          </label>
        </div>
        <div className="mt-3 text-xs text-white/60">
          Эти переключатели имитируют сигналы TAL/crypto и права. В проде их не будет.
        </div>
      </details>
    </div>
  );
}
