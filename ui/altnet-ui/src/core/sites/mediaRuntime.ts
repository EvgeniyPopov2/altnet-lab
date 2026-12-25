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
    if (event.source !== parent) return;
    if (event.data?.type === "altnet.private-play") {
      const slot=slots.get(0);
      if (slot?.player && !slot.pending) slot.privatePlay();
      return;
    }
    if (event.data?.type === "altnet.stage-control") {
      slots.get(0)?.control(event.data);
      return;
    }
    if (event.data?.type === "altnet.movie-position") {
      const at = event.data.at;
      if (Number.isFinite(at) && at >= 0 && at < 86400) slots.get(0)?.position(at);
      return;
    }
    if (event.data?.type !== "altnet.media-result") return;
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
      let level, sound, text, stream, buffer, objectUrl, failed = false, started = false, full = false, resume = 0;
      // Одна заявка за раз. Измеряем ожидание вместе с проверкой CID и сборкой фрагмента.
      const stage=target.getAttribute("class")==="an-stage";
      const toolbar=stage&&document.querySelector(".an-tools");
      let changing=false, cueTrack, hold=false, outputLost=false, retrySound=false, speedMenu, lastSample=0;
      // Music only. The envelope never feeds back into the user's volume setting.
      let levelUser=1,fadeSeconds=0,fadeTimer;
      const envelope=()=>{
        clearTimeout(fadeTimer);
        if(disposed||failed||!toolbar)return;
        const t=target.currentTime,end=target.duration;
        const span=Number.isFinite(end)?Math.min(fadeSeconds,end/3):fadeSeconds;
        const remaining=Number.isFinite(end)?Math.max(0,end-t):Infinity;
        const gain=span?Math.sin(Math.PI/2*Math.min(1,t/span,remaining/span)):1;
        const volume=levelUser*gain;
        if(Math.abs(target.volume-volume)>.0001)target.volume=volume;
        if(span&&!target.paused&&!target.ended&&!target.seeking){
          fadeTimer=setTimeout(envelope,gain===1?Math.max(25,Math.min(2000,(remaining-span)*1000/target.playbackRate)):25);
        }
      };
      // Два подряд замера отличают длительную перегрузку от разового
      // пропуска при старте или перемотке. Счётчики остаются внутри кадра.
      let lastFrames, slowWindows=0, pressureUntil=0;
      const checkDecoder = () => {
        if (!target.videoHeight || !target.getVideoPlaybackQuality || target.paused || document.hidden) {
          lastFrames=undefined; slowWindows=0; return;
        }
        const now = target.getVideoPlaybackQuality();
        const previous = lastFrames;
        if(!previous || now.totalVideoFrames < previous.totalVideoFrames){
          lastFrames=now; slowWindows=0; return;
        }
        const total = now.totalVideoFrames-previous.totalVideoFrames;
        if(total<24)return;
        lastFrames=now;
        const missed = now.droppedVideoFrames-previous.droppedVideoFrames;
        slowWindows = missed>total*.1 ? slowWindows+1 : 0;
        if(slowWindows>=2)pressureUntil=performance.now()+8000;
      };
      const sample=event=>{
        if(fadeSeconds&&["playing","pause","seeked","ratechange","ended","loadeddata"].includes(event.type))envelope();
        if(event.type==="volumechange"&&fadeSeconds)return;
        if(!disposed&&started&&toolbar&&event.type==="timeupdate"&&!target.seeking&&level)checkDecoder();
        if(!tracking||disposed||!started||!toolbar||target.seeking)return;
        if(event.type==="timeupdate"&&performance.now()-lastSample<500)return;
        lastSample=performance.now();
        const at=target.currentTime;
        let until=at;
        const ranges=target.buffered;
        for(let i=0;ranges&&i<ranges.length;i++){
          if(ranges.start(i)<=at+.05&&ranges.end(i)>=at){until=ranges.end(i);break;}
        }
        parent.postMessage({type:"altnet.stage-state",id,at,until,height:target.videoHeight,rate:target.playbackRate,
          paused:target.paused,muted:target.muted,volume:fadeSeconds?levelUser:target.volume,waiting:!target.paused&&target.readyState<3&&!target.ended,reason:event.type},"*");
      };
      const events = ["seeking","timeupdate","waiting","play","pause","ratechange"];
      let launchTimer, stalled = false;
      const showQuality = () => {
        if (level && target.videoHeight) level.options[0].textContent="Авто · "+target.videoHeight+"p";
      };
      const cancelLaunch = () => {
        if (launchTimer !== undefined) clearTimeout(launchTimer);
        launchTimer = undefined;
      };
      const launch = () => {
        cancelLaunch();
        if (!hold && !disposed && !failed && target.paused && !target.seeking) target.play().catch(()=>{});
      };
      let askedAt = 0, latency = 0, jitter = 0, penalty = 0, anchor = 0;
      let boundary = -1, position = 0, ticket = 0, trimming = false, disposed = false;
      let music = false, byteRate = 0;
      const ahead = time => {
        // При первом открытии и перемотке не вытесняем нужный фрагмент длинным чтением.
        const rate = Math.max(0.25, Math.min(4, target.playbackRate || 1));
        const warm = Math.max(0, time - anchor) / rate;
        // После старта оставляем запас на обрыв и повторный запрос. Для роликов
        // с высоким битрейтом ограничиваем опережение по реальным байтам MSE.
        const deck = tracking && toolbar;
        const goal = deck ? (music ? 32 : 24) : 10;
        const limit = deck && music ? 48 : 30;
        const seconds = Math.min(limit, goal + latency * 4 + jitter * 6 + penalty);
        const budget = deck && byteRate ? (music ? 4 : 16) * 1024 * 1024 / byteRate : limit;
        return Math.min(limit, Math.max(4, budget), rate * Math.min(seconds, 4 + warm * 3));
      };
      const ask = (at,reserve=0) => {
        if (slot.pending || disposed || !slots.has(id)) return;
        askedAt = performance.now();
        ticket = position;
        slot.pending = true;
        button.disabled = true;
        button.textContent = "Загружаем…";
        target.setAttribute("aria-busy","true");
        parent.postMessage({type:"altnet.media",id,at,quality:level?Number(level.value):-1,
          overloaded:performance.now()<pressureUntil,
          sound:sound?Number(sound.value):0,subtitles:text?Number(text.value):-1,reserve,rate:target.playbackRate,stalled},"*");
        stalled=false;
      };
      const done = () => {
        slot.pending = false;
        target.removeAttribute("aria-busy");
      };
      const reset = () => {
        cancelLaunch();
        target.removeEventListener("resize",showQuality);
        target.removeEventListener("seeking",seekDuringSwitch);
        if (objectUrl) URL.revokeObjectURL(objectUrl);
        stream = buffer = objectUrl = null;
        for (const type of events) target.removeEventListener(type, pump);
      };
      // Seeking can still target the previous video element while its
      // replacement track is waiting for its first verified fragment.
      const retarget = at => {
        if (at === resume) return;
        resume = anchor = at;
        position++;
      };
      const seekDuringSwitch = () => {
        if (!disposed && !started && !stream && !full && target.seeking &&
            Number.isFinite(target.currentTime)) retarget(target.currentTime);
      };
      const switchTrack = () => {
        if (disposed || failed) return;
        if(slot.pending || buffer?.updating){changing=true;return;}
        changing=false;
        if (started) {
          resume=target.currentTime;
          hold=target.paused&&!retrySound;
        }
        retrySound=false;
        lastFrames=undefined;slowWindows=0;pressureUntil=0;
        reset();
        target.pause();
        started=false;
        boundary=-1;
        anchor=resume;
        target.addEventListener("seeking",seekDuringSwitch);
        if(cueTrack) for(const c of Array.from(cueTrack.cues))cueTrack.removeCue(c);
        ask(resume);
      };
      const menu = (name,options,first,action) => {
        const node=document.createElement("select");
        node.setAttribute("aria-label",name);
        node.title=name;
        for(let i=0;i<options.length;i++)node.add(new Option(options[i],String(i+first)));
        node.addEventListener("change",()=>action(Number(node.value)));
        toolbar.append(node);
        return node;
      };
      if(toolbar){
        const speeds=["0.5","0.75","1","1.25","1.5","2"];
        speedMenu=menu("Скорость",speeds.map(s=>s+"×"),0,i=>{target.defaultPlaybackRate=target.playbackRate=Number(speeds[i]);});
        speedMenu.value="2";
        for(const name of ["playing","pause","waiting","timeupdate","seeked","ratechange","volumechange","ended","loadeddata","resize"]){
          target.addEventListener(name,sample);
        }
        target.addEventListener("play",()=>{hold=false;});
        // Firefox может продолжить счёт времени без звука и пропустить весь альбом.
        // Это локальная ошибка, запрос к другому хранителю здесь не поможет.
        target.addEventListener("error",()=>{
          if(disposed||failed||!tracking||!music||target.error?.message!=="OnMediaSinkAudioError")return;
          outputLost=true;
          hold=true;
          cancelLaunch();
          target.pause();
          parent.postMessage({type:"altnet.audio-output-missing",id},"*");
        });
        for(const name of ["playing","pause","waiting","ended"]){
          target.addEventListener(name,()=>{
            document.body.classList.toggle("running",name==="playing");
            if(name==="ended")parent.postMessage({type:"altnet.media-ended",id},"*");
          });
        }
      }
      const fallback = () => {
        if (full || !slots.has(id)) return;
        resume = target.currentTime;
        full = true;
        reset();
        done();
        ask();
      };
      const retry = () => {
        cancelLaunch();
        done();
        failed = true;
        if(tracking&&toolbar)parent.postMessage({type:"altnet.wave-unavailable",id},"*");
        button.disabled = false;
        button.textContent = "Повторить загрузку";
        if (!button.isConnected) target.before(button);
      };
      const pump = event => {
        if (event && ["seeking","play","pause"].includes(event.type)) cancelLaunch();
        if (!buffer || disposed || failed || target.ended || stream.readyState === "closed") return;
        const time = target.currentTime;
        if (event?.type === "seeking") {
          anchor = time; position++; stalled=false; lastFrames=undefined;slowWindows=0;
        }
        if (event?.type === "waiting" && time > 0 && !target.seeking && !target.paused) {
          stalled=true;
          penalty = Math.min(10, penalty + 4);
        }
        if (buffer.updating || trimming || slot.pending || time >= target.duration - 0.02) return;
        const ranges = buffer.buffered;
        for (let i=0; i<ranges.length; i++) {
          const end = ranges.end(i);
          if (time >= ranges.start(i) - 0.08 && time < end) {
            if (target.paused) return;
            // Не удаляем текущую группу кадров. Ограничиваем историю длинных записей.
            if (time - ranges.start(0) > 48 && stream.readyState === "open" && end - time > 4) {
              const finished = () => { trimming = false; pump(); };
              try {
                trimming = true;
                buffer.addEventListener("updateend",finished,{once:true});
                buffer.remove(0,time - 24);
                return;
              } catch {
                trimming = false;
                buffer.removeEventListener("updateend",finished);
              }
            }
            // Граница звукового пакета может быть чуть раньше опорного кадра видео.
            const next = Math.abs(end - boundary) < 0.08 ? boundary : end;
            if (next - time < ahead(time) && next < target.duration - 0.02) ask(next + 0.001, end - time);
            return;
          }
        }
        if (!target.paused || target.seeking) ask(time);
      };
      const append = part => {
        if (!stream || full || disposed) return;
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
            if (!stream || full || disposed) return;
            try {
              if (stream.duration !== part.duration) stream.duration = part.duration;
              if (part.end >= part.duration - 0.001 && stream.readyState === "open") stream.endOfStream();
              boundary = part.end;
              done();
              button.remove();
              if(changing){switchTrack();return;}
              if (!started) {
                started = true;
                target.controls = !(tracking&&toolbar);
                if (resume>0 && resume<part.duration) {
                  anchor = resume;
                  target.currentTime = resume;
                  // Не запускаем с нулевой позиции при асинхронном переходе Gecko.
                  if (target.seeking) target.addEventListener("seeked",launch,{once:true});
                }
                target.removeEventListener("click",slot.request);
                for (const type of events) target.addEventListener(type,pump);
                // Дожидаемся второй группы кадров при коротком старте. Зритель может
                // сразу запустить ролик сам, перемотать или отменить воспроизведение.
                if (!resume && target.paused && part.end < 3.9 && part.end < part.duration - 0.02) {
                  launchTimer = setTimeout(launch,4000);
                  ask(part.end + 0.001, part.end);
                  return;
                }
                launch();
              } else if (launchTimer !== undefined) launch();
              pump();
            } catch { fallback(); }
          },{once:true});
          buffer.appendBuffer(part.bytes);
        } catch { fallback(); }
      };
      let tracking = false;
      const slot = { target, player, pending:false, control({op,at,rate,running,compact,volume,follow,seconds}){
        if(!tracking||!toolbar||disposed||failed)return;
        if(op==="compact"){document.body.classList.toggle("compact",compact===true);return;}
        if(op==="volume"&&Number.isFinite(volume)&&volume>=0&&volume<=1){
          levelUser=volume;target.muted=volume===0;envelope();
          if(fadeSeconds)sample({type:"sound"});
          return;
        }
        if(op==="follow"&&speedMenu){speedMenu.disabled=follow===true;return;}
        if(op==="fade"&&[0,1.5,3].includes(seconds)){
          fadeSeconds=seconds;envelope();return;
        }
        if(op==="mute"){target.muted=!target.muted;if(fadeSeconds)sample({type:"sound"});return;}
        if(op==="pause"){hold=true;cancelLaunch();target.pause();return;}
        if(op==="play"){
          if(outputLost){
            outputLost=false;
            retrySound=true;
            switchTrack();
            return;
          }
          hold=false;
          if(!started){if(!slot.pending)slot.request();}
          else target.play().catch(()=>{});
          return;
        }
        if((op!=="seek"&&op!=="sync")||!Number.isFinite(at)||at<0||at>=86400)return;
        if(op==="sync"){
          const index=[.5,.75,1,1.25,1.5,2].indexOf(rate);
          if(index<0||typeof running!=="boolean")return;
          speedMenu.value=String(index);
          if(target.playbackRate!==rate)target.defaultPlaybackRate=target.playbackRate=rate;
          hold=!running;
          if(hold){cancelLaunch();target.pause();}
        }
        if(!started){
          retarget(at);
          if(!slot.pending)slot.request();
          return;
        }
        if(Number.isFinite(target.duration)&&(op==="seek"||Math.abs(at-target.currentTime)>.65))
          target.currentTime=Math.min(at,Math.max(0,target.duration-.05));
        if(op==="sync"&&running&&target.paused)target.play().catch(()=>{});
      }, privatePlay(){
        target.addEventListener("pause",()=>parent.postMessage({type:"altnet.private-idle",id},"*"));
        slot.request();
      }, position(at) {
        if (tracking || !streamable || started || slot.pending || disposed) return;
        tracking = true;
        if(toolbar){
          target.controls=false;
          target.addEventListener("click",()=>{
            if(started&&!failed&&!disposed)parent.postMessage({type:"altnet.stage-toggle",id},"*");
          });
        }
        resume = at;
        let last = -1;
        const report = event => {
          if (!started || disposed || failed || target.seeking || !(target.currentTime>0)) return;
          const time = target.currentTime;
          if (event.type === "timeupdate" && Math.abs(time-last)<2) return;
          last = time;
          parent.postMessage({type:"altnet.movie-progress",id,at:time,ended:!!target.ended},"*");
        };
        for (const type of ["timeupdate","seeked","pause","ended"]) target.addEventListener(type,report);
      }, request() {
        failed = false;
        if (started && !full) { button.remove(); pump(); }
        else ask(streamable && !full ? resume : undefined);
      }, apply({url,part}) {
        if (disposed) return;
        if(changing){done();switchTrack();return;}
        // Ответ из старой позиции не должен прервать новую перемотку или скрыть ошибку.
        if (!started && !full && ticket !== position && part && resume < part.duration &&
            (resume < part.start || resume >= part.end)) {
          done();
          ask(resume);
          return;
        }
        if (started && !full && ticket !== position &&
            (!part || target.currentTime < part.start || target.currentTime >= part.end)) {
          done();
          pump();
          return;
        }
        if (part && streamable && !full) {
          const elapsed = Math.max(0,Math.min(12,(performance.now()-askedAt)/1000));
          jitter = 0.75 * jitter + 0.25 * Math.abs(elapsed - latency);
          latency = Math.max(elapsed, 0.8 * latency + 0.2 * elapsed);
          penalty *= 0.88;
          if(toolbar){
            music = !!part.music;
            const size = part.bytes.byteLength / Math.max(0.1, part.end - part.start);
            byteRate = Math.max(size, byteRate * 0.8);
            document.body.classList.toggle("music",music);
            if(!sound && part.soundCount>1)sound=menu("Звуковая дорожка",
              Array.from({length:part.soundCount},(_,i)=>"Звук "+(i+1)),0,switchTrack);
            if(!text && part.subtitleCount>0){
              text=menu("Субтитры",["Без субтитров",...Array.from({length:part.subtitleCount},(_,i)=>"Субтитры "+(i+1))],-1,switchTrack);
              cueTrack=target.addTextTrack("subtitles","AltNet");
              cueTrack.mode="showing";
            }
            if(cueTrack && part.cues){
              for(const c of Array.from(cueTrack.cues)){
                if(c.endTime<part.start-48||c.startTime>=part.start&&c.startTime<part.end)cueTrack.removeCue(c);
              }
              for(const cue of part.cues){
                if(!Array.from(cueTrack.cues).some(c=>c.startTime===cue.start&&c.endTime===cue.end&&c.text===cue.text))
                  cueTrack.addCue(new VTTCue(cue.start,cue.end,cue.text));
              }
            }
          }
          if (part.levels && part.levels.length>1) {
            if (!level) {
              level=document.createElement("select");
              level.setAttribute("aria-label","Качество видео");
              level.title="Выбор применяется со следующего фрагмента";
              if(!toolbar)level.style.cssText="display:block;max-width:100%;margin:6px 0;padding:5px 9px;border-radius:8px;font:inherit;color:#dcf7ff;background:#18242e;border:1px solid #476577";
              level.add(new Option("Авто","-1"));
              part.levels.forEach((v,i)=>level.add(new Option(v+"p",String(i))));
              if(toolbar){
                toolbar.prepend(level);
                level.title="Качество видео";
                level.addEventListener("change",switchTrack);
              }else target.after(level);

            }
            target.addEventListener("resize",showQuality);
            showQuality();
          }
          if (!MediaSource.isTypeSupported(part.mime)) { fallback(); return; }
          if (stream) { append(part); return; }
          try {
            target.removeEventListener("seeking",seekDuringSwitch);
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
      if (streamable) addEventListener("pagehide",e=>{ if (!e.persisted) { disposed = true; slots.delete(id); reset(); } });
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
export const MEDIA_HASH = "J5oKkaa7EeGKf1hgAfXNTxsFm3MljW7VJy7F9DVNyLY=";
