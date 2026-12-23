import { LOTTIE_HASH, loadLottieRenderer } from "../../builder/lottieRenderer";
import { readAnimation, lottieOptions } from "../../screens/SiteBuilder/lottie";
import { SITE_RUNTIME, SITE_RUNTIME_HASH, SITE_RUNTIME_LEGACY } from "../../builder/siteRuntime";
import { cleanPreviewCss, dataResource } from "./previewResources";
import { popupSettings } from "../../screens/SiteBuilder/popup";
import { resolveSitePath, validSitePath } from "./sitePath";

import { MEDIA_RUNTIME, MEDIA_HASH } from "./mediaRuntime";

const localMedia = /^data:(?:image\/(?:png|jpeg|webp|gif)|video\/(?:mp4|webm)|audio\/(?:mpeg|ogg|wav));base64,/i;
export const LOCAL_NAV_RUNTIME = "(()=>{const m=document.querySelector('meta[name=altnet-local-fragment]');if(m){const t=document.getElementById(m.content);if(t)t.scrollIntoView()}document.addEventListener('click',e=>{const a=e.target instanceof Element?e.target.closest('a'):null;if(!a)return;if(a.dataset.altLocalPage){e.preventDefault();parent.postMessage({type:'altnet.local-page',path:a.dataset.altLocalPage,fragment:a.dataset.altLocalFragment||''},'*');return}const h=a.getAttribute('href');if(!h||!/^#[a-zA-Z0-9_-]{0,128}$/.test(h))return;e.preventDefault();if(h.length>1){const t=document.getElementById(h.slice(1));if(t)t.scrollIntoView()}})})();";
export const LOCAL_NAV_HASH = "iQgeaKaDvZlBIemSOFlm0Y80sxSxhDoAH3P1NI7PzAs=";
const policy = `default-src 'none'; script-src 'sha256-${SITE_RUNTIME_HASH}' 'sha256-${LOCAL_NAV_HASH}' 'sha256-${LOTTIE_HASH}' 'sha256-${MEDIA_HASH}'; script-src-attr 'none'; style-src data:; style-src-attr 'none'; img-src data:; media-src data: blob:; font-src 'none'; connect-src 'none'; object-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'`;
const escapeText = (value: string) => value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

/** Изолирует локально опубликованную страницу до появления профильного транспорта. */
import {translatePage,type Translation} from "./localTranslation";
export async function prepareLocalSite(html: string, pagePaths: readonly string[] = [], fragment = "", resources: readonly { path: string; mime: string; data: string }[] = [], pagePath = "index.html", assetCount = 0, translation?:Translation, signal?:AbortSignal) {
  const engine = html.includes("data-alt-animation") ? await loadLottieRenderer() : "";
  const doc = prepareDocument(html,pagePaths,fragment,engine,resources,pagePath,assetCount);
  if(translation && signal && doc.root)await translatePage(doc.root,translation,signal);
  return doc.serialize();
}

export function prepareLocalPreviewHtml(html: string, pagePaths: readonly string[] = [], fragment = "", animationEngine = "", resources: readonly { path: string; mime: string; data: string }[] = [], pagePath = "index.html", assetCount = 0): string {
  return prepareDocument(html,pagePaths,fragment,animationEngine,resources,pagePath,assetCount).serialize();
}

