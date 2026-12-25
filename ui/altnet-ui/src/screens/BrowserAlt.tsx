import {Launchpad} from "./MediaShelf";
import {BrowserPrivacy,WebVisit} from "./BrowserPrivacy";
import {History} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type Dispatch, type SetStateAction } from "react";
import { ArrowLeft, ArrowRight, BookMarked, Ellipsis, ExternalLink, Globe2, House, Pencil, Plus, RotateCw, ShieldAlert, Star, X } from "lucide-react";
import "./browserAlt.css";
import LocalSiteFrame from "../components/LocalSiteFrame";
import ProfileSiteImport from "../components/ProfileSiteImport";
import TorCopies from "../components/TorCopies";
import {DownloadButton} from "../components/DownloadCenter";
import {useDownloads} from "../components/downloadContext";
import {importSiteCar} from "../core/sites/importSiteCar";
import { isContactLink } from "../components/identity/contactAddress";
import ReputationControl from "../components/identity/ReputationControl";
import { reputationId } from "../core/identity/reputation";
import "./reputation.css";
import {StartPage,BookmarkList,OfflineSites,type Destinations} from "./BrowserDesk";
import type {TranslationState,Language} from "../core/sites/localTranslation";
import {Download,Languages,Pin,PinOff,Copy,Undo2} from "lucide-react";
import { RoomMark } from "../design/MotifArt";
import { BOOKMARKS_KEY, bookmarksKey, editBookmark, copyLegacyBookmarks, readBookmarks, toggleBookmark, type BrowserBookmark } from "../core/sites/browserBookmarks";
import type { PrivacyProfile } from "../core/policy/types";
import { browserTabTitle, createBrowserTab, parseBrowserAddress, type BrowserTab } from "../core/sites/browserNavigation";
import type { ReadingSite } from "../components/ProfileSiteImport";
import { encodeSitePath } from "../core/sites/sitePath";
import { siteTabHash } from "../core/sites/siteTabAddress";
import {
  deletePublishedSite,
  getPublishedSite,
  listPublishedSites,
  upsertPublishedSite,
  type PublishedSiteMeta,
  type PublishedSite,
} from "../core/sites/published";

type NavRequest = {
  url: string;
  token: number;
};

function parseSiteSlug(url: string): string | null {
  try { const address = parseBrowserAddress(url); return address.kind === "site" ? address.slug : null; } catch { return null; }
}

function parseSitePath(url: string): string | null {
  try { const address = parseBrowserAddress(url); return address.kind === "site" ? address.path : null; } catch { return null; }
}

