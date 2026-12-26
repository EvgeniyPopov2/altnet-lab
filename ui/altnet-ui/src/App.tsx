import DesktopAir from "./components/rtc/DesktopAir";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";

import "./index.css";
import {DownloadButton,DownloadScope} from "./components/DownloadCenter";
import { AnimatePresence, motion, MotionConfig, useReducedMotion } from "framer-motion";
import { Music2, Clapperboard, ArrowRight, ChevronDown, Compass, Globe2, House, Layers3, Mail as MailIcon, MessageCircle, Mic, Palette, Radio, Search, ShieldAlert, ShieldCheck, SlidersHorizontal, Star, UserRound, VenetianMask, Zap, type LucideIcon } from "lucide-react";
import AppearanceDialog from "./components/AppearanceDialog";
import { useAppearance } from "./core/settings/appearance";
import "./workspaceAppearance.css";

const BrowserAlt = lazy(() => import("./screens/BrowserAlt"));
const SiteBuilder = lazy(() => import("./screens/SiteBuilder"));
import {useCommunities} from "./core/communities/useCommunities";
import {GroupRail,GroupChat} from "./screens/GroupChats";
import {GroupAlerts} from "./screens/GroupAlerts";
import {groups} from "./core/communities/groups";
import {CommunityRoom} from "./screens/Community";
import ExploreDiscover from "./screens/ExploreDiscover";


import type { ServerItem } from "./screens/Servers";
const VideoHub = lazy(() => import("./screens/VideoHub"));

import SecurityCenter from "./screens/SecurityCenter";
import Reputation from "./screens/Reputation";
import ProfileMail from "./screens/ProfileMail";
import QuickSwitcher, { type QSItem } from "./components/QuickSwitcher";
import WorkspaceHome from "./screens/WorkspaceHome";
import {Guide,QuickSettings,WelcomeGuide,useHints} from "./components/FirstSteps";
import BridgeConnection from "./components/BridgeConnection";
import MobileNavigation from "./components/MobileNavigation";
import { RoomMark } from "./design/MotifArt";
import ContactAirWindow from "./components/rtc/ContactAirWindow";
import {CustodyAgent} from "./components/AttachmentStorage";
import { usePrivacyProfile } from "./core/settings/profile";
import {bindTorReader} from "./core/sites/torWeb";
import {SiteLinkContext} from "./components/siteLinkContext";
import { createBrowserTab } from "./core/sites/browserNavigation";
import { SecurityCoach } from "./core/security/coach";
import { pushSecurityEvent } from "./core/security/bus";
import { dismiss, isDismissed } from "./core/security/storage";
import { usePanicMode } from "./core/security/usePanicMode";
import { SecurityCoachHost } from "./components/security/SecurityCoachHost";

import VoiceVideoSettingsModal from "./components/settings/VoiceVideoSettingsModal";
import { accountService } from "./core/identity/accountService";
import IdentityPanel, { IdentityWelcome } from "./components/identity/IdentityPanel";
import {DeviceChannels} from "./components/identity/DeviceCopies";
import {SessionNotice} from "./components/identity/ReplicaSettings";
import { DialogAgent,DialogList } from "./components/identity/DialogAgent";
import { VerifiedContact } from "./components/identity/IdentityContacts";
import { ProfileMark } from "./components/identity/ProfileCard";
import type { ContactPreview } from "./core/identity/accountService";
import type { RecoveryKit } from "./components/identity/IdentityAccess";
import { isContactLink } from "./components/identity/contactAddress";

type Section =
  | "feed"
  | "messages"
  | "servers"
  | "video"
  | "music"
  | "explore"
  | "mail"
  | "reputation"
  | "security"
  | "profile";

type RailView = "global" | "messages" | "servers";
type SiteSurface = "browser" | "builder";

// Ссылка выбирает только начальный экран. Сетевые команды из адреса не принимаются.

function entrySection(): Section | SiteSurface {
  if (window.location.hash.startsWith("#section/servers/")) return "servers";
  switch (window.location.hash) {
    case "#section/messages": return "messages";
    case "#section/servers": return "servers";
    case "#section/music": return "music";
    case "#section/video": return "video";
    case "#section/mail": return "mail";
    case "#section/explore": return "explore";
    case "#section/reputation": return "reputation";
    case "#section/security": return "security";
    case "#section/profile": return "profile";
    case "#section/av-settings": return "profile";
    case "#section/browser": return "browser";
    case "#section/builder": return "builder";
    default: return "feed";
  }
}

const RailBtn = ({
  icon: Icon,
  label,
  active,
  onClick,
}: {
  icon: LucideIcon;
  label: string;
  active?: boolean;
  onClick: () => void;
}) => (
  <button
    title={label==="Браузер"?"Открыть браузер":label==="Почта"?"Открыть почту":label}
    aria-label={label==="Браузер"?"Браузер .alt":label}
    aria-current={active ? "page" : undefined}
    onClick={onClick}
    className="an-rail-link"
    data-platform-browser={label==="Браузер"?true:undefined}
    type="button"
  >
    <Icon size={20} aria-hidden="true"/><span>{label}</span>
  </button>
);

