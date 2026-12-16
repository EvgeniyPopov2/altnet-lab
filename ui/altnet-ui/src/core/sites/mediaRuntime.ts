// Только этот код клиента исполняется для отложенных вложений. Сеть остаётся закрытой CSP.
export const MEDIA_RUNTIME = String.raw`(() => {
  const slots = new Map();
  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) if (entry.isIntersecting) {
      observer.unobserve(entry.target);
      for (const slot of slots.values()) if (slot.target === entry.target && !slot.player) slot.request();
    }
  }, {rootMargin:"160px 0px"});
  addEventListener("message", event => {
    if (event.source !== parent || event.data?.type !== "altnet.media-result") return;
    const slot = slots.get(event.data.id);
    if (!slot || !slot.pending) return;
    slot.apply(event.data.url);
  });
  for (const element of document.querySelectorAll("[data-alt-src],[data-alt-poster]")) {
    for (const attr of ["src","poster"]) {
      const key = element.getAttribute("data-alt-" + attr);
      if (key === null) continue;
      const id = Number(key);
      const target = element.localName === "source" ? element.parentElement : element;
      const player = attr === "src" && (target instanceof HTMLVideoElement || target instanceof HTMLAudioElement);
      const button = document.createElement("button");
      button.type = "button";
      button.className = "alt-media-load";
      button.textContent = target instanceof HTMLAudioElement ? "▶ Включить аудио" : "▶ Включить видео";
      const slot = { target, player, pending:false, request() {
        if (slot.pending || !slots.has(id)) return;
        slot.pending = true;
        button.disabled = true;
        button.textContent = "Загружаем…";
        target.setAttribute("aria-busy","true");
        parent.postMessage({type:"altnet.media",id},"*");
      }, apply(url) {
        slot.pending = false;
        target.removeAttribute("aria-busy");
        const valid = typeof url === "string" && (player ? /^data:(video|audio)\//i : /^data:image\//i).test(url);
        if (!valid) {
          button.disabled = false;
          button.textContent = "Повторить загрузку";
          if (!button.isConnected) target.before(button);
          return;
        }
        slots.delete(id);
        element.removeAttribute("data-alt-" + attr);
        element.setAttribute(attr,url);
        button.remove();
        if (player) {
          target.controls = true;
          target.removeEventListener("click", slot.request);
          target.load();
          target.play().catch(() => {});
        }
      }};
      slots.set(id,slot);
      button.addEventListener("click",slot.request);
      if (player) {
        target.preload = "none";
        target.before(button);
        target.addEventListener("click",slot.request);
      } else {
        observer.observe(target);
      }
    }
  }
})();`;
export const MEDIA_HASH = "Qy/6HDseUSoZ2Y8/0lQ3mgdvLBwCWABmpQZXffNB8Mc=";
