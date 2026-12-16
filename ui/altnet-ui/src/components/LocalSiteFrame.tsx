import { useEffect, useState, type RefObject } from "react";
import { prepareLocalSite } from "../core/sites/localPreview";

import type { MediaLoader } from "../core/sites/ipfsSitePackage";

type Props = {
  assetCount?: number;
  loadMedia?: MediaLoader;
  html: string;
  paths: string[];
  fragment: string;
  title: string;
  frameRef: RefObject<HTMLIFrameElement | null>;
  resources?: { path: string; mime: string; data: string }[];
  pagePath?: string;
  className?: string;
};
export default function LocalSiteFrame({ html, paths, fragment, title, frameRef, resources, pagePath, className, assetCount, loadMedia }: Props) {
  const [src, setSrc] = useState("");
  const [error, setError] = useState(false);
  const pathKey = JSON.stringify(paths);
  useEffect(() => {
    if (!loadMedia || !assetCount) return;
    let live = true;
    const queued = new Set<number>();
    const pending = new Set<number>();
    let busy = false;
    async function flush() {
      if (busy || !live) return;
      busy = true;
      while (live && queued.size) {
        const ids = [...queued].slice(0, 12);
        ids.forEach(id => queued.delete(id));
        const source = frameRef.current?.contentWindow;
        const active = () => live && !!source && frameRef.current?.contentWindow === source;
        const urls = await loadMedia!(ids, active).catch(() => []);
        ids.forEach((id, i) => {
          pending.delete(id);
          if (active()) source!.postMessage({ type: "altnet.media-result", id, url: urls[i] }, "*");
        });
      }
      busy = false;
    }
    const receive = (event: MessageEvent) => {
      if (!event.source || event.source !== frameRef.current?.contentWindow || event.origin !== "null" ||
          event.data?.type !== "altnet.media") return;
      const id = event.data.id;
      if (!Number.isInteger(id) || id < 0 || id >= assetCount || pending.has(id)) return;
      pending.add(id);
      queued.add(id);
      // Собираем видимые в этом кадре изображения в один запрос.
      if (!busy && queued.size === 1) window.setTimeout(flush, 20);
    };
    window.addEventListener("message", receive);
    return () => { live = false; window.removeEventListener("message", receive); };
  }, [assetCount, frameRef, loadMedia]);
  useEffect(() => {
    let active = true;
    setSrc("");
    setError(false);
    prepareLocalSite(html, JSON.parse(pathKey) as string[], fragment, resources, pagePath, assetCount)
      .then((result) => {
        if (active) setSrc(result);
      })
      .catch(() => {
        if (active) setError(true);
      });
    return () => {
      active = false;
    };
  }, [html, pathKey, fragment, resources, pagePath, assetCount]);
  if (error) return <p role="alert">Не удалось открыть локальную страницу.</p>;
  return src ? (
    <iframe ref={frameRef} title={title} sandbox="allow-scripts" srcDoc={src} className={className ?? "w-full h-[70vh] bg-white"} />
  ) : (
    <p role="status">Открываем страницу…</p>
  );
}
