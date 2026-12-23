import type {Language,TranslationState} from "../core/sites/localTranslation";
import { useEffect, useMemo, useRef, useState } from "react";
import LocalSiteFrame from "../components/LocalSiteFrame";
import { parseBrowserAddress } from "../core/sites/browserNavigation";
import { workspaceRecords } from "../core/nativeWorkspaceRecords";
import { readCachedSite, verifyCar } from "../core/sites/ipfsSiteCache";
import { getPublishedSite } from "../core/sites/published";
import { encodeSitePath } from "../core/sites/sitePath";
import { parseSiteTabHash, siteTabHash, type SiteTabAddress } from "../core/sites/siteTabAddress";
import type { PublishedPage } from "../core/sites/publishedDb";

import { parseBrowserRoot } from "../core/sites/siteCid";
import { openSitePage, type MediaLoader, type SiteSlice, type PartRequest } from "../core/sites/ipfsSitePackage";

type SiteContent = { loadMedia?: MediaLoader; assetCount?: number; pages: PublishedPage[]; resources?: { path: string; mime: string; data: string }[]; warning?: string };
type LoadState = { key: string; content: SiteContent | null; error: string };

export default function SiteTabView() {
  const [target, setTarget] = useState<SiteTabAddress | null>(() => parseSiteTabHash(window.location.hash));
  const [state, setState] = useState<LoadState | null>(null);
  // Обособленное окно просмотра не читает настройки и закладки основной панели.
  const [choice,choose]=useState<{profile:SiteTabAddress["profile"];target:Language}>();
  const [status,report]=useState<TranslationState>("busy");
  const language=choice?.profile===target?.profile?choice?.target:undefined;
  const translation=useMemo(()=>language?{target:language,report}:undefined,[language]);
  const frame = useRef<HTMLIFrameElement>(null);
  const network = useRef<{key:string; pending:Promise<SiteContent>} | null>(null);
  const key = target ? `${target.profile}:${target.address}` : "";

  useEffect(() => {
    const update = () => setTarget(parseSiteTabHash(window.location.hash));
    window.addEventListener("popstate", update); window.addEventListener("hashchange", update);
    return () => { window.removeEventListener("popstate", update); window.removeEventListener("hashchange", update); };
  }, []);

  useEffect(() => {
    if (!target) return;
    let live = true;
    const current = parseBrowserAddress(target.address);
    const load = async (): Promise<SiteContent | null> => {
      if (current.kind === "ipfs" || current.kind === "onion-share") {
        const site = await readCachedSite(current.root, target.profile, current.kind==="ipfs"?current.path:undefined);
        if (site) return site;
        const records = workspaceRecords();
        if (!records) return null;
        const sourceKey = target.profile + ":" + (current.kind === "ipfs" ? current.root + "/" + current.path : current.url);
        if (network.current?.key === sourceKey) return network.current.pending;
        const read = async (select?: SiteSlice, media?:PartRequest) => {
          const [bytes] = await records.batch("site-transport", [{ profile:target.profile, cid:current.root,
            onion:current.kind === "onion-share" ? current.onion : undefined, ...(select ? { select } : {}), ...media }]);
          if (!(bytes instanceof ArrayBuffer)) throw new Error("Пустой ответ узла");
          return new Uint8Array(bytes);
        };
        const pending = current.kind === "ipfs" && parseBrowserRoot(current.root).code === 0x71
          ? openSitePage(current.root, current.path, read)
          : read().then(bytes => verifyCar(bytes, current.root));
        network.current = {key:sourceKey,pending};
        try { return await pending; } catch (error) { if (network.current?.pending === pending) network.current = null; throw error; }
      }
      if (current.kind === "site") {
        const site = await getPublishedSite(current.slug);
        if (!site) return null;
        const pages = site.pages?.length ? site.pages : [{ path: "index.html", title: site.title, html: site.html }];
        return { pages, warning: site.storageWarning };
      }
      return null;
    };
    load().then(content => { if (live) setState({ key, content, error: "" }); }, () => {
      if (live) setState({ key, content: null, error: "Не удалось прочитать и проверить сайт. Сохранённые данные не изменены." });
    });
    return () => { live = false; };
  }, [key, target]);

  const current = target ? parseBrowserAddress(target.address) : null;
  const content = state?.key === key ? state.content : null;
  const paths = content?.pages.map(page => page.path) ?? [];
  const path = current?.kind === "onion-share" ? "index.html" : current?.kind === "ipfs" || current?.kind === "site" ? current.path : "";
  const page = content?.pages.find(item => item.path === path);

  useEffect(() => { document.title = page ? `${page.title} — AltNet` : "Сайт AltNet"; }, [page]);

  useEffect(() => {
    if (!target || !current || (current.kind !== "site" && current.kind !== "ipfs" && current.kind !== "onion-share") || !content) return;
    const onMessage = (event: MessageEvent) => {
      if (event.source !== frame.current?.contentWindow || !event.data || event.data.type !== "altnet.local-page" ||
          typeof event.data.path !== "string" || !content.pages.some(item => item.path === event.data.path)) return;
      const fragment: unknown = event.data.fragment;
      if (fragment !== undefined && (typeof fragment !== "string" || (fragment !== "" && !/^[a-zA-Z0-9_-]{1,128}$/.test(fragment)))) return;
      const base = current.kind !== "site" ? `ipfs://${current.root}` : `alt://site/${current.slug}`;
      const path = event.data.path === "index.html" ? "" : `/${current.kind !== "site" ? encodeSitePath(event.data.path) : event.data.path}`;
      try {
        const hash = siteTabHash(`${base}${path}${fragment ? `#${fragment}` : ""}`, target.profile);
        history.pushState(null, "", hash);
        setTarget(parseSiteTabHash(hash));
      } catch { /* Некорректная ссылка не меняет страницу. */ }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [target, current, content]);

  return <main className="flex h-dvh min-h-0 flex-col bg-slate-950 text-slate-100">
    <header className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-1 border-b border-slate-700 px-4 py-2 text-sm">
      <strong>AltNet</strong><span className="order-3 w-full min-w-0 break-all text-slate-300 sm:order-none sm:w-auto sm:flex-1">{target?.address ?? "Некорректный адрес"}</span>
      {target && <span className="ml-auto text-xs text-slate-400">{target.profile === "fast" ? "Быстрый профиль" : "Анонимный профиль"}</span>}
      {target&&<select className="max-w-full rounded border border-slate-600 bg-slate-900 p-1 text-xs"
        aria-label="Перевод в этой вкладке" value={language??""}
        onChange={e=>choose(e.target.value?{profile:target.profile,target:e.target.value as Language}:undefined)}>
        <option value="">Оригинал</option><option value="ru">Английский → Русский</option><option value="en">Русский → Английский</option>
      </select>}
      {language&&page&&<small role="status">{status==="busy"?"Переводим…":status==="failed"?"Перевод недоступен. Показан оригинал.":status==="original"?"Нет текста для перевода":"Переведено на устройстве"}</small>}
    </header>
    {!target ? <p role="alert" className="p-5">Некорректная ссылка на локальный сайт.</p> :
      state?.key !== key ? <p role="status" className="p-5">Проверяем сайт…</p> :
      state.error ? <p role="alert" className="p-5">{state.error}</p> :
      !content ? <p role="alert" className="p-5">Локальная копия сайта не найдена в этом профиле браузера.</p> :
      !page ? <p role="alert" className="p-5">Страница отсутствует в локальной копии сайта.</p> : <>
        <p className="shrink-0 bg-slate-900 px-4 py-1 text-xs text-slate-300">{content.loadMedia ? "Страница проверена по CID. Фото по мере прокрутки, видео по нажатию. " : current?.kind !== "site" ? "Копия проверена по CID; автор не подтверждён. " : "Локальная публикация. "}Внешние ресурсы и произвольные скрипты отключены.</p>
        {content.warning && <p role="alert" className="px-4 py-1 text-xs text-amber-300">{content.warning}</p>}
        <LocalSiteFrame translation={translation} key={key} frameRef={frame} title={page.title} html={page.html} paths={paths} fragment={current?.kind === "ipfs" || current?.kind === "site" ? current.fragment : ""} loadMedia={content.loadMedia} assetCount={content.assetCount} resources={content.resources} pagePath={page.path} className="min-h-0 w-full flex-1 border-0 bg-white" />
      </>}
  </main>;
}
