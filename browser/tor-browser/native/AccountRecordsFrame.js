/* Dedicated owner-panel frame for Windows builds that retain their existing site/message storage. */
if (!this.altNetAccountFrameLoaded) {
  this.altNetAccountFrameLoaded = true;
  let sequence = 0;
  const jobs = new Map();
  function current(doc) {
    return doc?.defaultView === content && content === content.top && doc === content.document &&
      !doc.nodePrincipal.isSystemPrincipal && doc.nodePrincipal.originNoSuffix === "resource://altnet-workspace" &&
      /^resource:\/\/altnet-workspace\/index\.html(?:#section\/[a-z0-9/-]{1,64})?$/.test(doc.documentURI);
  }
  addEventListener("DOMWindowCreated", event => {
    const doc = event.target;
    if (!current(doc)) return;
    const win = content, inner = win.windowGlobalChild.innerWindowId, page = win.wrappedJSObject;
    if (Object.hasOwn(page, "altNetAccount")) return;
    const api = Cu.createObjectIn(win);
    const call = (op, expected, next) => new win.Promise((resolve, reject) => {
      if (!current(doc) || jobs.size >= 8) { reject(new win.Error("Хранилище недоступно")); return; }
      const id = ++sequence;
      const timer = win.setTimeout(() => { jobs.delete(id); reject(new win.Error("Хранилище не ответило")); }, 10000);
      jobs.set(id, {inner, doc, resolve, reject, timer});
      try { sendAsyncMessage("AltNet:Account", {inner,id,op,expected,next:next && Cu.waiveXrays(next)}); }
      catch { jobs.delete(id); win.clearTimeout(timer); reject(new win.Error("Запись недоступна")); }
    });
    Cu.exportFunction(() => call("read"), api, {defineAs:"read"});
    Cu.exportFunction((expected,next) => call("put",expected,next), api, {defineAs:"write"});
    Object.defineProperty(page, "altNetAccount", {value:api, configurable:false});
  }, true);
  addMessageListener("AltNet:AccountReply", msg => {
    const {inner,id,ok,value} = msg.data, job = jobs.get(id);
    if (!job || job.inner !== inner || !current(job.doc) || content.windowGlobalChild.innerWindowId !== inner) return;
    jobs.delete(id);
    content.clearTimeout(job.timer);
    if (ok) job.resolve(Cu.cloneInto(value,content));
    else job.reject(new content.Error("Хранилище не подтвердило операцию"));
  });
  addEventListener("pagehide", event => {
    for (const [id,job] of jobs) if (job.doc === event.target) {
      jobs.delete(id); job.doc.defaultView.clearTimeout(job.timer); job.reject(new content.Error("Окно закрыто"));
    }
  },true);
}
