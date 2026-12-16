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
    slot.apply(event.data);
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
      const streamable = player && target instanceof HTMLVideoElement && typeof MediaSource !== "undefined";
      let level, stream, buffer, objectUrl, failed = false, started = false, full = false, resume = 0;
      const ask = at => {
        if (slot.pending || !slots.has(id)) return;
        slot.pending = true;
        button.disabled = true;
        button.textContent = "Загружаем…";
        target.setAttribute("aria-busy","true");
        parent.postMessage({type:"altnet.media",id,at,quality:level?Number(level.value):-1},"*");
      };
      const done = () => {
        slot.pending = false;
        target.removeAttribute("aria-busy");
      };
      const reset = () => {
        if (objectUrl) URL.revokeObjectURL(objectUrl);
        stream = buffer = objectUrl = null;
        for (const type of ["seeking","timeupdate","waiting","play"]) target.removeEventListener(type, pump);
      };
      const fallback = () => {
        if (full || !slots.has(id)) return;
        resume = target.currentTime;
        full = true;
        reset();
        done();
        ask();
      };
      const retry = () => {
        done();
        failed = true;
        button.disabled = false;
        button.textContent = "Повторить загрузку";
        if (!button.isConnected) target.before(button);
      };
      const pump = () => {
        if (!buffer || buffer.updating || stream.readyState === "closed" || failed || slot.pending || target.ended) return;
        const time = target.currentTime;
        if (time >= target.duration - 0.02) return;
        const ranges = buffer.buffered;
        for (let i=0; i<ranges.length; i++) {
          const end = ranges.end(i);
          if (time >= ranges.start(i) - 0.08 && time < end) {
            if (!target.paused && end - time < 1.1 && end < target.duration - 0.08) ask(end + 0.01);
            return;
          }
        }
        ask(time);
      };
      const append = part => {
        if (!stream || full) return;
        try {
          if (!buffer) {
            buffer = stream.addSourceBuffer(part.mime);
            buffer.addEventListener("error",fallback);
          }
          // В WebM размер последнего кластера может быть неизвестен до
          // следующего заголовка. Закрываем разбор, сохраняя готовые кадры.
          if (stream.readyState === "ended") {
            // Переоткрываем MSE перед перемоткой в ещё не загруженный участок.
            buffer.addEventListener("updateend",()=>append(part),{once:true});
            buffer.appendBuffer(new Uint8Array(0));
            return;
          }
          if (started) buffer.abort();
          buffer.timestampOffset = part.start;
          buffer.addEventListener("updateend",() => {
            if (!stream || full) return;
            try {
              if (stream.duration !== part.duration) stream.duration = part.duration;
              if (part.end >= part.duration - 0.001 && stream.readyState === "open") stream.endOfStream();
              done();
              button.remove();
              if (!started) {
                started = true;
                target.controls = true;
                target.removeEventListener("click",slot.request);
                for (const type of ["seeking","timeupdate","waiting","play"]) target.addEventListener(type,pump);
                target.play().catch(()=>{});
              }
              pump();
            } catch { fallback(); }
          },{once:true});
          buffer.appendBuffer(part.bytes);
        } catch { fallback(); }
      };
      const slot = { target, player, pending:false, request() {
        failed = false;
        if (started && !full) { button.remove(); pump(); }
        else ask(streamable && !full ? 0 : undefined);
      }, apply({url,part}) {
        if (part && streamable && !full) {
          if (part.levels && part.levels.length>1) {
            if (!level) {
              level=document.createElement("select");
              level.setAttribute("aria-label","Качество видео");
              level.title="Выбор применяется со следующего фрагмента";
              level.style.cssText="display:block;max-width:100%;margin:6px 0;padding:5px 9px;border-radius:8px;font:inherit;color:#dcf7ff;background:#18242e;border:1px solid #476577";
              level.add(new Option("Авто","-1"));
              part.levels.forEach((v,i)=>level.add(new Option(v+"p",String(i))));
              target.after(level);
            }
            level.options[0].textContent="Авто · "+part.levels[part.quality]+"p";
          }
          if (!MediaSource.isTypeSupported(part.mime)) { fallback(); return; }
          if (stream) { append(part); return; }
          try {
            stream = new MediaSource();
            objectUrl = URL.createObjectURL(stream);
            stream.addEventListener("sourceopen",()=>append(part),{once:true});
            target.src = objectUrl;
            target.load();
          } catch { fallback(); }
          return;
        }
        done();
        const valid = typeof url === "string" && (player ? /^data:(video|audio)\//i : /^data:image\//i).test(url);
        if (!valid) { retry(); return; }
        slots.delete(id);
        element.removeAttribute("data-alt-" + attr);
        if (player && element !== target) target.removeAttribute("src");
        element.setAttribute(attr,url);
        button.remove();
        if (player) {
          target.controls = true;
          target.removeEventListener("click", slot.request);
          target.load();
          if (resume) target.currentTime = resume;
          target.play().catch(() => {});
        }
      }};
      if (streamable) addEventListener("pagehide",e=>{ if (!e.persisted) reset(); });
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
export const MEDIA_HASH = "xLnvsYbO03RTcU0TxIGd+jhO0ZsrfSt+vinG9pnnjuE=";