function prepareDocument(html: string, pagePaths: readonly string[] = [], fragment = "", animationEngine = "", resources: readonly { path: string; mime: string; data: string }[] = [], pagePath = "index.html", assetCount = 0) {
  const guard = `<meta http-equiv="Content-Security-Policy" content="${policy}">`;
  const localPages = new Set(pagePaths.filter(path => validSitePath(path) && /\.html?$/i.test(path)));
  if (html.length > 64_000_000) throw new Error("Страница превышает допустимый размер.");
  if (typeof document === "undefined") return {root:null,serialize:()=>`<!doctype html>${guard}<pre>${escapeText(html)}</pre>`};
  const template = document.createElement("template");
  template.innerHTML = html;
  // Только проверенные блоки из того же CAR; произвольные URL не запрашиваются.
  const resourceMap = new Map(resources.map(resource => [resource.path, resource]));
  const localResource = (url: string) => { const path = resolveSitePath(pagePath, url); return path ? resourceMap.get(path) : undefined; };
  template.content.querySelectorAll("link[rel~='stylesheet'][href]").forEach(link => {
    const cssPath = resolveSitePath(pagePath, link.getAttribute("href") || "");
    const resource = cssPath ? resourceMap.get(cssPath) : undefined;
    if (!resource || resource.mime !== "text/css") return;
    try {
      const binary = atob(resource.data);
      const bytes = Uint8Array.from(binary, character => character.charCodeAt(0));
      const style = document.createElement("style");
      let css = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
      // Подставляем лишь простой локальный URL известного изображения. Остальные
      // URL остаются под CSP и не могут вызвать сетевую загрузку.
      css = css.replace(/url\(\s*(?:"([^"\r\n]*)"|'([^'\r\n]*)'|([^\s)"']+))\s*\)/gi, (original, double: string | undefined, single: string | undefined, bare: string | undefined) => {
        const path = resolveSitePath(cssPath!, double ?? single ?? bare ?? "");
        const image = path ? resourceMap.get(path) : undefined;
        return image && /^image\/(?:png|jpeg|webp|gif)$/.test(image.mime) && image.data.length <= 1_400_000 ? `url("data:${image.mime};base64,${image.data}")` : original;
      });
      style.textContent = css;
      link.replaceWith(style);
    } catch { link.remove(); }
  });
  template.content.querySelectorAll("[src],[poster]").forEach(element => {
    for (const attribute of ["src", "poster"]) {
      const resource = localResource(element.getAttribute(attribute) || "");
      if (resource && /^(?:image\/(?:png|jpeg|webp|gif)|video\/(?:mp4|webm)|audio\/(?:mpeg|ogg|wav))$/.test(resource.mime)) element.setAttribute(attribute, `data:${resource.mime};base64,${resource.data}`);
    }
  });
  const trustedScript = (source: string, hash: string) => {
    const script = document.createElement("script");
    script.src = dataResource("text/javascript", source);
    script.integrity = `sha256-${hash}`;
    script.crossOrigin = "anonymous";
    return script;
  };
  let hasRuntime = false;
  template.content.querySelectorAll("script").forEach(script => {
    if (!script.hasAttribute("src") && (script.textContent === SITE_RUNTIME || SITE_RUNTIME_LEGACY.includes(script.textContent || ""))) {
      hasRuntime = true;
    }
    script.remove();
  });
  const styleTexts: string[] = [];
  const inlineStyles: string[] = [];
  const importantInlineStyles: string[] = [];
  let styleLength = 0;
  function addStyle(value: string) {
    styleLength += value.length;
    if (styleLength > 8_000_000) throw new Error("Таблица стилей превышает допустимый размер.");
    styleTexts.push(value);
  }
  template.content.querySelectorAll("style").forEach(style => {
    addStyle(style.textContent || "");
    style.remove();
  });
  const elements = Array.from(template.content.querySelectorAll("*"));
  if (elements.length > 50_000) throw new Error("Слишком много элементов страницы.");
  let styleIndex = 0;
  for (const element of elements) {
    element.removeAttribute("data-altnet-style-id");
    if (!element.hasAttribute("style")) continue;
    const raw = element.getAttribute("style") || "";
    if (raw.length > 65_536) throw new Error("Слишком большой стиль элемента.");
    const node = document.createElement("div");
    node.setAttribute("style", raw);
    element.removeAttribute("style");
    if (node.style.length) {
      const id = String(styleIndex++);
      element.setAttribute("data-altnet-style-id", id);
      const normal: string[] = [], important: string[] = [];
      for (let i = 0; i < node.style.length; i++) {
        const property = node.style.item(i);
        const value = node.style.getPropertyValue(property);
        const priority = node.style.getPropertyPriority(property);
        (priority === "important" ? important : normal).push(`${property}:${value}${priority ? " !important" : ""};`);
      }
      const selector = `[data-altnet-style-id="${id}"]`;
      if (normal.length) inlineStyles.push(`${selector}{${normal.join("")}}`);
      if (important.length) importantInlineStyles.push(`${selector}{${important.join("")}}`);
      styleLength += normal.join("").length + important.join("").length;
      if (styleLength > 8_000_000) throw new Error("Таблица стилей превышает допустимый размер.");
    }
  }
  const authorCss = cleanPreviewCss(styleTexts.join("\n"));
  const normalCss = cleanPreviewCss(inlineStyles.join("\n"));
  const importantCss = cleanPreviewCss(importantInlineStyles.join("\n"));
  // Каскадные слои сохраняют приоритеты исходного style: обычное встроенное
  // значение выше обычного авторского, но ниже авторского !important.
  const css = `@layer altnet-inline-important, altnet-author;${importantCss ? `@layer altnet-inline-important{${importantCss}}` : ""}${authorCss ? `@layer altnet-author{${authorCss}}` : ""}${normalCss}`;
  template.content.querySelectorAll(".lottie,.bodymovin").forEach(node => node.classList.remove("lottie","bodymovin"));
  let validAnimations = 0;
  template.content.querySelectorAll("[data-alt-animation]").forEach(node => {
    const data = node.querySelector("template[data-animation-json]");
    try {
      if (!(data instanceof HTMLTemplateElement)) throw new Error();
      readAnimation(data.content.textContent ?? "");
      node.setAttribute("data-alt-animation", JSON.stringify(lottieOptions(JSON.parse(node.getAttribute("data-alt-animation") ?? "{}"))));
      validAnimations++;
    } catch { node.removeAttribute("data-alt-animation"); }
  });
  const popups = template.content.querySelectorAll("dialog[data-popup-options]");
  if (popups.length > 256) throw new Error("Слишком много всплывающих окон страницы.");
  popups.forEach(node => {
    const raw = node.getAttribute("data-popup-options") || "";
    try {
      if (raw.length > 8192) throw new Error();
      node.setAttribute("data-popup-options", JSON.stringify(popupSettings(JSON.parse(raw))));
    } catch { node.removeAttribute("data-popup-options"); }
  });
  // SVG SMIL может изменить href уже после проверки и обойти запрет внешней навигации.
  template.content.querySelectorAll("meta[http-equiv],meta[name=altnet-local-fragment],base,link,iframe,object,embed,portal,animate,set,animateMotion,animateTransform,mpath,discard").forEach(element => element.remove());
  template.content.querySelectorAll("form").forEach(form => {
    form.querySelectorAll("button,input,select,textarea").forEach(control => control.setAttribute("disabled", ""));
    const notice = document.createElement("p");
    notice.setAttribute("role", "status");
    notice.textContent = form.matches(".site-search")
      ? "Поиск пока недоступен в локальном пространстве Alt."
      : "Отправка формы пока недоступна в локальном пространстве Alt.";
    form.appendChild(notice);
  });
  template.content.querySelectorAll("*").forEach(element => {
    if (element.hasAttribute("data-soundcloud-player")) {
      element.removeAttribute("data-soundcloud-player");element.setAttribute("disabled","");
      element.textContent="Плеер SoundCloud доступен в публичной версии";
    }
    if (element.hasAttribute("data-map-open")) {
      element.removeAttribute("data-map-open"); element.setAttribute("disabled", "");
      element.setAttribute("title", "Подробная карта доступна в экспортированном сайте");
    }
    // Никогда не доверяем служебным атрибутам автора.
    element.removeAttribute("data-alt-src");
    element.removeAttribute("data-alt-poster");
    if (element.localName === "img") {
      element.setAttribute("decoding", "async");
      if (!element.hasAttribute("loading")) element.setAttribute("loading", "lazy");
    }
    if (["video", "audio"].includes(element.localName) && !element.hasAttribute("autoplay")) element.setAttribute("preload", "none");
    element.removeAttribute("data-alt-local-page");
    element.removeAttribute("data-alt-local-fragment");
    for (const attribute of Array.from(element.attributes)) {
      const name = attribute.name.toLowerCase();
      const value = attribute.value.trim();
      if (name.startsWith("on") || ["srcset", "ping", "formaction", "action"].includes(name)) element.removeAttribute(attribute.name);
      else if (["src", "poster"].includes(name) && value && !localMedia.test(value)) {
        const match = /^alt-media:(\d{1,4}):$/.exec(value);
        const supported = name === "poster" ? element.localName === "video" :
          ["img", "video", "audio"].includes(element.localName) ||
          (element.localName === "source" && element.parentElement?.matches("video, audio"));
        if (supported && match && Number(match[1]) < assetCount) {
          element.setAttribute("data-alt-" + name, match[1]);
          // Видимость уже проверяет наш наблюдатель. Второй lazy-барьер
          // откладывает декодирование при быстрой прокрутке узкого экрана.
          if (element.localName === "img") element.setAttribute("loading", "eager");
        }
        element.removeAttribute(attribute.name);
      }
      else if ((name === "href" || name === "xlink:href") && value && !value.startsWith("#")) {
        element.removeAttribute(attribute.name);
        if (element.tagName.toLowerCase() === "a") {
          const match = /^([^#]+)(?:#([a-zA-Z0-9_-]{1,128}))?$/.exec(value);
          const resolved = match ? resolveSitePath(pagePath, match[1]) : null;
          const path = match?.[1] === "/" ? "index.html" : resolved && !localPages.has(resolved) && localPages.has(`${resolved}/index.html`) ? `${resolved}/index.html` : resolved;
          if (name === "href" && path && localPages.has(path)) {
            element.setAttribute("href", "#"); element.setAttribute("data-alt-local-page", path);
            if (match?.[2]) element.setAttribute("data-alt-local-fragment", match[2]);
          } else {
            element.setAttribute("aria-disabled", "true"); element.setAttribute("title", "Ссылка недоступна в локальном просмотре");
          }
        }
      }
    }
    if (element.hasAttribute("data-share-action")) {
      element.removeAttribute("data-share-action");
      element.removeAttribute("href");
      element.setAttribute("aria-disabled", "true");
      if (element.tagName.toLowerCase() === "button") element.setAttribute("disabled", "");
      element.setAttribute("title", "Публикация и передача ссылки другим участникам пока недоступны");
    }
  });
  if (hasRuntime) template.content.appendChild(trustedScript(SITE_RUNTIME, SITE_RUNTIME_HASH));
  if (validAnimations && animationEngine) {
    template.content.appendChild(trustedScript(animationEngine, LOTTIE_HASH));
  }
  if (localPages.size || template.content.querySelector('a[href^="#"]')) {
    if (/^[a-zA-Z0-9_-]{1,128}$/.test(fragment)) {
      const marker = document.createElement("meta"); marker.name = "altnet-local-fragment"; marker.content = fragment;
      template.content.appendChild(marker);
    }
    template.content.appendChild(trustedScript(LOCAL_NAV_RUNTIME, LOCAL_NAV_HASH));
  }
  if (assetCount) template.content.appendChild(trustedScript(MEDIA_RUNTIME, MEDIA_HASH));
  if (css || assetCount) {
    const stylesheet = document.createElement("link");
    stylesheet.rel = "stylesheet";
    stylesheet.href = dataResource("text/css", css + (assetCount ? `
img[data-alt-src]:not([height]){min-height:clamp(90px,26vw,260px);background:#80808018}
.alt-media-load{display:block;cursor:pointer;margin:.6rem 0;padding:.65rem 1rem;border:1px solid #8794a2;border-radius:20px;background:#1a222d;color:#dcfaad;font:600 14px system-ui}
.alt-media-load:disabled{opacity:.7;cursor:progress}
` : ""));
    template.content.prepend(stylesheet);
  }
  return {root:template.content,serialize:()=>`<!doctype html>${guard}${template.innerHTML}`};
}