const ListItem = ({
  title,
  person,
  callsign,
  subtitle,
  active,
  onClick,
}: {
  title: string;
  callsign?: string;
  person?: ContactPreview;
  subtitle?: string;
  active?: boolean;
  onClick?: () => void;
}) => (
  <button
    type="button"
    onClick={onClick}
    aria-current={active || undefined}
    data-dm-contact={person?.id}
    className={`altnet-room-row w-full text-left p-2 rounded-lg transition text-white/90
      ${active ? "bg-white/15" : "bg-white/5 hover:bg-white/10"}`}
  >
    {callsign && <RoomMark motif="callsign" roomId={callsign} />}
    {person && <ProfileMark person={person}/>}
    <div className="min-w-0">
      <div className="text-sm font-medium truncate">{title}</div>
      {subtitle && <div className="text-xs text-white/60 truncate">{subtitle}</div>}
    </div>
  </button>
);

export default function App() {
  useEffect(()=>{
    // Opportunistic maintenance. No user content is loaded or passed to the UI.
    const sweep=async()=>{
      const {sweepPreviews}=await import("./core/sites/ipfsSiteCache");
      for(const profile of ["anon","fast"] as const)await sweepPreviews(profile);
    };
    const run=()=>void sweep().catch(()=>{}); // retried on insert and next launch
    run();
    const id=setInterval(run,6*3600000);
    return ()=>clearInterval(id);
  },[]);
  const [appearance, selectAppearance, accent, selectAccent] = useAppearance();
  const themeDialog = useRef<HTMLDialogElement>(null);
  const reducedMotion = useReducedMotion();

  const [profile, setProfile] = usePrivacyProfile();
  const account = useSyncExternalStore(accountService.subscribe,accountService.getSnapshot);
  const [backup,setBackup] = useState<RecoveryKit|null>(null);
  const [invitation,setInvitation] = useState({value:"",sequence:0});
  const lastAccountState = useRef(account.status);
  const [pair,setPair] = useState(false);
  const [trustedDmId,setTrustedDmId] = useState<string|null>(null);
  const trusted = account.profiles?.[profile].contacts;
  const trustedDm = trusted?.find(contact=>contact.id===trustedDmId);
  useEffect(bindTorReader,[]);
  useEffect(()=>{void accountService.initialize();},[]);
  useEffect(()=>{
    if(lastAccountState.current==="unlocked" && account.status!=="unlocked") {
      resetBrowser();
      setBackup(null); setTrustedDmId(null); setInvitation({value:"",sequence:0});
    }
    lastAccountState.current=account.status;
  },[account.status]);
  const [section, setSection] = useState<Section>(() => {
    const section = entrySection();
    return section === "browser" || section === "builder" ? "feed" : section;
  });
  const [rail, setRail] = useState<RailView>(() => section === "messages" || section === "servers" ? section : "global");
  const [siteSurface, setSiteSurface] = useState<SiteSurface | null>(() => {
    const entry = entrySection();
    return entry === "builder" || entry === "browser" ? entry : null;
  });
  const returnFocus = useRef<HTMLElement | null>(null);
  const readerFrame = useRef<HTMLElement | null>(null);
  const sectionFrame = useRef<HTMLElement | null>(null);
  const [travelLookup,setTravelLookup]=useState<{scope:string;cid:string}>();
  const [browserNav, setBrowserNav] = useState<{ url: string; token: number; profile: "anon" | "fast" } | null>(null);
  // Сеансы вкладок раздельны по профилю и живут только в памяти приложения.
  const [anonTabs, setAnonTabs] = useState(() => [createBrowserTab()]);
  const [fastTabs, setFastTabs] = useState(() => [createBrowserTab()]);
  const [anonActiveId, setAnonActiveId] = useState(() => anonTabs[0].id);
  const [fastActiveId, setFastActiveId] = useState(() => fastTabs[0].id);
  const browserTabs = profile === "anon" ? anonTabs : fastTabs;
  const setBrowserTabs = profile === "anon" ? setAnonTabs : setFastTabs;
  const browserActiveId = profile === "anon" ? anonActiveId : fastActiveId;
  const setBrowserActiveId = profile === "anon" ? setAnonActiveId : setFastActiveId;
  const closedTabs=useRef<{anon:typeof anonTabs;fast:typeof fastTabs}>({anon:[],fast:[]});
  function resetBrowser(){
    const a=createBrowserTab(),f=createBrowserTab();
    closedTabs.current={anon:[],fast:[]};
    setAnonTabs([a]);setFastTabs([f]);setAnonActiveId(a.id);setFastActiveId(f.id);
    setBrowserNav(null);setTravelLookup(undefined);setSiteSurface(null);
  }
  const [qsOpen, setQsOpen] = useState(false);
  const hints=useHints();
  const [guide,setGuide]=useState<"start"|"listen">();
  const [voiceVideoOpen, setVoiceVideoOpen] = useState(() => window.location.hash === "#section/av-settings");


  const [mobilePanelOpen, setMobilePanelOpen] = useState(false);
  const [dmSearch, setDmSearch] = useState("");
  const [screening,watch]=useState<import("./core/communities/cinema").WatchRequest>();
  const [visit,visitChannel]=useState<{scope:string;server:string;channel:number;agenda:boolean}>();
  const [mediaTab,setMediaTab]=useState<import("./screens/MediaShelf").MediaTab>();
  const [videoTag,setVideoTag] = useState("");
  const [serverSearch, setServerSearch] = useState("");

  useEffect(() => {
    function followSectionLink() {
      if (location.hash && !location.hash.startsWith("#section/")) return;
      const next = entrySection();

      setMobilePanelOpen(false);
      setVoiceVideoOpen(location.hash === "#section/av-settings");
      if (location.hash.startsWith("#section/servers/"))setDestinations({});
      if (next === "browser" || next === "builder") { setSiteSurface(next); return; }
      setSiteSurface(null);
      setRail(next === "messages" || next === "servers" ? next : "global");
      setMediaTab(undefined);setVideoTag("");
      setSection(next);
    }
    window.addEventListener("hashchange", followSectionLink);
    function previewContact(event:Event) {
      const uri = (event as CustomEvent).detail?.uri;
      if (!isContactLink(uri)) return;
      setInvitation(prev=>({value:uri,sequence:prev.sequence+1})); setSiteSurface(null); setSection("profile"); setRail("global"); setMobilePanelOpen(false);
    }
    window.addEventListener("altnet:contact-invite",previewContact);
    window.dispatchEvent(new Event("altnet:contact-ready"));
    return () => {
      window.removeEventListener("hashchange", followSectionLink);
      window.removeEventListener("altnet:contact-invite",previewContact);
    };
  }, []);

  // Security Coach: короткая подсказка при смене профиля
  useEffect(() => {
    SecurityCoach.intro(profile);
  }, [profile]);

  // === Паника (локальный fail-closed режим) ===
  const [panic, setPanic] = usePanicMode();
  const canPair=!!window.altNetSecurity?.desktopAir&&profile==="fast"&&!panic&&account.status==="unlocked";
  useEffect(()=>{if(!canPair||section!=="messages"||siteSurface!==null||trustedDmId)setPair(false);},[canPair,section,siteSurface,trustedDmId]);

  const available=!panic && account.status==="unlocked";
  const dmList=available ? (trusted??[]).map(person=>({
    id:person.id,title:person.displayName,subtitle:person.callsign,person,
  })) : [];

  const communities=useCommunities(account,profile,panic);
  const groupList=communities.owner&&communities.channels.state?groups(communities.owner,communities.channels.state):[];
  const groupPrefix="group:"+communities.scope+":";
  const groupKey=communities.owner&&trustedDmId?.startsWith(groupPrefix)?trustedDmId.slice(groupPrefix.length):undefined;
  const group=groupList.find(g=>g.id===groupKey);
  function openGroup(id:string){
    openMessages();setTrustedDmId(id?groupPrefix+id:null);setMobilePanelOpen(!id);
  }
  if(screening&&(!communities.owner||screening.scope!==communities.scope||panic))watch(undefined);
  const serverList:ServerItem[]=communities.owner?communities.rows.filter(row=>row.joined).map(row=>({
    id:row.id,title:row.name,subtitle:row.mine?"Мой сервер":row.person.callsign,community:row,
  })):[];
  // Keep the last destination only within the unlocked profile and device.
  const [destinations,setDestinations]=useState<Record<string,string>>({});
  const selectedServerId=destinations[communities.scope];
  const setSelectedServerId=useCallback((id:string)=>{
    const scope=communities.scope;
    if(scope)setDestinations(previous=>({...previous,[scope]:id}));
  },[communities.scope]);
  const selectedServer=serverList.find(s=>s.id===selectedServerId);
  useEffect(()=>{
    setTrustedDmId(null);
    if(panic||account.status!=="unlocked")setDestinations({});
    setServerSearch("");
    setDmSearch("");
    setQsOpen(false);
    visitChannel(undefined);
    watch(undefined);
  },[profile,account.status,panic]);

  // Заголовок шапки
  const headerTitle = useMemo(() => {
    switch (section) {
      case "feed":
        return "Лента";
      case "messages":
        return "Сообщения";
      case "servers":
        return "Серверы";
      case "music": return "Музыка";
      case "video":
        return "Видео";
      case "explore":
        return "Путешествия";
      case "mail":
        return "Почта";
      case "reputation":
        return "Репутация";
      case "security":
        return "Центр безопасности";
      case "profile":
        return "Профиль";
      default:
        return "";
    }
  }, [section]);

  useEffect(() => {
    if (siteSurface) readerFrame.current?.focus({ preventScroll: true });
    else if (returnFocus.current) {
      if (returnFocus.current.isConnected && returnFocus.current.getClientRects().length) {
        returnFocus.current.focus({ preventScroll: true });
      }
      returnFocus.current = null;
    }
  }, [siteSurface]);

  // Навигация
  const openFeed = () => {
    setSiteSurface(null);
    setSection("feed");
    setRail("global");
    setMobilePanelOpen(false);
  };

  const openMessages = () => {
    setSiteSurface(null);
    setSection("messages");
    setRail("messages");
    setMobilePanelOpen(true);
  };

  const openServers = () => {
    setSiteSurface(null);
    setSection("servers");
    setServerSearch("");
    setRail("servers");
    setMobilePanelOpen(true);
  };

  function showServer(id: string,channel?:number,agenda=false) {
    visitChannel(channel?{scope:communities.scope,server:id,channel,agenda}:undefined);
    openServers();
    setSelectedServerId(id);
    setMobilePanelOpen(false);
  }
  function showConversation(id: string) {
    openMessages();
    setTrustedDmId(id);

    setMobilePanelOpen(false);
  }

  function openVideo(tag="",tab?:import("./screens/MediaShelf").MediaTab) {
    setMediaTab(tab);
    setSiteSurface(null);
    setVideoTag(tag);
    setRail("global");
    setMobilePanelOpen(false);
    setSection(tab==="Музыка"?"music":"video");
  }

  const openExplore = () => {
    setSiteSurface(null);
    setSection("explore");
    setRail("global");
    setMobilePanelOpen(false);
  };

  const openBrowser = (trigger?: HTMLElement) => {
    if (!siteSurface) returnFocus.current = trigger ?? (document.activeElement instanceof HTMLElement ? document.activeElement : null);
    if (section === "messages" || section === "servers") setRail(section);
    setMobilePanelOpen(false);
    setSiteSurface("browser");
  };

  const openSharedSite = (address: string, trigger: HTMLElement) => {
    const existing = browserTabs.find(tab => tab.url === address);
    if (existing) setBrowserActiveId(existing.id);
    else {
      const tab = createBrowserTab(address);
      setBrowserTabs(previous => [...previous, tab]);
      setBrowserActiveId(tab.id);
    }
    setBrowserNav(null);
    openBrowser(trigger);
  };

  const openMail = () => {
    setSiteSurface(null);
    setSection("mail");
    setRail("global");
    setMobilePanelOpen(false);
  };

  const openReputation = () => {
    setSiteSurface(null);
    setSection("reputation");
    setRail("global");
    setMobilePanelOpen(false);
  };

  const openProfile = () => {
    if (section === "profile") sectionFrame.current?.scrollTo({top:0,behavior:"instant"});
    setSiteSurface(null);
    setSection("profile");
    setRail("global");
    setMobilePanelOpen(false);
  };

  const openSecurityCenter = () => {
    setSiteSurface(null);
    setSection("security");
    setRail("global");
    setMobilePanelOpen(false);
  };

  // Если пользователь включил "Панику" — мягко направляем в Security Center
  const prevPanicRef = useRef<boolean>(panic);
  useEffect(() => {
    const prev = prevPanicRef.current;
    prevPanicRef.current = panic;

    if (!prev && panic) {
      resetBrowser();
      const dedupeKey = "panic/security-center";
      if (isDismissed(dedupeKey)) return;

      pushSecurityEvent({
        severity: "warning",
        code: "PANIC_SECURITY_CENTER",
        title: "Паника включена",
        message: "Действия клиента приостановлены. Проверьте устройства профиля в центре безопасности.",
        details: ["Для полной изоляции отключите сеть в операционной системе."],

        dedupeKey,
        ttlMs: 15000,
        actions: [
          { label: "Открыть центр безопасности", kind: "primary", onClick: () => openSecurityCenter() },
          { label: "Не показывать снова", kind: "ghost", onClick: () => dismiss(dedupeKey) },
        ],
      });
    }
  }, [panic]);

  // Quick Switcher — цели
  const qsItems: QSItem[] = [
      { id: "s:feed", kind: "section", label: "Лента", action: openFeed },
      { id: "s:messages", kind: "section", label: "Сообщения", action: openMessages },
      { id: "s:servers", kind: "section", label: "Серверы", action: openServers },
      { id: "s:music", kind: "section", label: "Музыка", action: () => openVideo("","Музыка") },
      { id: "s:video", kind: "section", label: "Видео", action: () => openVideo() },
      { id: "s:explore", kind: "section", label: "Путешествия", action: openExplore },
      { id: "s:browser", kind: "section", label: "Браузер .alt", action: openBrowser },
      { id: "s:mail", kind: "section", label: "Почта", action: openMail },
      { id: "s:reputation", kind: "section", label: "Репутация", action: openReputation },
      { id: "s:security", kind: "section", label: "Центр безопасности", action: openSecurityCenter },
      { id: "s:profile", kind: "section", label: "Профиль", action: openProfile },

      ...dmList.map(dm => ({ id: "dm:" + dm.id, kind: "dm" as const, label: dm.title, hint: dm.subtitle, action: () => showConversation(dm.id) })),
      ...groupList.map(group=>({id:groupPrefix+group.id,kind:"dm" as const,label:group.name,hint:"Группа",action:()=>openGroup(group.id)})),
      ...serverList.map(server => ({ id: "sv:" + server.id, kind: "server" as const, label: server.title, hint: server.subtitle, action: () => showServer(server.id) })),
    ];

  // Хоткей Ctrl/Cmd + K
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const ctrlOrMeta = e.ctrlKey || e.metaKey;
      if (ctrlOrMeta && !e.defaultPrevented && !e.isComposing && (e.code === "KeyK" || e.key.toLowerCase() === "k")) {
        if (document.querySelector("dialog[open]")) return;
        e.preventDefault();
        if (!e.repeat) setQsOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Плавная ширина бара
  const railWidthPx = rail === "global" ? 94 : 288;

  const profileSwitch = (
    <div className="hidden md:flex items-center gap-1 bg-white/10 rounded-xl p-1">
      <button
        onClick={() => setProfile("anon")}
        aria-pressed={profile === "anon"}
        className={`px-2.5 py-1 rounded-lg text-sm ${
          profile === "anon" ? "bg-white/20 text-white" : "text-white/70 hover:bg-white/15"
        }`}
        title="Анонимный (Tor)"
        type="button"
      >
        <VenetianMask size={15} aria-hidden="true"/> Анонимный
      </button>
      <button
        onClick={() => setProfile("fast")}
        aria-pressed={profile === "fast"}
        className={`px-2.5 py-1 rounded-lg text-sm ${
          profile === "fast" ? "bg-white/20 text-white" : "text-white/70 hover:bg-white/15"
        }`}
        title="Приватный быстрый (Yggdrasil)"
        type="button"
      >
        <Zap size={15} aria-hidden="true"/> Быстрый
      </button>
    </div>
  );

  const panicPill = (
    <button
      type="button"
      onClick={() => setPanic(!panic)}
      aria-pressed={panic}
      className={[
        "px-3 py-1.5 rounded-full text-sm border",
        panic
          ? "bg-red-600/90 border-red-500 text-white hover:bg-red-600"
          : "bg-white/10 border-white/10 text-white/80 hover:bg-white/20",
      ].join(" ")}
      title={panic ? "Паника включена (fail-closed)" : "Включить панику (fail-closed)"}
    >
      <ShieldAlert size={15} aria-hidden="true"/> Паника
    </button>
  );

  return (
    <MotionConfig reducedMotion="user"><SiteLinkContext.Provider value={!panic&&account.status==="unlocked"?openSharedSite:undefined}><DownloadScope profile={profile} owner={!panic&&account.status==="unlocked"?account.profiles?.[profile].id:undefined}><div className="altnet-shell h-screen flex overflow-hidden" data-section={section} data-appearance={appearance}>
      <div className="altnet-client-layout" data-appearance={appearance} hidden={siteSurface !== null}>
      {mobilePanelOpen && (
        <button type="button" className="altnet-mobile-backdrop" aria-label="Закрыть меню" onClick={() => setMobilePanelOpen(false)} />
      )}
      {/* ЛЕВЫЙ БАР */}
      <motion.aside
        className={`altnet-sidebar ${mobilePanelOpen ? "altnet-sidebar--open" : ""} transition-all duration-200 bg-white/5 border-r border-white/10 flex flex-col gap-3 py-3`}
        initial={false}
        animate={{ width: railWidthPx }}
        transition={reducedMotion ? { duration: 0 } : { type: "spring", stiffness: 260, damping: 30 }}
      >
        {rail === "global" && (
          <nav className="an-rail-links" aria-label="Разделы AltNet">
            <RailBtn icon={House} label="Лента" active={section === "feed"} onClick={openFeed} />
            <RailBtn icon={MessageCircle} label="Сообщения" active={section === "messages"} onClick={openMessages} />
            <RailBtn icon={Layers3} label="Серверы" active={section === "servers"} onClick={openServers} />
            <RailBtn icon={Clapperboard} label="Видео" active={section === "video"} onClick={() => openVideo()} />
            <RailBtn icon={Music2} label="Музыка" active={section === "music"} onClick={() => openVideo("","Музыка")} />
            <RailBtn icon={Compass} label="Путешествия" active={section === "explore"} onClick={openExplore} />
            <RailBtn icon={Globe2} label="Браузер" onClick={() => openBrowser()} />
            <RailBtn icon={MailIcon} label="Почта" active={section === "mail"} onClick={openMail} />
            <RailBtn icon={Star} label="Репутация" active={section === "reputation"} onClick={openReputation} />
            <RailBtn icon={ShieldCheck} label="Безопасность" active={section === "security"} onClick={openSecurityCenter} />
            <RailBtn icon={UserRound} label="Профиль" active={section === "profile"} onClick={openProfile} />
          </nav>
        )}

        {rail === "messages" && (
          <div className="flex flex-col h-full px-3">
            <div className="mb-2 flex items-center gap-2">
              <div className="text-xs text-white/60">Сообщения</div>
            </div>
            <div className="rounded-xl bg-white/5 border border-white/10 p-2 mb-2">
              <input
                placeholder="Поиск"
                aria-label="Поиск сообщений"
                value={dmSearch}
                onChange={(event) => setDmSearch(event.target.value)}
                className="w-full bg-transparent outline-none text-sm text-white/90 placeholder-white/40"
              />
            </div>
            <div className="flex-1 overflow-y-auto space-y-1 pr-1">
              {canPair&&<button type="button" className="cm-btn cm-primary" onClick={()=>{setTrustedDmId(null);setPair(true);setMobilePanelOpen(false);}}>Эфир по приглашению</button>}
              {!!communities.owner&&<GroupRail hub={communities} rows={groupList} selection={groupKey} open={openGroup} query={dmSearch}/>}
              {!panic&&trusted&&account.status==="unlocked"&&<DialogList key={profile+account.profiles?.[profile].id} profile={profile} contacts={trusted} search={dmSearch}>
                {(person,subtitle)=><ListItem key={person.id} person={person} title={person.displayName} subtitle={subtitle} active={trustedDmId===person.id}
                  onClick={()=>{setTrustedDmId(person.id);setSection("messages");setMobilePanelOpen(false);}}/>}
              </DialogList>}
              {!trusted?.length&&<button type="button" className="cm-btn" onClick={openProfile}>
                {available?"Добавить контакт":"Открыть профиль"}</button>}

            </div>
          </div>
        )}

        {rail === "servers" && (
          <div className="flex flex-col h-full px-3">
            <div className="text-xs text-white/60 px-2 mb-2">Мои серверы</div>
            <button type="button" className="cm-btn cm-find" data-server-discover onClick={openExplore}><Compass size={17}/> Путешествия</button>
            <div className="rounded-xl bg-white/5 border border-white/10 p-2 mb-2">
              <input
                placeholder="Поиск серверов"
                aria-label="Поиск серверов"
                value={serverSearch}
                onChange={(event) => setServerSearch(event.target.value)}
                className="w-full bg-transparent outline-none text-sm text-white/90 placeholder-white/40"
              />
            </div>
            <div className="flex-1 overflow-y-auto space-y-1 pr-1">
              {serverList.filter((s) => s.title.toLocaleLowerCase("ru-RU").includes(serverSearch.trim().toLocaleLowerCase("ru-RU"))).map((s) => (
                <ListItem
                  key={s.id}
                  title={s.title}
                  callsign={s.callsign}
                  person={s.community?.person}
                  subtitle={s.subtitle}
                  active={selectedServer?.id === s.id}
                  onClick={() => {
                    visitChannel(undefined);
                    setSelectedServerId(s.id);
                    setSection("servers");
                    setMobilePanelOpen(false);
                  }}
                />
              ))}
            </div>
          </div>
        )}

        <div className="an-rail-footer">
          <button type="button" title="Настройки" aria-label="Настройки" onClick={openProfile}><SlidersHorizontal size={18}/><span>Настройки</span></button>
        </div>
      </motion.aside>

      {/* ПРАВО — КОНТЕНТ */}
      <div className="altnet-content flex-1 min-w-0 flex flex-col">
        <header className="altnet-header px-4 py-3 border-b border-white/10 bg-white/5 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <button type="button" className="an-brand-switch" aria-label="Оформление" title="Оформление" aria-haspopup="dialog" onClick={() => themeDialog.current?.showModal()}>
              <img src="/altnet-logo.png" alt="" width="30" height="30"/><ChevronDown size={12} aria-hidden="true"/>
            </button>
            {rail !== "global" && (
              <button type="button" className="altnet-mobile-list-button" aria-expanded={mobilePanelOpen} onClick={() => setMobilePanelOpen(true)}>
                {rail === "messages" ? "Чаты" : "Серверы"}
              </button>
            )}
            {rail !== "global" && (
              <button
                type="button"
                className="altnet-desktop-back px-2 py-1 rounded-lg bg-white/10 hover:bg-white/20 text-white/80"
                title="Назад к разделам"
                onClick={() => setRail("global")}
              >
                ←
              </button>
            )}

            <motion.div
              className={`text-lg font-semibold text-white/90 ${rail !== "global" ? "altnet-list-title" : ""}`}
              key={`hdr-${section}`}
              initial={{ opacity: 0, y: 4 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.15 }}
            >
              {headerTitle}
            </motion.div>
          </div>

          <div className="altnet-header-actions flex items-center gap-2">
            <DownloadButton key={profile}/>
            {panicPill}
            {profileSwitch}

            <button
              className="altnet-header-tool px-3 py-1.5 rounded-full text-sm bg-white/10 hover:bg-white/20"
              onClick={() => setQsOpen(true)}
              title="Быстрый переход (Ctrl+K)"
              aria-label="Быстрый переход"
              type="button"
            >
              <Search size={17} aria-hidden="true" /><span>⌘K / Ctrl+K</span>
            </button>

          </div>
        </header>
        <BridgeConnection panic={panic} />
        {!panic&&account.status==="unlocked"&&account.profiles&&<DialogAgent profile={profile} origin={account.profiles[profile].deviceId}/>}
        {!panic&&account.status==="unlocked"&&<CustodyAgent profile={profile} key={profile+account.profiles?.[profile].id}/>}
        <ContactAirWindow enabled={profile==="fast" && !panic}/>

        <div className="altnet-main flex-1 p-4 overflow-hidden">
          {!panic && account.status==="unlocked" && account.profiles &&
            <ProfileMail visible={section==="mail"} profile={profile} me={account.profiles[profile]} key={profile+account.profiles[profile].deviceId} />}
          {!panic&&communities.owner&&<Suspense fallback={section==="explore"?<p role="status">Открываем подборку…</p>:section==="music"?<p role="status">Открываем музыку…</p>:section==="video"?<p role="status">Открываем видео…</p>:null}>
            <VideoHub key={communities.scope} profile={profile} initialTag={videoTag} initialTab={mediaTab}
              music={section==="music"} visible={(section==="video"||section==="music")&&!siteSurface} hub={communities} request={screening}
              travel={section==="explore"?controls=><ExploreDiscover key={communities.scope} hub={communities}
                media={{...controls,lookup:travelLookup?.scope===communities.scope?{cid:travelLookup.cid,done:()=>setTravelLookup(undefined)}:undefined}} onSite={openSharedSite} onMedia={tab=>openVideo("",tab)} onOpenServer={showServer} openProfile={openProfile}/>:undefined}
              consume={()=>watch(undefined)} servers={serverList} back={showServer} openProfile={openProfile}/>
          </Suspense>}
          {communities.owner&&<GroupAlerts key={communities.scope} hub={communities} open={(id,g,ch)=>g?openGroup(id):showServer(id,ch)}/>}
          <AnimatePresence key={profile+account.status+panic} mode="wait">
            <motion.main
              ref={sectionFrame}
              style={(section==="mail"||section==="music"||section==="video"||section==="explore"&&!!communities.owner) && !panic && account.status==="unlocked" && account.profiles ? {display:"none"} : undefined}
              key={section}
              className="h-full min-h-0"
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -8 }}
              transition={{ duration: 0.18 }}
            >
              {section === "feed" && <IdentityWelcome status={account.status} open={openProfile}/>}
              {section==="feed" && !panic && <WelcomeGuide open={()=>setGuide("start")} music={()=>setGuide("listen")}/>}
              {section === "feed" && <WorkspaceHome key={profile+account.status+panic} available={available} contacts={dmList} servers={serverList} profile={profile} panic={panic}
                openDm={showConversation} openServer={showServer} explore={openExplore} openProfile={openProfile} security={openSecurityCenter} changeProfile={setProfile}/>}

              {section === "messages" && !panic && trustedDm && <div className="an-preferences"><VerifiedContact key={profile+trustedDm.id} contact={trustedDm} profile={profile} onOpenSite={openSharedSite}/></div>}
              {section==="messages"&&groupKey&&<GroupChat key={groupPrefix+groupKey} hub={communities} row={group} creating={groupKey==="new"} open={openGroup}/>}
              {section==="messages"&&canPair&&pair&&!trustedDmId&&siteSurface===null&&<DesktopAir close={()=>setPair(false)}/>}
              {section==="messages" && (!canPair||!pair) && (panic||(!trustedDm&&!groupKey)) &&
                <div className="an-explore cm-empty" data-dialog-empty>
                  <h1>{panic?"Беседы приостановлены":dmList.length||groupList.length?"Выберите беседу":"Ваши беседы"}</h1>
                  <p>{panic?"Проверьте режим паники в центре безопасности.":!available?"Откройте профиль для переписки.":"Добавьте контакт по приглашению или откройте группу из списка."}</p>
                  <button type="button" className="cm-btn cm-primary" onClick={panic?openSecurityCenter:openProfile}>
                    {panic?"Центр безопасности":available?"Добавить контакт":"Открыть профиль"}</button>
                  {!!communities.owner&&<button type="button" className="cm-btn" onClick={()=>openGroup("new")}>Новая группа</button>}
                </div>}

              {section==="servers"&&!selectedServer&&<div className="an-explore cm-empty"><Compass size={32}/>
                <h1>{serverList.length?"Выберите сервер":"Мои серверы"}</h1>
                <p>Откройте «Путешествия», чтобы найти сообщество или создать своё.</p>
                <button className="cm-btn cm-primary" onClick={openExplore}>Найти сообщество</button>
                {communities.owner&&<DeviceChannels key={communities.scope} profile={profile} owner={communities.owner}/>}</div>}
              {section==="servers"&&selectedServer?.community&&<CommunityRoom key={communities.scope+selectedServer.id}
                visit={visit?.scope===communities.scope&&visit.server===selectedServer.id?visit:undefined}
                watch={r=>{watch(r);openVideo(r.server);}} row={selectedServer.community} hub={communities} explore={openExplore} video={()=>openVideo(selectedServer.id)}
                contact={()=>{setTrustedDmId(selectedServer.community!.person.id);openMessages();setMobilePanelOpen(false);}}
                site={openSharedSite}/>}

              {(section === "video" || section==="music") && !communities.owner && !siteSurface && <Suspense fallback={<p role="status">Открываем видео…</p>}>
                {panic?<p>Просмотр остановлен в режиме «Паника».</p>:
                  <VideoHub music={section==="music"} initialTab={mediaTab} key={profile+videoTag+mediaTab+account.profiles?.[profile].id} profile={profile} initialTag={videoTag}
                    servers={serverList} back={showServer} openProfile={openProfile}/>}
              </Suspense>}
              {section === "explore" && !communities.owner && <ExploreDiscover key={communities.scope} hub={communities} onMedia={tab=>openVideo("",tab)} onOpenServer={showServer} openProfile={openProfile}/>}

              {section==="mail" && !available && <div className="an-explore cm-empty">
                <p role="status">{panic?"Почта приостановлена в режиме паники.":"Для доступа к почте откройте профиль AltNet."}</p>
                <button type="button" className="cm-btn" onClick={panic?openSecurityCenter:openProfile}>{panic?"Центр безопасности":"Открыть профиль"}</button>
              </div>}

              {section === "reputation" && <Reputation key={profile} profile={profile} />}

              {section === "security" && <SecurityCenter key={profile+account.status} profile={profile} account={account} openProfile={openProfile} />}

              {section === "profile" && <div className="an-preferences">
                <QuickSettings key={profile+account.status+panic} profile={profile} panic={panic} help={()=>setGuide("start")}/>
                <IdentityPanel account={account} profile={profile} changeProfile={setProfile} invitation={invitation} onOpenSite={openSharedSite}
                  onInvitationHandled={()=>setInvitation(prev=>({...prev,value:""}))} backup={backup} setBackup={setBackup}/>
                <section className="an-pref-section"><header><Radio size={21}/><h1>Сетевой профиль</h1></header>
                  <p>Выбранный профиль определяет правила связи. Статус подключения показан отдельно.</p>
                  <div className="an-profile-options">{(["anon", "fast"] as const).map(p => {
                    const Icon = p === "anon" ? VenetianMask : Zap;
                    return <button key={p} type="button" onClick={() => setProfile(p)} aria-pressed={profile === p}>
                      <Icon size={23}/><span><b>{p === "anon" ? "Анонимный" : "Быстрый"}</b><small>{p === "anon" ? "Tor" : "Yggdrasil"}</small></span>
                    </button>;
                  })}</div>
                </section>
                <section className="an-pref-section"><header><SlidersHorizontal size={21}/><h2>Настройки приложения</h2></header>
                  <button className="an-pref-row" type="button" onClick={() => themeDialog.current?.showModal()}><Palette size={19}/><span><b>Тема интерфейса</b><small>{appearance === "pulse" ? "Пульс · тёмная" : "Фолио · светлая"}</small></span><ArrowRight size={16}/></button>
                  <button className="an-pref-row" type="button" onClick={() => setVoiceVideoOpen(true)}><Mic size={19}/><span><b>Голос и видео</b><small>Микрофон, камера и режим ввода</small></span><ArrowRight size={16}/></button>
                </section>
                <section className="an-pref-section"><header><ShieldCheck size={21}/><h2>Безопасность</h2></header>
                  <button className="an-pref-row" type="button" onClick={openSecurityCenter}><ShieldCheck size={19}/><span><b>Центр безопасности</b><small>Устройства, восстановление и блокировка</small></span><ArrowRight size={16}/></button>
                  <p>При подозрении на компрометацию включите «Панику», чтобы заблокировать сетевые действия клиента.</p>
                  <div className="an-pref-actions"><button className="an-alert-action" type="button" onClick={() => { setPanic(true); SecurityCoach.suspectedCompromise(); }}>
                    <ShieldAlert size={17}/>Я думаю, устройство скомпрометировано</button>
                    {panic && <button className="an-text-action" type="button" onClick={() => setPanic(false)}>Выключить панику</button>}
                  </div>
                </section>
              </div>}
            </motion.main>
          </AnimatePresence>
        </div>
      </div>

      <MobileNavigation
        active={["feed", "messages", "servers", "security"].includes(section) ? section : "more"}
        onNavigate={(target) => {
          if (target === "feed") openFeed();
          if (target === "messages") openMessages();
          if (target === "servers") openServers();
          if (target === "security") openSecurityCenter();
          if (target === "more") { setRail("global"); setMobilePanelOpen(true); }
        }}
      />

      </div>
      {siteSurface && (
        <main className="altnet-site-surface" ref={readerFrame} tabIndex={-1}
          aria-label={siteSurface === "browser" ? "Браузер AltNet" : "Конструктор сайта"}>
          <Suspense fallback={<div role="status" className="p-4 text-sm">Открываем {siteSurface === "browser" ? "браузер" : "конструктор"}…</div>}>
            {siteSurface === "builder" ? (
              <SiteBuilder onClose={() => setSiteSurface("browser")} onPublished={url => {
                setBrowserNav({ url, token: Date.now(), profile });
                setSiteSurface("browser");
              }} />
            ) : (
              account.status==="loading"?<p role="status">Открываем профиль…</p>:
              account.status==="locked"||account.status==="error"||panic?
                <div className="p-6"><p>{panic?"Браузер остановлен в режиме паники.":"Для доступа к браузеру откройте профиль."}</p>
                  <button type="button" className="an-text-action" onClick={openProfile}>Перейти в профиль</button></div>:
              <BrowserAlt key={profile} privacyProfile={profile}
                closedTabs={closedTabs}
                sections={{feed:openFeed,messages:openMessages,servers:openServers,video:()=>openVideo(),
                  music:()=>openVideo("","Музыка"),clips:()=>openVideo("","Клипы"),playlists:()=>openVideo("","Плейлисты"),
                  profile:openProfile,security:openSecurityCenter,reputation:openReputation,explore:openExplore,
                  mail:openMail,builder:()=>setSiteSurface("builder")}}
                onDiscover={communities.owner&&!panic?cid=>{setTravelLookup({scope:communities.scope,cid});openExplore();}:undefined} onOpenBuilder={() => setSiteSurface("builder")}
                onOpenContact={card=>{setInvitation(prev=>({value:card,sequence:prev.sequence+1}));openProfile();}}
                returnTo={{
                  label: section === "messages" ? group?.name??trustedDm?.displayName ?? headerTitle : section === "servers" ? selectedServer?.title??headerTitle : headerTitle,
                  callsign: section === "servers" ? selectedServer?.callsign : undefined,
                  action: () => setSiteSurface(null),
                }}
                securityActions={{ panic, togglePanic: () => setPanic(!panic), openProfile }}
                navRequest={browserNav?.profile === profile ? browserNav : null}
                onNavConsumed={token => setBrowserNav(current => current?.token === token ? null : current)}
                tabs={browserTabs} setTabs={setBrowserTabs} activeId={browserActiveId} setActiveId={setBrowserActiveId}
              />
            )}
          </Suspense>
        </main>
      )}

      <QuickSwitcher open={qsOpen} onClose={() => setQsOpen(false)} items={qsItems} />

      {/* Security Coach popover */}
      {guide&&<Guide initial={guide} close={()=>setGuide(undefined)} routes={{browser:()=>openBrowser(),music:()=>openVideo("","Музыка"),explore:openExplore,builder:()=>setSiteSurface("builder"),profile:openProfile}}/>}
      <SecurityCoachHost reading={!hints||!!siteSurface||section==="profile"||pair||voiceVideoOpen} />

      {/* Voice & Video Settings */}
      <VoiceVideoSettingsModal key={profile+account.status+panic} open={voiceVideoOpen} profile={profile} onClose={() => setVoiceVideoOpen(false)} />
      {!panic&&account.status==="unlocked"&&account.profiles&&<SessionNotice key={profile+account.profiles[profile].deviceId}
        profile={profile} persona={account.profiles[profile]} open={()=>{openProfile();window.setTimeout(()=>document.querySelector("[data-private-replica]")?.scrollIntoView({block:"center"}),400);}}/>}
      <AppearanceDialog dialog={themeDialog} value={appearance} select={selectAppearance} accent={accent} selectAccent={selectAccent}/>
    </div></DownloadScope></SiteLinkContext.Provider></MotionConfig>
  );
}
