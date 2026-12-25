import { useEffect, useState, type RefObject } from "react";
import {stageHtml} from "../core/sites/stage";
import { prepareLocalSite } from "../core/sites/localPreview";

import { playbackState, type Playback } from "../core/sites/streamQuality";
import type { VideoReader } from "../core/sites/videoReader";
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
  translation?:import("../core/sites/localTranslation").Translation;
  autoplay?:boolean;
  onEnded?:()=>void;
  movie?: {start:number;duration:number;ready?:()=>void;progress:(at:number)=>void};
};
export default function LocalSiteFrame({ html, paths, fragment, title, frameRef, resources, pagePath, className, assetCount, loadMedia, movie, autoplay, onEnded, translation }: Props) {
  const [src, setSrc] = useState("");
  const [error, setError] = useState(false);
  const pathKey = JSON.stringify(paths);
  useEffect(()=>{
    if(!movie || loadMedia?.film?.id!==0 || assetCount!==1)return;
    const receive=(event:MessageEvent)=>{
      if(!event.source || event.source!==frameRef.current?.contentWindow || event.origin!=="null" ||
          event.data?.id!==0)return;
      if(event.data.type==="altnet.media-ended"){onEnded?.();return;}
      if(event.data.type!=="altnet.movie-progress")return;
      const {at,ended}=event.data;
      if(!Number.isFinite(at)||at<=0||at>movie.duration+.3||typeof ended!=="boolean")return;
      movie.progress(ended?movie.duration:Math.min(movie.duration,at));
    };
    window.addEventListener("message",receive);
    return ()=>window.removeEventListener("message",receive);
  },[assetCount,frameRef,loadMedia,movie,onEnded]);
  useEffect(() => {
    if (!loadMedia || !assetCount) return;
    let live = true;
    const queued = new Set<number>();
    const pending = new Set<number>();
    const times = new Map<number, {at:number; quality:number; playback:Playback}>();
    const readers = new Map<number, Pick<VideoReader,"part"|"dispose">&{suspend?:()=>void}>();
    async function segment(id: number, at: number, quality:number, playback:Playback, active: () => boolean) {
      let reader = readers.get(id);
      if (!reader && loadMedia?.privateVideo && id===0) {
        reader=await loadMedia.privateVideo();
        if(!active()){reader.dispose();return null;}
        readers.set(id,reader);
      }
      if (!reader) {
        const film=loadMedia?.film;
        const adaptive=film && film.id===id;
        const file=adaptive ? null : await loadMedia?.video?.(id,active);
        if (!adaptive && !file) return null;
        const {videoReader,adaptiveReader}=await import("../core/sites/videoReader");
        const opened=adaptive ? await adaptiveReader(film,active) : await videoReader(file!);
        if (!opened) return null;
        if (!active()) { opened.dispose(); return null; }
        if (readers.size >= 3) {
          const first = readers.keys().next().value!;
          readers.get(first)?.dispose();
          readers.delete(first);
        }
        readers.set(id, opened);
        reader = opened;
      }
      return reader.part(at,quality,playback);
    }
    let busy = false;
    async function flush() {
      if (busy || !live) return;
      busy = true;
      while (live && queued.size) {
        const video = [...queued].find(id => times.has(id));
        const ids = video === undefined ? [...queued].slice(0, 12) : [video];
        ids.forEach(id => queued.delete(id));
        const source = frameRef.current?.contentWindow;
        const active = () => live && !!source && frameRef.current?.contentWindow === source;
        if (video !== undefined) {
          const {at,quality,playback} = times.get(video)!;
          times.delete(video);
          try {
            const part = await segment(video, at, quality, playback, active);
            if (part && active()) {
              pending.delete(video);
              source!.postMessage({ type: "altnet.media-result", id: video, part }, "*", [part.bytes.buffer]);
              continue;
            }
          } catch {
            readers.get(video)?.dispose();
            readers.delete(video);
            pending.delete(video);
            if (active()) source!.postMessage({ type: "altnet.media-result", id: video, failed: true }, "*");
            continue;
          }
        }
        if (!active()) { pending.delete(ids[0]); continue; }
        const urls = await loadMedia!(ids, active).catch(() => []);
        ids.forEach((id, i) => {
          pending.delete(id);
          if (active()) source!.postMessage({ type: "altnet.media-result", id, url: urls[i] }, "*");
        });
      }
      busy = false;
    }
    const receive = (event: MessageEvent) => {
      if (!event.source || event.source !== frameRef.current?.contentWindow || event.origin !== "null")return;
      if(loadMedia!.privateVideo && event.data?.type==="altnet.private-idle" && event.data.id===0){
        readers.get(0)?.suspend?.();
        return;
      }
      if(event.data?.type !== "altnet.media")return;
      const id = event.data.id;
      if (!Number.isInteger(id) || id < 0 || id >= assetCount || pending.has(id)) return;
      const at = event.data.at;
      if (at !== undefined) {
        if (!Number.isFinite(at) || at < 0 || at > 86400) return;
        const quality=event.data.quality;
        const playback=playbackState(event.data);
        if(loadMedia!.privateVideo){
          const {sound,subtitles}=event.data;
          if(Number.isInteger(sound)&&sound>=0&&sound<4)playback.sound=sound;
          if(Number.isInteger(subtitles)&&subtitles>=0&&subtitles<4)playback.subtitles=subtitles;
        }
        times.set(id,{at,playback,quality:Number.isInteger(quality) && quality>=0 && quality<(loadMedia!.privateVideo?5:3) ? quality : -1});
      } else {
        readers.get(id)?.dispose();
        readers.delete(id);
      }
      pending.add(id);
      queued.add(id);
      // Собираем видимые в этом кадре изображения в один запрос.
      if (!busy && queued.size === 1) window.setTimeout(flush, 20);
    };
    window.addEventListener("message", receive);
    return () => {
      live = false;
      window.removeEventListener("message", receive);
      readers.forEach(reader => reader.dispose());
      readers.clear();
    };
  }, [assetCount, frameRef, loadMedia]);
  useEffect(() => {
    let active = true;
    const request=new AbortController();
    setSrc("");
    setError(false);
    prepareLocalSite(html, JSON.parse(pathKey) as string[], fragment, resources, pagePath, assetCount, translation, request.signal)
      .then((result) => {
        if (active) setSrc(result);
      })
      .catch(() => {
        if (active) setError(true);
      });
    return () => {
      active = false;
      request.abort();
    };
  }, [html, pathKey, fragment, resources, pagePath, assetCount, translation]);
  if (error) return <p role="alert">Не удалось открыть локальную страницу.</p>;
  return src ? (
    // У изолированного srcdoc нет обычного origin. Разрешаем запуск только
    // статической сцене клиента с проверенным индексом, никогда страницам сайтов.
    <iframe ref={frameRef} title={title} onLoad={loadMedia?.privateVideo?e=>{
      e.currentTarget.contentWindow?.postMessage({type:"altnet.private-play"},"*");
    }:movie?e=>{
      e.currentTarget.contentWindow?.postMessage({type:"altnet.movie-position",at:movie.start},"*");
      movie.ready?.();
      if(autoplay)e.currentTarget.contentWindow?.postMessage({type:"altnet.private-play"},"*");
    }:undefined} sandbox="allow-scripts"
      allow={movie&&autoplay&&html===stageHtml&&loadMedia?.film?.id===0?"autoplay *":undefined} srcDoc={src} className={className ?? "w-full h-[70vh] bg-white"} />
  ) : (
    <p role="status">Открываем страницу…</p>
  );
}