function fmtTime(ts: number): string {
  try {
    return new Date(ts).toLocaleString(undefined, {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return String(ts);
  }
}

function SaveReadingCopy({profile,root,onSaved}:{profile:PrivacyProfile;root:string;onSaved:()=>void}) {
  const request = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  useEffect(() => () => request.current?.abort(), []);
  const {queue,state}=useDownloads();
  const waiting=state?.items.some(j=>j.root===root);
  const completed=state?.finished.some(j=>j.stage&&j.root===root);
  useEffect(()=>{void queue?.reload();},[queue,root]);
  useEffect(()=>{if(completed)onSaved();},[completed,onSaved]);
  async function save() {
    if(queue){
      setFailed(!await queue.control("site",root));
      return;
    }
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setFailed(false);
    try {
      await importSiteCar({source:profile === "anon" ? "contacts" : "mesh"}, root, profile, controller.signal);
      if (!controller.signal.aborted) onSaved();
    } catch {
      if (!controller.signal.aborted) setFailed(true);
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return <div className="browser-on-demand">
    <span role="status">{failed ? "Не удалось сохранить копию. Просмотр доступен." : busy ? "Загружаем полную копию…" : "Фото при прокрутке · Видео по нажатию"}</span>
    <button type="button" data-offline-copy disabled={busy||waiting||(!!queue&&!state?.online)} onClick={() => void save()}>{completed?"Готово · Сайт сохранён":waiting?"В очереди загрузок":failed ? "Повторить" : "Сохранить для просмотра офлайн"}</button>
  </div>;
}

export default function BrowserAlt({
  onOpenBuilder, sections, closedTabs,
  onOpenContact,
  onDiscover,
  privacyProfile,
  navRequest,
  onNavConsumed,
  tabs,
  setTabs,
  activeId,
  setActiveId,
  returnTo,
  securityActions,
}: {
  onOpenBuilder: () => void;
  sections:Destinations;
  closedTabs:React.RefObject<Record<PrivacyProfile,BrowserTab[]>>;
  onOpenContact?: (card:string)=>void;
  onDiscover?: (cid:string)=>void;
  privacyProfile: PrivacyProfile;
  navRequest?: NavRequest | null;
  onNavConsumed: (token: number) => void;
  tabs: BrowserTab[];
  setTabs: Dispatch<SetStateAction<BrowserTab[]>>;
  activeId: string;
  setActiveId: Dispatch<SetStateAction<string>>;
  returnTo?: { label: string; callsign?: string; action: () => void };
  securityActions?: { panic: boolean; togglePanic: () => void; openProfile: () => void };
}) {
  const [privacy,showPrivacy]=useState(false);
  const [pending,setPending]=useState<{tab:string;url:string}|null>(null);
  const [downloads,showDownloads]=useState(false);
  const [tools,showTools]=useState(false);
  const importRef=useRef<HTMLDetailsElement>(null);
  const dragged=useRef("");
  const prefKey="altnet.browser.translate.v1."+privacyProfile;
  const [preference,setPreference]=useState(()=>{
    try{
      const data=localStorage.getItem(prefKey);
      if(data==="ru"||data==="en")return {auto:true,target:data as Language};
      if(data==="manual-en")return {auto:false,target:"en" as Language};
    }catch{ /* Без доступа к хранилищу автоматический режим выключен. */ }
    return {auto:false,target:"ru" as Language};
  });
  const [status,report]=useState<TranslationState>("busy");
  const addressRef = useRef<HTMLInputElement>(null);
  const selectedTabRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDialogElement>(null);
  const [addressValue, setAddressValue] = useState<string>(() => tabs[0].url);
  const [navigationError, setNavigationError] = useState("");
  const [standaloneAvailable, setStandaloneAvailable] = useState(false);
  const [standaloneStatus, setStandaloneStatus] = useState("");
  const [standaloneStarting, setStandaloneStarting] = useState(false);
  const [bookmarksState, setBookmarksState] = useState<{ profile: PrivacyProfile; items: BrowserBookmark[]; error: string; legacyPresent: boolean } | null>(null);
  const bookmarksReady = bookmarksState?.profile === privacyProfile;
  const bookmarks = bookmarksReady ? bookmarksState.items : [];
  const bookmarksError = bookmarksReady ? bookmarksState.error : "";
  const [bookmarksOpen, setBookmarksOpen] = useState(false);

  const [publishedToken, setPublishedToken] = useState<number>(0);
  const [publishedSites, setPublishedSites] = useState<PublishedSiteMeta[]>([]);
  const [publishedLoading, setPublishedLoading] = useState(true);
  const [publishedError, setPublishedError] = useState("");
  const [copyStatus, setCopyStatus] = useState("");
  const [carCid, setCarCid] = useState("");
  const [carFile, setCarFile] = useState<File | null>(null);
  const [onionAddress, setOnionAddress] = useState("");
  const [carLoading, setCarLoading] = useState(false);
  const [carError, setCarError] = useState("");
  const carImportBusy = useRef(false);
  const carAbort = useRef<AbortController | null>(null);
  const [siteState, setSiteState] = useState<{ slug: string; loading: boolean; site: PublishedSite | null; error: string } | null>(null);
  const [ipfsState, setIpfsState] = useState<{ root: string; loading: boolean; site: ReadingSite | null; error: string } | null>(null);
  const [ipfsDeleteError, setIpfsDeleteError] = useState("");
  const deletingIpfs = useRef(new Set<string>());
  const copyingIpfs = useRef(false);
  const [copyingIpfsVisible, setCopyingIpfsVisible] = useState(false);
  const siteFrameRef = useRef<HTMLIFrameElement>(null);
  const deletingSites = useRef(new Set<string>());

  useEffect(() => () => { carAbort.current?.abort(); }, []);

  useEffect(() => {
    const token = document.querySelector<HTMLMetaElement>('meta[name="altnet-session"]')?.content;
    if (!token) return;
    let active = true;
    fetch("/api/browser/standalone", { headers: { "X-AltNet-Session": token }, signal: AbortSignal.timeout(5000) })
      .then(response => response.ok ? response.json() : null)
      .then(result => { if (active) setStandaloneAvailable(result?.available === true); })
      .catch(() => { if (active) setStandaloneAvailable(false); });
    return () => { active = false; };
  }, []);

  const openStandaloneBrowser = async () => {
    const token = document.querySelector<HTMLMetaElement>('meta[name="altnet-session"]')?.content;
    if (!token || !standaloneAvailable || privacyProfile !== "anon" || standaloneStarting) return;
    setStandaloneStarting(true);
    setStandaloneStatus("");
    try {
      const response = await fetch("/api/browser/standalone", {
        method: "POST", headers: { "X-AltNet-Session": token, "Content-Type": "application/json" },
        body: "{}", signal: AbortSignal.timeout(5000),
      });
      if (!response.ok) throw new Error();
      setStandaloneStatus("Команда запуска отправлена. Проверьте отдельное окно браузера.");
    } catch {
      setStandaloneStatus("Не удалось запустить браузер. Проверьте доступность его файлов.");
    } finally { setStandaloneStarting(false); }
  };

  useEffect(() => {
    const read = () => {
      try { setBookmarksState({ profile: privacyProfile, items: readBookmarks(localStorage, privacyProfile), error: "", legacyPresent: localStorage.getItem(BOOKMARKS_KEY) !== null }); }
      catch { setBookmarksState({ profile: privacyProfile, items: [], error: "Не удалось прочитать закладки. Сохранённые данные не изменены.", legacyPresent: false }); }
    };
    read();
    const onStorage = (event: StorageEvent) => { if (event.key === BOOKMARKS_KEY || event.key === bookmarksKey(privacyProfile) || event.key === null) read(); };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, [privacyProfile]);

  useEffect(() => {
    let active = true; setPublishedLoading(true);
    listPublishedSites().then(result => { if (active) { setPublishedSites(result.sites); setPublishedError(result.warning); } }, () => {
      if (!active) return;
      setPublishedSites([]);
      setPublishedError("Не удалось прочитать локальные публикации. Повторите попытку после восстановления хранилища.");
    }).finally(() => { if (active) setPublishedLoading(false); });
    return () => { active = false; };
  }, [publishedToken]);

  const activeTab = useMemo(
    () => tabs.find((t) => t.id === activeId) ?? tabs[0],
    [tabs, activeId]
  );

  useEffect(() => {
    const slug = parseSiteSlug(activeTab?.url || "");
    if (!slug) { setSiteState(null); return; }
    let active = true;
    setSiteState({ slug, loading: true, site: null, error: "" });
    getPublishedSite(slug).then(site => { if (active) setSiteState({ slug, loading: false, site, error: "" }); }, () => {
      if (active) setSiteState({ slug, loading: false, site: null, error: "Не удалось прочитать публикацию. Проверьте доступность хранилища и повторите попытку." });
    });
    return () => { active = false; };
  }, [activeTab?.url, activeTab?.reloadToken, publishedToken]);

  useEffect(() => {
    let address;
    try { address = parseBrowserAddress(activeTab?.url || ""); } catch { setIpfsState(null); return; }
    if (address.kind !== "ipfs") { setIpfsState(null); return; }
    let active = true;
    const root = address.root;
    setIpfsState({ root, loading: true, site: null, error: "" });
    import("../core/sites/ipfsSiteCache").then(({ readCachedSite }) => readCachedSite(root, privacyProfile, address.path)).then(site => {
      if (active) setIpfsState({ root, loading: false, site, error: "" });
    }, error => {
      if (active) setIpfsState({ root, loading: false, site: null, error: error instanceof Error ? error.message : "Не удалось проверить локальную копию IPFS." });
    });
    return () => { active = false; };
  }, [activeTab?.url, activeTab?.reloadToken, privacyProfile]);

  const activeUrl = activeTab?.url;
  const language=activeTab.language??(preference.auto?preference.target:"original");
  const translation=useMemo(()=>language==="original"?undefined:{target:language,report},[language]);
  const chooseLanguage=(value:BrowserTab["language"])=>{
    setTabs(prev=>prev.map(tab=>tab.id===activeId?{...tab,language:value}:tab));
  };
  function configure(target:Language,auto:boolean){
    setPreference({target,auto});
    try{localStorage.setItem(prefKey,auto?target:"manual-"+target);}
    catch{setCopyStatus("Не удалось сохранить настройку. Она действует до закрытия браузера.");}
    setTabs(prev=>prev.map(tab=>({...tab,language:undefined})));
  }

  useEffect(() => {
    selectedTabRef.current?.closest(".browser-tab")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [activeTab?.id]);
  useEffect(() => {
    setPending(current=>current?.tab===activeTab?.id?current:null);
    if (activeUrl !== undefined) setAddressValue(activeUrl);
  }, [activeTab?.id, activeUrl]);

  const canGoBack = !!activeTab && activeTab.cursor > 0;
  const canGoForward =
    !!activeTab && activeTab.cursor < (activeTab.history?.length ?? 1) - 1;
  const activeSlug = parseSiteSlug(activeTab?.url || "");
  const activePath = parseSitePath(activeTab?.url || "");
  const currentSite = activeSlug && siteState?.slug === activeSlug ? siteState.site : null;
  const activeAddress = useMemo(() => { try { return parseBrowserAddress(activeTab?.url || ""); } catch { return null; } }, [activeTab?.url]);
  const currentIpfs = activeAddress?.kind === "ipfs" && ipfsState?.root === activeAddress.root ? ipfsState.site : null;
  const currentPage = activeAddress?.kind === "ipfs" ? currentIpfs?.pages.find(page => page.path === activeAddress.path) : currentSite && activePath === "index.html" ? { title: currentSite.title } : currentSite?.pages?.find(page => page.path === activePath);
  let reputationCid = "";
  if (currentIpfs && activeAddress?.kind === "ipfs") {
    try { reputationCid = reputationId("content", activeAddress.root); } catch { /* A verified CID is required. */ }
  }
  const canBookmark = Boolean((currentSite || currentIpfs) && currentPage && activeTab);
  const bookmarked = !!activeTab && bookmarks.some(item => item.url === activeTab.url);

  const changeBookmark = (url: string, title: string) => {
    if (!bookmarksReady || !bookmarksState) return;
    try { setBookmarksState({ ...bookmarksState, items: toggleBookmark(localStorage, url, title, Date.now(), privacyProfile), error: "" }); }
    catch (error) { setBookmarksState({ ...bookmarksState, error: error instanceof Error ? error.message : "Не удалось сохранить закладку." }); }
  };

  const setActiveUrl = (nextUrlRaw: string) => {
    let nextUrl: string;
    try { nextUrl = parseBrowserAddress(nextUrlRaw).url; }
    catch (error) { setNavigationError(error instanceof Error ? error.message : "Некорректный адрес."); return; }
    setNavigationError("");
    setAddressValue(nextUrl);
    if(nextUrl.startsWith("https://")){
      setPending({tab:activeId,url:nextUrl});
      return;
    }
    setPending(null);
    setTabs((prev) =>
      prev.map((t) => {
        if (t.id !== activeId) return t;

        const history = Array.isArray(t.history) && t.history.length > 0 ? t.history : [t.url];
        const cursor = typeof t.cursor === "number" ? t.cursor : history.length - 1;
        const current = history[cursor] ?? t.url;
        if (current === nextUrl) {
          return { ...t, url: nextUrl, title: browserTabTitle(nextUrl) };
        }

        const nextHistory = history.slice(0, cursor + 1);
        nextHistory.push(nextUrl);
        return {
          ...t,
          url: nextUrl,
          title: browserTabTitle(nextUrl),
          history: nextHistory.slice(-100),language:undefined,
          cursor: Math.min(nextHistory.length,100) - 1,
        };
      })
    );
  };

  useEffect(() => {
    const slug = parseSiteSlug(activeTab?.url || "");
    const site = slug && siteState?.slug === slug ? siteState.site : null;
    const ipfs = activeAddress?.kind === "ipfs" && ipfsState?.root === activeAddress.root ? ipfsState.site : null;
    if (!site && !ipfs) return;
    const pages = ipfs ? ipfs.pages.map(page => page.path) : site?.pages?.map(page => page.path) ?? ["index.html"];
    const onMessage = (event: MessageEvent) => {
      if (event.source !== siteFrameRef.current?.contentWindow || !event.data || event.data.type !== "altnet.local-page" ||
          typeof event.data.path !== "string" || !pages.includes(event.data.path)) return;
      const fragment = event.data.fragment;
      if (fragment !== undefined && (typeof fragment !== "string" || (fragment !== "" && !/^[a-zA-Z0-9_-]{1,128}$/.test(fragment)))) return;
      const base = ipfs ? `ipfs://${ipfs.root}` : `alt://site/${slug}`;
      setActiveUrl(`${base}${event.data.path === "index.html" ? "" : `/${ipfs ? encodeSitePath(event.data.path) : event.data.path}`}${fragment ? `#${fragment}` : ""}`);
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
    // Функция привязана к активной вкладке и публикации.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeId, activeTab?.url, siteState, ipfsState, activeAddress]);

  const deletePublication = async (slug: string, returnHome: boolean) => {
    if (deletingSites.current.has(slug)) return;
    if (!window.confirm("Удалить эту локальную публикацию?")) return;
    deletingSites.current.add(slug);
    try {
      await deletePublishedSite(slug);
      setPublishedError(""); setPublishedToken(value => value + 1);
      if (returnHome) setActiveUrl("alt://home");
    } catch (error) {
      const detail = error instanceof Error && error.message ? ` ${error.message}` : "";
      setPublishedError(`Не удалось полностью удалить публикацию. Проверьте хранилище и повторите попытку.${detail}`);
    } finally {
      deletingSites.current.delete(slug);
    }
  };

  const goBack = () => {
    setNavigationError("");
    setPending(null);
    setTabs((prev) =>
      prev.map((t) => {
        if (t.id !== activeId) return t;
        if (t.cursor <= 0) return t;
        const nextCursor = t.cursor - 1;
        const url = t.history[nextCursor] ?? t.url;
        return { ...t, cursor: nextCursor, url, language:undefined, title: browserTabTitle(url) };
      })
    );
  };

  const goForward = () => {
    setNavigationError("");
    setPending(null);
    setTabs((prev) =>
      prev.map((t) => {
        if (t.id !== activeId) return t;
        if (t.cursor >= t.history.length - 1) return t;
        const nextCursor = t.cursor + 1;
        const url = t.history[nextCursor] ?? t.url;
        return { ...t, cursor: nextCursor, url, language:undefined, title: browserTabTitle(url) };
      })
    );
  };

  const refresh = () => {
    setTabs((prev) =>
      prev.map((t) => (t.id === activeId ? { ...t, reloadToken: Date.now() } : t))
    );
  };

  const newTab = (url = "alt://home") => {
    const u = parseBrowserAddress(url).url;
    // A public destination is only a request for native Tor. Keep it out of
    // history and of the closed-tab stack until the user decides.
    const external = u.startsWith("https://");
    const t = createBrowserTab(external ? "alt://home" : u);
    setPending(external ? {tab:t.id,url:u} : null);
    setTabs((prev) => [...prev, t]);
    setActiveId(t.id);
    setNavigationError("");
    setTimeout(() => addressRef.current?.focus(), 0);
  };

  const closeTab = (id: string) => {
    if (tabs.length <= 1) return;
    const index = tabs.findIndex(tab => tab.id === id);
    if (index < 0) return;
    if(tabs[index].pinned)return;
    closedTabs.current[privacyProfile]=[tabs[index],...closedTabs.current[privacyProfile]].slice(0,12);
    const remaining = tabs.filter(tab => tab.id !== id);
    if (id === activeId) setActiveId((remaining[index] ?? remaining[index - 1] ?? remaining[0]).id);
    setTabs(current => current.length > 1 ? current.filter(tab => tab.id !== id) : current);
  };

  function restore(){
    const tab=closedTabs.current[privacyProfile].shift();
    if(!tab){setCopyStatus("Нет закрытых вкладок для восстановления.");return;}
    setTabs(current=>[...current,tab]);setActiveId(tab.id);setNavigationError("");
  }
  function pin(){
    setTabs(current=>{
      const other=current.filter(t=>t.id!==activeId),item={...activeTab,pinned:!activeTab.pinned};
      return [...other.filter(t=>t.pinned),item,...other.filter(t=>!t.pinned)];
    });
  }
  function move(id:string,place:number){
    setTabs(current=>{
      const index=current.findIndex(item=>item.id===id);
      if(index===place||!current[place]||index<0||!!current[place].pinned!==!!current[index].pinned)return current;
      const next=current.slice();
      next.splice(place,0,...next.splice(index,1));
      return next;
    });
  }
  // Хоткеи: Ctrl+T (новая), Ctrl+W (закрыть), Ctrl+L (фокус адреса), Ctrl+R (обновить), Alt+←/→ (история)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (document.querySelector("dialog[open]") || e.defaultPrevented) return;
      const ctrlOrMeta = e.ctrlKey || e.metaKey;
      const k = e.key.toLowerCase();

      if (e.altKey && e.key === "ArrowLeft") {
        e.preventDefault();
        goBack();
        return;
      }
      if (e.altKey && e.key === "ArrowRight") {
        e.preventDefault();
        goForward();
        return;
      }

      if (!ctrlOrMeta) return;
      if (k==="t" && e.shiftKey) {e.preventDefault();restore();}
      else if(k==="h"){e.preventDefault();showPrivacy(true);}
      else if(k==="j"){e.preventDefault();showDownloads(true);}
      else if(k==="d"&&canBookmark&&currentPage){e.preventDefault();changeBookmark(activeTab.url,currentPage.title);}
      else if (k === "t") {
        e.preventDefault();
        newTab();
      } else if (k === "w") {
        e.preventDefault();
        closeTab(activeId);
      } else if (k === "l") {
        e.preventDefault();
        addressRef.current?.focus();
        addressRef.current?.select();
      } else if (k === "r") {
        e.preventDefault();
        refresh();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeId, tabs, activeTab, currentPage, bookmarksState]);

  // Навигация извне (например: конструктор “Опубликовать” -> открыть alt://site/...)
  useEffect(() => {
    if (!navRequest?.url) return;
    setPublishedToken(Date.now());
    setActiveUrl(navRequest.url);
    onNavConsumed(navRequest.token);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [navRequest?.token]);

  // Отправка адреса
  const onSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    submit((pending?.tab===activeId ? pending.url : addressValue).trim());
  };
  function submit(candidate:string){
    if(/^(?:[a-z0-9-]+\.)+[a-z]{2,63}(?:[/?#]|$)/i.test(candidate)&&!/^([^/?#]+)\.(?:alt|onion)(?:[/?#]|$)/i.test(candidate))candidate="https://"+candidate;
    if (onOpenContact && isContactLink(candidate)) {
      setAddressValue(""); onOpenContact(candidate); return;
    }
    const mark=bookmarks.find(m=>m.title.toLowerCase()===candidate.toLowerCase());
    if(mark&&!candidate.includes(":")&&!candidate.includes("/")&&!/^[a-z0-9-]+$/.test(candidate)){setActiveUrl(mark.url);return;}
    if(onDiscover&&candidate.length<=96&&/[^a-z0-9-]/.test(candidate)&&!/[:@/?#.\\]/.test(candidate)&&/^[\p{L}\p{N} -]+$/u.test(candidate)){
      onDiscover(candidate);return;
    }
    setActiveUrl(candidate);
  };

  const copyText = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopyStatus("Адрес скопирован.");
    } catch {
      setCopyStatus("Не удалось скопировать адрес. Выделите и скопируйте его вручную.");
    }
  };

  const deleteIpfsCopy = async (root: string) => {
    if (deletingIpfs.current.has(root) || !window.confirm("Удалить локальную копию IPFS в выбранном профиле? Старые копии, другие профили, закладки и публикации сохранятся.")) return;
    deletingIpfs.current.add(root);
    try {
      const { deleteCachedSite } = await import("../core/sites/ipfsSiteCache");
      await deleteCachedSite(root, privacyProfile);
      setIpfsDeleteError("");
      setIpfsState(current => current?.root === root ? { root, loading: false, site: null, error: "" } : current);
    } catch {
      setIpfsDeleteError("Не удалось удалить локальную копию IPFS; повторите попытку.");
    } finally { deletingIpfs.current.delete(root); }
  };

  const copyOldIpfs = async (root: string) => {
    if (copyingIpfs.current) return;
    copyingIpfs.current = true;
    setCopyingIpfsVisible(true);
    setIpfsDeleteError("");
    try {
      const { copyLegacyCachedSite } = await import("../core/sites/ipfsSiteCache");
      const site = await copyLegacyCachedSite(root, privacyProfile);
      if (!site) throw new Error("Старая общая копия с этим CID не найдена.");
      setIpfsState(current => current?.root === root ? { root, loading: false, site, error: "" } : current);
    } catch (error) {
      setIpfsDeleteError(error instanceof Error ? error.message : "Не удалось проверить и скопировать старую копию IPFS.");
    } finally { copyingIpfs.current = false; setCopyingIpfsVisible(false); }
  };

  // В клиенте Ubuntu доступен также поиск у контактов и на своём диске без статического пира.
  const nativeMesh = window.location.protocol === "resource:" && window.location.hostname === "altnet-workspace" &&
    window.altNetRecords?.linuxSites === true;
  const [webMesh, setWebMesh] = useState(false);
  const winMesh = privacyProfile==="fast" && location.protocol==="resource:" && location.hostname==="altnet-workspace" ?
    window.altNetSecurity?.windowsMesh : undefined;
  const [connected,setConnected]=useState(false);
  const [checking,setChecking]=useState(false);
  const [meshError,setMeshError]=useState("");
  const meshRevision=useRef(0), meshChanging=useRef(false);
  useEffect(()=>{
    let active=true;
    meshRevision.current++;meshChanging.current=false;
    setConnected(false);setMeshError("");setChecking(false);
    if(!winMesh)return;
    let reading=false;
    const refresh=async()=>{
      if(reading||meshChanging.current)return;
      reading=true;
      const at=meshRevision.current;
      try{const ready=await winMesh("meshState");if(active&&at===meshRevision.current)setConnected(ready);}
      catch{if(active&&at===meshRevision.current)setConnected(false);}
      finally{reading=false;}
    };
    void refresh();
    const timer=window.setInterval(()=>{if(!document.hidden)void refresh();},5000);
    return ()=>{active=false;window.clearInterval(timer);};
  },[winMesh]);
  async function toggleMesh(){
    if(!winMesh||checking||meshChanging.current)return;
    const at=++meshRevision.current;meshChanging.current=true;
    setChecking(true);setMeshError("");
    try{const ready=await winMesh(connected?"meshStop":"meshStart");if(at===meshRevision.current)setConnected(ready);}
    catch{if(at!==meshRevision.current)return;setConnected(false);setMeshError("Связь не подтверждена. Проверьте вход в AltNet, адрес, ключ и доступность узла.");}
    finally{if(at===meshRevision.current){meshChanging.current=false;setChecking(false);}}
  }
  const meshConfigured = privacyProfile === "fast" && (winMesh ? connected : nativeMesh || webMesh);
  useEffect(() => {
    const token = document.querySelector<HTMLMetaElement>('meta[name="altnet-session"]')?.content;
    if (nativeMesh || !token || privacyProfile !== "fast") return;
    const controller = new AbortController();
    fetch("/api/sites/mesh-route", { mode: "same-origin", cache: "no-store", redirect: "error",
      headers: { "X-AltNet-Session": token }, signal: controller.signal })
      .then(async response => response.ok && (await response.json()).configured === true)
      .then(configured => { if (!controller.signal.aborted) setWebMesh(configured); })
      .catch(() => { if (!controller.signal.aborted) setWebMesh(false); });
    return () => controller.abort();
  }, [nativeMesh, privacyProfile]);

  const importCar = async (source: "file" | "onion" | "mesh") => {
    if (carImportBusy.current || (source === "file" && !carFile)) return;
    if (source === "onion" && privacyProfile !== "anon") {
      setCarError("Быстрый маршрут пока не подключён. Для получения сайта через Tor выберите анонимный профиль.");
      return;
    }
    if (source === "mesh" && (privacyProfile !== "fast" || !meshConfigured)) return;
    const controller = new AbortController();
    carAbort.current = controller;
    carImportBusy.current = true;
    setCarLoading(true);
    setCarError("");
    try {
      const site = await importSiteCar(source==="file"?{source,file:carFile}:source==="onion"?{source,onion:onionAddress}:{source},
        carCid,privacyProfile,controller.signal);
      if (controller.signal.aborted) return;
      const {parseBrowserRoot} = await import("../core/sites/siteCid");
      if (controller.signal.aborted) return;
      if (source === "mesh" || parseBrowserRoot(site.root).code !== 0x71) {
        setCarFile(null); setCarCid(""); setActiveUrl(`ipfs://${site.root}`); return;
      }
      const home = site.pages.find(page => page.path === "index.html");
      if (!home) throw new Error("В пакете нет главной страницы.");
      const meta = await upsertPublishedSite({title:site.title || home.title || "Сайт",html:home.html,...(site.pages.length > 1 ? {pages:site.pages} : {})});
      setPublishedToken(Date.now());
      setCarFile(null);
      setCarCid("");
      setActiveUrl(`alt://site/${meta.slug}`);
    } catch (error) {
      setCarError(error instanceof Error ? error.message : "Не удалось проверить пакет сайта.");
    } finally {
      if (carAbort.current === controller) carAbort.current = null;
      carImportBusy.current = false;
      setCarLoading(false);
    }
  };

  const openOnionShare = async (address: Extract<NonNullable<typeof activeAddress>, { kind: "onion-share" }>) => {
    if (carImportBusy.current) return;
    if (privacyProfile !== "anon") {
      setCarError("Быстрый маршрут пока не подключён. Для получения сайта через Tor выберите анонимный профиль.");
      return;
    }
    const controller = new AbortController();
    carAbort.current = controller;
    const originalTab = activeTab;
    carImportBusy.current = true;
    setCarLoading(true);
    setCarError("");
    try {
      const { fetchOnionCar } = await import("../core/sites/onionCar");
      const bytes = await fetchOnionCar(address.onion, address.root, privacyProfile, controller.signal);
      if (controller.signal.aborted) return;
      const { cacheVerifiedSite } = await import("../core/sites/ipfsSiteCache");
      await cacheVerifiedSite(bytes, address.root, privacyProfile, controller.signal, "preview");
      const nextUrl = `ipfs://${address.root}`;
      setTabs(previous => previous.map(tab => {
        // A completed download must not redirect a tab that the user has since navigated.
        if (tab !== originalTab || tab.url !== address.url) return tab;
        const history = tab.history.slice(0, tab.cursor + 1).concat(nextUrl);
        return { ...tab, url: nextUrl, title: browserTabTitle(nextUrl), history:history.slice(-100),language:undefined, cursor: Math.min(history.length,100) - 1 };
      }));
    } catch (error) {
      setCarError(error instanceof Error ? error.message : "Не удалось проверить пакет сайта.");
    } finally {
      if (carAbort.current === controller) carAbort.current = null;
      carImportBusy.current = false;
      setCarLoading(false);
    }
  };

  const renderHome = () => {
    return (
      <div className="browser-home">
        <StartPage localSites={publishedSites} profile={privacyProfile} marks={bookmarks} submit={submit} links={sections} open={setActiveUrl}
          downloads={()=>showDownloads(true)} bookmarks={()=>setBookmarksOpen(true)} discover={onDiscover}/>
        {winMesh && <section className="browser-integration" aria-label="Быстрая сеть Windows">
          <div><strong>Yggdrasil · {checking?"Проверяем связь":connected?"Узел отвечает":"Нет подключения"}</strong>
            <p role="status">{meshError || (connected?"Введите ipfs://CID и выберите получение через Yggdrasil. При блокировке приложения связь закроется.":"Вставьте приглашение alt://join/v2/… или адрес узла с ключом. AltNet проверит подпись и подберёт доступную точку. Настройки сети Windows останутся прежними.")}</p>
          </div>
          <button type="button" disabled={checking} onClick={()=>void toggleMesh()}>{checking?"Подождите…":connected?"Отключить":"Подключить узел"}</button>
        </section>}
        <div className="bd-heading"><strong>Медиасервисы</strong><small>Переход по подтверждению</small></div>
        <Launchpad open={url=>newTab(url)}/>
        <details ref={importRef} className="rounded-2xl border border-white/10 bg-white/5 p-4 text-white/80">
          <summary className="cursor-pointer font-semibold">Открыть IPFS-пакет CAR с устройства</summary>
          <p className="mt-2 text-sm text-white/70">Импорт пакета AltNet с файла или через Tor добавит сайт в общий список локальных публикаций. Чтобы оставить копию только в выбранном профиле, введите ipfs://CID в адресную строку и откройте файл там. Сверьте CID с автором отдельно.</p>
          <label className="mt-3 block text-sm">CID сайта
            <input aria-label="CID сайта для импорта" value={carCid} onChange={event => setCarCid(event.target.value)} disabled={carLoading} autoComplete="off" spellCheck={false} className="mt-1 block w-full rounded border border-white/20 bg-[#0c0f1a] p-2 text-white" />
          </label>
          <label className="mt-3 block text-sm">Файл CAR
            <input aria-label="Файл CAR" type="file" accept=".car,application/vnd.ipld.car" disabled={carLoading} onChange={event => setCarFile(event.target.files?.[0] ?? null)} className="mt-1 block w-full text-sm" />
          </label>
          <button type="button" disabled={carLoading || !carFile || !carCid.trim()} onClick={() => void importCar("file")} className="mt-3 rounded bg-indigo-600 px-3 py-2 text-white disabled:opacity-40">{carLoading ? "Проверяем…" : "Проверить и открыть"}</button>
          <div className="mt-4 border-t border-white/10 pt-3">
            <p className="text-sm text-white/70">Или получите CAR от известного onion-шлюза IPFS через подключённый Tor. Автоматический поиск участников и постоянная сетевая публикация пока не подключены.</p>
            <label className="mt-3 block text-sm">Адрес onion-шлюза
              <input aria-label="Адрес onion-шлюза" value={onionAddress} onChange={event => setOnionAddress(event.target.value)} disabled={carLoading} autoComplete="off" spellCheck={false} placeholder="адрес.onion" className="mt-1 block w-full rounded border border-white/20 bg-[#0c0f1a] p-2 text-white" />
            </label>
            <button type="button" disabled={privacyProfile !== "anon" || carLoading || !onionAddress.trim() || !carCid.trim()} onClick={() => void importCar("onion")} className="mt-3 rounded bg-indigo-600 px-3 py-2 text-white disabled:opacity-40">{carLoading ? "Загружаем и проверяем…" : "Получить через Tor и открыть"}</button>
            {privacyProfile === "fast" && meshConfigured && <button type="button" disabled={carLoading || !carCid.trim()} onClick={() => void importCar("mesh")} className="mt-3 rounded bg-indigo-600 px-3 py-2 text-white disabled:opacity-40">Получить через Yggdrasil и открыть</button>}
            {privacyProfile === "fast" && !meshConfigured && <p className="mt-2 text-sm text-amber-300">Для получения пакета подключите доверенный узел Yggdrasil.</p>}
          </div>
          {carError && <p role="alert" className="mt-2 text-sm text-amber-300">{carError}</p>}
        </details>

        <div className="rounded-2xl border border-white/10 bg-white/5 p-6 text-white/80">
          <div className="flex items-center justify-between gap-3">
            <div className="text-white/90 font-semibold">Локальные сайты</div>
            <div className="text-white/50 text-xs">{publishedSites.length} шт.</div>
          </div>

          {publishedLoading ? <div role="status" className="mt-3 text-sm text-white/60">Загружаем локальные публикации…</div> : publishedSites.length === 0 && publishedError ? null : publishedSites.length === 0 ? (
            <div className="mt-3 text-sm text-white/60">
              Пока ничего не опубликовано. Нажмите <span className="text-white/90">«Создать / опубликовать сайт»</span>.
            </div>
          ) : (
            <div className="mt-3 divide-y divide-white/10">
              {publishedSites.map((s) => {
                const url = `alt://site/${s.slug}`;
                return (
                  <div key={s.slug} className="py-3 flex items-center gap-3">
                    <button
                      type="button"
                      onClick={() => setActiveUrl(url)}
                      className="text-left flex-1 min-w-0"
                      title={url}
                    >
                      <div className="text-white/90 font-medium truncate">{s.title}</div>
                      <div className="text-white/50 text-xs truncate">{url}</div>
                      <div className="text-white/40 text-[11px]">обновлён: {fmtTime(s.updatedAt)}</div>
                    </button>

                    <button
                      type="button"
                      onClick={() => copyText(url)}
                      className="px-2 py-1 rounded-md bg-white/10 hover:bg-white/20 text-white/80 text-xs"
                      title="Скопировать адрес"
                    >
                      Копировать
                    </button>
                    <button
                      type="button"
                      onClick={() => void deletePublication(s.slug, false)}
                      className="px-2 py-1 rounded-md bg-white/10 hover:bg-white/20 text-white/80 text-xs"
                      title="Удалить локальную публикацию"
                    >
                      Удалить
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
        <section className="browser-integration" aria-label="Браузер AltNet">
          <div>
            <strong>Нативный браузер AltNet</strong>
            <p>Вкладки клиента открывают локальные сайты Alt и проверенные копии IPFS. Для обычных сайтов выберите анонимный профиль и подключите Tor. Вернуться к разделам можно кнопкой «← AltNet».</p>
            {standaloneStatus && <p role="status">{standaloneStatus}</p>}
          </div>
          {window.altNetSecurity?.torWeb && privacyProfile==="anon" && <button type="button" onClick={()=>void window.altNetSecurity?.torWeb?.("connect","").catch(()=>setNavigationError("Проверьте приватный режим и настройки Tor. Прямой выход отключён."))}>Вкладки и подключение Tor</button>}
          {standaloneAvailable && <button type="button" disabled={privacyProfile !== "anon" || standaloneStarting} onClick={() => void openStandaloneBrowser()}>
            {standaloneStarting ? "Запускаем…" : "Открыть отдельное окно"}
          </button>}
          {standaloneAvailable && privacyProfile !== "anon" && <p>Запуск из быстрого профиля отключён: отдельный браузер пока не использует его маршрут.</p>}
        </section>
        <details className="browser-profile-notice">
          <summary>Профиль AltNet: {privacyProfile === "anon" ? "анонимный" : "приватный быстрый"} · правила доступа</summary>
          <p>Вкладки, закладки, перевод и сохранённые копии IPFS разделены по профилям. Локальные публикации конструктора общие для устройства. Получение сайта с указанного onion-адреса использует управляемый Tor; при недоступности Tor прямое подключение не выполняется.</p>
        </details>
      </div>
    );
  };

  const renderSite = (slug: string, path: string | null) => {
    const state = siteState?.slug === slug ? siteState : null;
    const url = activeTab?.url || `alt://site/${slug}`;

    if (!state || state.loading) return <div role="status" className="p-6 text-sm text-white/70">Открываем локальную публикацию…</div>;
    if (state.error) return <div role="alert" className="rounded-2xl border border-amber-400/50 p-6 text-amber-100">{state.error}</div>;
    const site = state.site;

    if (!site) {
      return (
        <div className="rounded-2xl border border-white/10 bg-white/5 p-6 text-white/80">
          <div className="text-white/90 text-xl font-semibold mb-2">Сайт не найден</div>
          <div className="text-white/70 text-sm">
            Публикация <span className="text-white/90">{url}</span> отсутствует на этом устройстве.
          </div>
          <div className="mt-4 flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => setActiveUrl("alt://home")}
              className="px-3 py-2 rounded-lg bg-white/10 hover:bg-white/20"
            >
              На главную
            </button>
            <button
              type="button"
              onClick={onOpenBuilder}
              className="px-3 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white"
            >
              Открыть конструктор
            </button>
          </div>
        </div>
      );
    }

    const page = path === "index.html" ? { title: site.title, html: site.html } : site.pages?.find(item => item.path === path);
    if (!page) return <div role="alert" className="rounded-2xl border border-white/10 bg-white/5 p-6 text-white/80">
      Страница отсутствует в локальной публикации. <button type="button" className="underline" onClick={() => setActiveUrl(`alt://site/${slug}`)}>На главную сайта</button>
    </div>;

    return (
      <div className="browser-reader">
        {site.storageWarning && <p role="alert" className="browser-reader-warning">{site.storageWarning}</p>}
        <LocalSiteFrame translation={translation} key={`${activeTab.id}:${activeTab.url}:${activeTab.reloadToken}:${publishedToken}`}
          frameRef={siteFrameRef} title={page.title} html={page.html} className="browser-page-frame"
          paths={site.pages?.map(item => item.path) ?? ["index.html"]} fragment={url.split("#")[1] || ""}
        />
      </div>
    );
  };

  const renderExternal=(url:string)=><WebVisit key={url} profile={privacyProfile} address={url}
    close={()=>{setPending(null);setAddressValue(activeTab.url);}} settings={()=>showPrivacy(true)}/>;

  const renderIpfs = (address: Extract<NonNullable<typeof activeAddress>, { kind: "ipfs" }>) => {
    const state = ipfsState?.root === address.root ? ipfsState : null;
    if (!state || state.loading) return <div role="status" className="p-6 text-sm text-white/70">Проверяем локальную копию IPFS…</div>;
    if (state.error) return <div role="alert" className="rounded-2xl border border-amber-400/50 p-6 text-amber-100">{state.error} <button type="button" className="underline" onClick={() => void deleteIpfsCopy(address.root)}>Удалить копию IPFS</button></div>;
    if (!state.site) return <div className="rounded-2xl border border-white/10 bg-white/5 p-6 text-white/80">
      <ProfileSiteImport key={JSON.stringify([privacyProfile,activeTab.id,address.url,activeTab.reloadToken])}
        profile={privacyProfile} root={address.root} path={address.path} mesh={meshConfigured}
        onReady={site=>setIpfsState(current=>current?.root===site.root?{...current,site,loading:false,error:""}:current)}/>
      <button type="button" disabled={copyingIpfsVisible} className="mt-3 mr-2 rounded bg-white/10 px-3 py-2 disabled:opacity-50" onClick={() => void copyOldIpfs(address.root)}>{copyingIpfsVisible ? "Проверяем…" : "Скопировать старую копию"}</button>
      <button type="button" className="mt-3 rounded bg-white/10 px-3 py-2" onClick={() => { setCarCid(address.root); setActiveUrl("alt://home"); }}>На главную</button>
    </div>;
    const page = state.site.pages.find(item => item.path === address.path);
    if (!page) return <div role="alert" className="p-6 text-amber-100">Страница отсутствует в проверенном пакете. <button type="button" className="underline" onClick={() => setActiveUrl(`ipfs://${address.root}`)}>На главную сайта</button></div>;
    return <div className="browser-reader">
      {state.site.film ? <p role="note">Видео загружается по частям. Для хранения ролика откройте «Медиатеку» и укажите ссылку на сам ролик.</p> : state.site.partial ? <SaveReadingCopy key={`${privacyProfile}:${address.url}`} profile={privacyProfile} root={address.root} onSaved={()=>setIpfsState(old=>old?.site===state.site?{...old,site:{...state.site!,partial:false}}:old)}/> : privacyProfile==="anon" && <TorCopies key={address.root} cid={address.root}/>}
      <LocalSiteFrame translation={translation} key={`${activeTab.id}:${address.url}:${activeTab.reloadToken}`} frameRef={siteFrameRef} title={page.title} html={page.html} paths={state.site.pages.map(item => item.path)} fragment={address.fragment} assetCount={state.site.assetCount} loadMedia={state.site.loadMedia} resources={state.site.resources} pagePath={page.path} className="browser-page-frame" />
    </div>;
  };

  // Контент вкладки
  const renderPage = () => {
    const url = activeTab?.url || "alt://home";
    if (url === "alt://home") return renderHome();
    if (activeAddress?.kind === "ipfs") return renderIpfs(activeAddress);
    if (activeAddress?.kind === "onion-share") {
      const address = activeAddress;
      return <div className="rounded-2xl border border-white/10 bg-white/5 p-6 text-white/80">
        <h2 className="text-xl font-semibold text-white">Получить сайт через Tor</h2>
        <p className="mt-2 text-sm">Ссылка указывает на временную раздачу. При загрузке узел увидит запрос к сайту; содержимое будет проверено по CID, но авторство не подтверждено.</p>
        <p className="mt-3 break-all text-sm">Узел: <code>{address.onion}</code></p>
        <p className="break-all text-sm">CID: <code>{address.root}</code></p>
        <button type="button" disabled={privacyProfile !== "anon" || carLoading} onClick={() => void openOnionShare(address)} className="mt-4 rounded bg-indigo-600 px-3 py-2 text-white disabled:opacity-40">{carLoading ? "Загружаем и проверяем…" : "Получить и открыть"}</button>
        {privacyProfile === "fast" && <p className="mt-2 text-sm text-amber-300">Ссылка onion доступна только в анонимном профиле через Tor.</p>}
        {carError && <p role="alert" className="mt-3 text-amber-300">{carError}</p>}
      </div>;
    }
    if (url.startsWith("alt://site/")) {
      const slug = parseSiteSlug(url);
      if (!slug) return <div role="alert" className="p-6 text-amber-100">Некорректный адрес сайта.</div>;
      return renderSite(slug, parseSitePath(url));
    }
    if (url.startsWith("http://") || url.startsWith("https://")) return renderExternal(url);

    return (
      <div className="rounded-2xl border border-white/10 bg-white/5 p-6 text-white/80">
        <div className="text-white/90 text-xl font-semibold mb-2">Неподдерживаемый адрес</div>
        <div className="text-white/70 text-sm">
          URL: <span className="text-white/90">{url}</span>
        </div>
      </div>
    );
  };

  return (
    <div className="browser-workspace">
      <div className="browser-chrome">
      <div className="browser-tab-strip">
        {returnTo && <button type="button" onClick={returnTo.action} className="browser-return" aria-label={returnTo.label} title={`Вернуться: ${returnTo.label}`}>
          <ArrowLeft size={16} aria-hidden="true" />
          {returnTo.callsign && <RoomMark motif="callsign" roomId={returnTo.callsign} />}
          <span>{returnTo.label}</span>
        </button>}
        <div role="tablist" aria-label="Вкладки браузера" className="browser-tabs" onKeyDown={event => {
          if (!(event.target instanceof HTMLElement) || event.target.getAttribute("role") !== "tab" || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
          const index = tabs.findIndex(tab => tab.id === activeId);
          const next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 : (index + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
          event.preventDefault();
          setActiveId(tabs[next].id);
          setNavigationError("");
          const buttons = event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]');
          buttons[next]?.focus();
        }}>
          {tabs.map((t,index) => (
            <div key={t.id} draggable onDragStart={e=>{dragged.current=t.id;e.dataTransfer.setData("application/x-altnet-tab",t.id);}}
              onDragOver={e=>{if(dragged.current)e.preventDefault();}} onDragEnd={()=>{dragged.current="";}}
              onDrop={e=>{e.preventDefault();if(dragged.current)move(dragged.current,index);dragged.current="";}}
              onAuxClick={e=>{if(e.button===1)closeTab(t.id);}} className={`browser-tab ${t.id === activeId ? "browser-tab--active" : ""}`}>
              <button ref={t.id === activeId ? selectedTabRef : undefined} type="button" role="tab" aria-selected={t.id === activeId} tabIndex={t.id === activeId ? 0 : -1} onClick={() => { setActiveId(t.id); setNavigationError(""); }} className="browser-tab-label" title={t.url}>{t.pinned?<Pin size={14}/>:<Globe2 size={15} aria-hidden="true" />}<span>{t.title}</span></button>
              {!t.pinned&&<button type="button" disabled={tabs.length === 1} onClick={() => closeTab(t.id)} className="browser-tab-close" aria-label={`Закрыть вкладку ${t.title}`} title="Закрыть вкладку"><X size={14} /></button>}
            </div>
          ))}
        </div>
          <button
            onClick={() => newTab()}
            type="button"
            className="browser-new-tab"
            title="Новая вкладка (Ctrl+T)"
            aria-label="Новая вкладка"
          >
            <Plus size={16} />
          </button>
        <div className="browser-tab-tools">
          <button type="button" className="browser-icon-button" aria-label="Загрузки браузера" onClick={()=>showDownloads(true)} title="Загрузки (Ctrl+J)"><Download size={17}/></button>
          <DownloadButton key={privacyProfile} browser/>
          {canBookmark && <a href={siteTabHash(activeTab.url, privacyProfile)} target="_blank" rel="noopener noreferrer" className="browser-icon-button" aria-label="Открыть во вкладке браузера" title="Открыть во вкладке браузера"><ExternalLink size={16} /></a>}
          {securityActions && <button type="button" className="browser-panic" aria-label="Паника" aria-pressed={securityActions.panic} onClick={securityActions.togglePanic} title={securityActions.panic ? "Выключить режим паники" : "Включить режим паники"}>
            <ShieldAlert size={17} aria-hidden="true" />{securityActions.panic && <span>Паника</span>}
          </button>}
          <button type="button" className="browser-icon-button" aria-label="Меню браузера" title="Меню браузера" aria-haspopup="dialog" onClick={() => menuRef.current?.showModal()}><Ellipsis size={19} /></button>
        </div>
      </div>

      <div className="browser-toolbar">
        <div className="browser-navigation">
        <button
          type="button"
          onClick={goBack}
          disabled={!canGoBack}
          className="browser-icon-button"
          title="Назад (Alt+←)"
          aria-label="Назад"
        >
          <ArrowLeft size={18} />
        </button>
        <button
          type="button"
          onClick={goForward}
          disabled={!canGoForward}
          className="browser-icon-button"
          title="Вперёд (Alt+→)"
          aria-label="Вперёд"
        >
          <ArrowRight size={18} />
        </button>
        <button
          type="button"
          onClick={refresh}
          className="browser-icon-button"
          title="Обновить (Ctrl+R)"
          aria-label="Обновить"
        >
          <RotateCw size={18} />
        </button>
        <button type="button" onClick={() => setActiveUrl("alt://home")} className="browser-icon-button" title="Домашняя страница" aria-label="Домашняя страница"><House size={18} /></button>
        </div>

        {/* Адресная строка */}
        <form onSubmit={onSubmit} className="browser-address">
          <Globe2 size={16} className="browser-address-icon" aria-hidden="true" />
          <input
            ref={addressRef}
            value={pending?.tab===activeId ? pending.url : addressValue}
            onChange={(e) => {setPending(null);setAddressValue(e.currentTarget.value);}}
            onFocus={(e) => e.currentTarget.select()}
            placeholder="Адрес сайта, Alt или IPFS"
            aria-label="Адрес сайта"
            aria-invalid={Boolean(navigationError)}
            aria-describedby={navigationError ? "browser-address-error" : undefined}
            autoComplete="off"
            spellCheck={false}
            className="browser-address-input"
          />
          <button type="button" className="browser-icon-button bd-language" title="Перевод сайтов" aria-label="Перевод сайтов" aria-expanded={tools} onClick={()=>showTools(v=>!v)}><Languages size={17}/></button>
          <button
            type="submit"
            className="browser-address-submit"
            title="Перейти по адресу (Enter)"
            aria-label="Перейти"
          >
            <ArrowRight size={17} aria-hidden="true" />
          </button>
        </form>

        <div className="browser-actions">
        <button type="button" disabled={!canBookmark || !bookmarksReady || Boolean(bookmarksError)} aria-label={bookmarked ? "Убрать страницу из закладок" : "Добавить страницу в закладки"}
          aria-pressed={bookmarked} title={bookmarked ? "Убрать страницу из закладок" : "Добавить страницу в закладки"}
          onClick={() => activeTab && currentPage && changeBookmark(activeTab.url, currentPage.title)}
          className="browser-icon-button"><Star size={18} fill={bookmarked ? "currentColor" : "none"} /></button>
        <button type="button" aria-expanded={bookmarksOpen} aria-controls="browser-bookmarks" onClick={() => setBookmarksOpen(value => !value)} className="browser-bookmarks-button" aria-label={`Закладки ${bookmarks.length}`} title="Закладки"><BookMarked size={16} aria-hidden="true"/><span>Закладки {bookmarks.length}</span></button>

        <button
          type="button"
          onClick={onOpenBuilder}
          className="browser-create-button"
          title="Открыть конструктор сайта"
          aria-label="Создать сайт"
        >
          <Pencil size={14} aria-hidden="true" /><span>Создать сайт</span>
        </button>
        </div>
      </div>
      </div>

      <div className="browser-notices">
      {(tools||translation&&canBookmark)&&<div className="bd-translation">
        {tools&&<>
          <select aria-label="Язык перевода" value={preference.target} onChange={e=>configure(e.target.value as Language,preference.auto)}>
            <option value="ru">Английский → Русский</option><option value="en">Русский → Английский</option>
          </select>
          <label><input type="checkbox" checked={preference.auto} onChange={e=>configure(preference.target,e.target.checked)}/> Автоперевод сайтов Alt и IPFS</label>
          {!translation&&canBookmark&&<button type="button" onClick={()=>chooseLanguage(preference.target)}>Перевести</button>}
          {privacyProfile==="anon"&&<button type="button" onClick={()=>showPrivacy(true)}>Перевод сайтов Tor</button>}
          <small>Локально, без отправки текста</small>
        </>}
        {translation&&canBookmark&&<><span role="status">{status==="busy"?"Переводим на устройстве…":status==="failed"?"Показан оригинал. Модель недоступна или страница слишком велика.":status==="done"?"Переведено · "+(language==="ru"?"Русский":"Английский"):"Нет текста для перевода"}</span>
          <button type="button" onClick={()=>chooseLanguage("original")}>{status==="busy"?"Отменить перевод":"Показать оригинал"}</button></>}
        {tools&&<button type="button" aria-label="Закрыть настройки перевода" onClick={()=>showTools(false)}><X size={14}/></button>}
      </div>}

      {publishedError && <div role="alert" className="rounded-lg border border-amber-500/50 bg-amber-950/70 p-3 text-sm text-amber-100">{publishedError} <button type="button" className="underline" onClick={() => setPublishedToken(value => value + 1)}>Повторить</button></div>}
      {bookmarksError && <div role="alert" className="rounded-lg border border-amber-500/50 bg-amber-950/70 p-3 text-sm text-amber-100">{bookmarksError}</div>}
      {ipfsDeleteError && <div role="alert" className="rounded-lg border border-amber-500/50 bg-amber-950/70 p-3 text-sm text-amber-100">{ipfsDeleteError}</div>}
      {copyStatus && <div role="status" className="rounded-lg border border-white/20 p-2 text-sm text-white/80">{copyStatus} <button type="button" className="underline" onClick={() => setCopyStatus("")}>Закрыть</button></div>}
      {navigationError && <p id="browser-address-error" role="alert" className="rounded-lg border border-amber-500/50 bg-amber-950/70 px-3 py-2 text-sm text-amber-100">{navigationError}</p>}
      {reputationCid && currentPage && <ReputationControl profile={privacyProfile} kind="content" id={reputationCid} label={currentPage.title}/>}
      {bookmarksOpen && <section id="browser-bookmarks" aria-label="Закладки" className="rounded-xl border border-white/10 bg-white/5 p-4">
        <p className="text-sm text-white/70">Закладки сохраняются на этом устройстве отдельно для выбранного профиля. Адреса указывают на локальные копии сайтов.</p>
        {bookmarksReady && bookmarksState.legacyPresent && <div className="mt-3 text-sm text-white/70">Ранее созданные общие закладки сохранены. Их можно скопировать в текущий профиль; исходный список останется на месте. <button type="button" className="underline" onClick={() => {
          try { setBookmarksState({ ...bookmarksState, items: copyLegacyBookmarks(localStorage, privacyProfile), error: "" }); }
          catch (error) { setBookmarksState({ ...bookmarksState, error: error instanceof Error ? error.message : "Не удалось скопировать закладки." }); }
        }}>Скопировать старые закладки</button></div>}
        <BookmarkList items={bookmarks} open={(url,tab)=>{if(tab)newTab(url);else setActiveUrl(url);setBookmarksOpen(false);}}
          remove={m=>changeBookmark(m.url,m.title)} close={()=>setBookmarksOpen(false)}
          change={(item,title,folder)=>{
            if(!bookmarksReady)return false;
            try{setBookmarksState({...bookmarksState,items:editBookmark(localStorage,privacyProfile,item,title,folder),error:""});return true;}
            catch{setCopyStatus("Не удалось изменить закладку. Проверьте название и откройте её заново.");return false;}
          }}/>
      </section>}

      </div>
      <div className="browser-viewport">{pending?.tab===activeId?renderExternal(pending.url):renderPage()}</div>
      {privacy&&<BrowserPrivacy profile={privacyProfile} closed={closedTabs.current[privacyProfile].map(t=>t.title)}
        open={url=>{showPrivacy(false);setActiveUrl(url);}}
        clear={()=>{
          setPending(null);setAddressValue(activeTab.url);
          closedTabs.current[privacyProfile]=[];
          setTabs(list=>list.map(t=>({...t,history:[t.url],cursor:0})));
        }} close={()=>showPrivacy(false)}/>}

      {downloads&&<OfflineSites profile={privacyProfile} marks={bookmarks} close={()=>showDownloads(false)}
        open={url=>{newTab(url);showDownloads(false);}}
        importFile={()=>{showDownloads(false);setActiveUrl("alt://home");requestAnimationFrame(()=>{
          const panel=importRef.current;if(panel){panel.open=true;panel.scrollIntoView({block:"start"});}
        });}}/>}
      <dialog ref={menuRef} className="browser-menu" aria-label="Меню браузера">
        <header><h2>Меню браузера</h2><button type="button" className="browser-icon-button" autoFocus aria-label="Закрыть меню браузера" onClick={() => menuRef.current?.close()}><X size={19} /></button></header>
        <p>Профиль AltNet · {privacyProfile === "anon" ? "Анонимный" : "Приватный быстрый"}</p>
        <div className="browser-menu-actions bd-tab-menu">
          <button className="browser-menu-action" onClick={()=>{menuRef.current?.close();pin();}}>{activeTab.pinned?<><PinOff size={16}/>Открепить вкладку</>:<><Pin size={16}/>Закрепить вкладку</>}</button>
          <button className="browser-menu-action" onClick={()=>{menuRef.current?.close();newTab(activeTab.url);}}><Copy size={16}/>Дублировать</button>
          <button className="browser-menu-action" onClick={()=>{menuRef.current?.close();restore();}}><Undo2 size={16}/>Вернуть закрытую вкладку</button>
          {([-1,1] as const).map(d=>{
            const next=tabs.findIndex(t=>t.id===activeId)+d;
            return <button key={d} className="browser-menu-action" disabled={!tabs[next]||!!tabs[next].pinned!==!!activeTab.pinned} onClick={()=>move(activeId,next)}>{d===-1?"Сдвинуть влево":"Сдвинуть вправо"}</button>;
          })}
        </div>
        <button type="button" className="browser-menu-action" onClick={()=>{menuRef.current?.close();showPrivacy(true);}}><History size={17}/>История и приватность</button>
        {securityActions && <button type="button" className="browser-menu-action" onClick={() => { menuRef.current?.close(); securityActions.openProfile(); }}>Настройки профиля</button>}
        {onDiscover&&activeAddress?.kind==="ipfs"&&<button type="button" className="browser-menu-action"
          onClick={()=>{menuRef.current?.close();onDiscover(activeAddress.root);}}>Найти публикацию в «Путешествиях»</button>}
        {currentPage && (currentIpfs || currentSite) && <section>
          <h3>{currentPage.title}</h3>
          <code>{activeTab.url}</code>
          <p>{currentIpfs?.partial ? "Вкладка получает только нужные части сайта. Каждый блок проверяется по CID. Авторство не подтверждено." : currentIpfs ? "Копия проверена по CID. Авторство не подтверждено. Скрипты и внешние ресурсы сайта отключены." : "Локальная публикация. Внешние ссылки, формы и медиа отключены в этом режиме просмотра."}</p>
          <div className="browser-menu-actions">
            <button type="button" className="browser-menu-action" onClick={() => { menuRef.current?.close(); void copyText(activeTab.url); }}>Копировать адрес</button>
            {!currentIpfs?.partial && <button type="button" className="browser-menu-action" onClick={() => {
              menuRef.current?.close();
              if (activeAddress?.kind === "ipfs") void deleteIpfsCopy(activeAddress.root);
              else if (activeSlug) void deletePublication(activeSlug, true);
            }}>{currentIpfs ? "Удалить копию IPFS" : "Удалить локальную публикацию"}</button>}
          </div>
        </section>}
      </dialog>
    </div>
  );
}
