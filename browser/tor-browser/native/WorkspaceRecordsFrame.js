/* Внутренний код Gecko. Страницы сайтов и вложенные документы не получают интерфейс приложения. */
if (!this.altNetRecordsFrameLoaded) {
  this.altNetRecordsFrameLoaded = true;
  let next = 0;
  const pending = new Map();
  function install(doc) {
    if(Services.appinfo.OS!=="Linux")return; // Windows uses the separate account interface.
    const win = doc?.defaultView;
    if (!win || win !== content || win !== win.top || doc.nodePrincipal.isSystemPrincipal ||
        doc.nodePrincipal.originNoSuffix !== "resource://altnet-workspace" ||
        !/^resource:\/\/altnet-workspace\/index\.html(?:$|#section\/[a-z0-9/-]{1,64}$|#altnet-(?:view|open)\?)/.test(doc.documentURI)) return;
    const inner = win.windowGlobalChild.innerWindowId;
    const page = win.wrappedJSObject;
    if (Object.hasOwn(page, "altNetRecords")) return;
    function current() {
      return win === content && doc === content.document && win.windowGlobalChild?.innerWindowId === inner;
    }
    function local(op, key, value) {
      if (!current()) throw new Error("Закрытая страница");
      const [reply] = sendSyncMessage("AltNet:Local", { inner,op,key,value });
      if (!reply?.ok) throw new Error("Личное хранилище AltNet недоступно");
      return reply.value;
    }
    const storage = Cu.createObjectIn(win);
    for (const [name, fn] of Object.entries({
      getItem: key => local("get", String(key)), setItem: (key,value) => {local("set",String(key),String(value));},
      removeItem: key => {local("remove",String(key));}, key: index => local("key", Number(index)),
    })) Cu.exportFunction(fn, storage, {defineAs:name});
    Object.defineProperty(Cu.waiveXrays(storage),"length",{get:Cu.exportFunction(()=>local("length"),win)});
    Object.defineProperty(page,"localStorage",{value:storage, configurable:false});
    const api = Cu.createObjectIn(win);
    Object.defineProperty(Cu.waiveXrays(api),"globalNames",{value:Services.appinfo.OS === "Linux"});
    Object.defineProperty(Cu.waiveXrays(api),"linuxSites",{value:Services.appinfo.OS === "Linux"});
    Cu.exportFunction((bucket, changes) => {
      if (!current() || typeof bucket !== "string") throw new Error("Закрытая страница");
      return new win.Promise((resolve,reject) => {
        if (pending.size >= 32) { reject(new win.Error("Хранилище занято")); return; }
        const id = ++next;
        const timer = win.setTimeout(()=>{
          pending.delete(id);
          reject(new win.Error("Хранилище не ответило"));
        },bucket === "bridge-settings" && Cu.waiveXrays(changes)?.[0]?.op === "import" ? 620000 : bucket === "external-mail" ? 720000 : bucket === "message-capture" ? 80000 : bucket === "document-cdr" ? 240000 : (bucket === "site-transport" || bucket === "media-storage" || bucket === "contact-attachments" || bucket === "name-registry") ? 135000 : 30000);
        pending.set(id,{win,inner,resolve,reject,timer});
        try { sendAsyncMessage("AltNet:Records",{inner,id,bucket,changes:Cu.waiveXrays(changes),
          gesture:win.windowUtils.isHandlingUserInput===true && win.navigator.userActivation?.isActive===true}); }
        catch { win.clearTimeout(timer); pending.delete(id); reject(new win.Error("Некорректный запрос")); }
      });
    },api,{defineAs:"batch"});
    Object.defineProperty(page,"altNetRecords",{value:api,configurable:false});
    if (Services.appinfo.OS !== "Linux" || doc.documentURI.includes("#altnet-") ||
        sendSyncMessage("AltNet:VoiceAccess", {inner})[0] !== true) return;
    const voice = Cu.createObjectIn(win);
    function request(op, muted, details) {
      return new win.Promise((resolve, reject) => {
        // Both values are read via Gecko Xrays during the original synchronous click/key event.
        const gesture = win.windowUtils.isHandlingUserInput === true && win.navigator.userActivation?.isActive === true;
        if (!current() || pending.size >= 32 || (op === "mute" && typeof muted !== "boolean") ||
            (!gesture && (["anonCreate","anonJoin","anonApprove","anonMicOn","join","dial","listen","accept","airCreate","airAdd","airAccept","airUnmute","airTrackOpen","airCameraOn","airEntryStart","airEntryStop","airLinkCreate","airLinkRedeem","airLinkRoute","airLinkApprove","airLinkCancel","airNetworkInvite","airNetworkJoin","airNetworkDecline","airReputationSend"].includes(op) || (op === "mute" && !muted)))) {
          reject(new win.Error("Голосовое действие недоступно")); return;
        }
        const id = ++next;
        const timer = win.setTimeout(() => {
          pending.delete(id);
          sendAsyncMessage("AltNet:VoiceDetach", {inner});
          reject(new win.Error("Голосовой транспорт не ответил"));
        }, 9000);
        pending.set(id, {win, inner, resolve, reject, timer, voice: true});
        try { sendAsyncMessage("AltNet:Voice", {inner, id, op, muted, gesture, ...(details ? {details} : {})}); }
        catch { win.clearTimeout(timer); pending.delete(id); reject(new win.Error("Сеанс закрыт")); }
      });
    }
    for (const op of ["status", "join", "leave", "identity", "verified", "accept"]) {
      Cu.exportFunction(() => request(op), voice, {defineAs: op});
    }
    for (const op of ["dial","listen"]) {
      Cu.exportFunction((localCert,peerCert) => request(op,undefined,{localCert,peerCert}), voice, {defineAs:op});
    }
    Cu.exportFunction(proof => request("prove",undefined,{proof}),voice,{defineAs:"prove"});
    Cu.exportFunction(muted => request("mute", muted), voice, {defineAs: "mute"});
    Cu.exportFunction((op,json) => {
      if (!["anonCreate","anonJoin","anonApprove","anonMicOn","anonMicOff","anonPoll","anonLeave","airEndpoint","airEnable","airCreate","airAdd","airAccept","airDecline","airLeave","airMute","airUnmute","airPoll","airNoise","airTrackOpen","airTrackPush","airTrackPoll","airTrackStop","airCameraOn","airCameraOff","airVideoFrames","airPresented","airReadMissed","airEntryStatus","airEntryStart","airEntryStop","airLinkCreate","airLinkRedeem","airLinkRoute","airLinkApprove","airLinkCancel","airNetworkInvite","airNetworkJoin","airNetworkDecline","airSkipUpdate","airReputationSend","airReputationNext","airReputationAck","airReputationDiscard","airReputationStatus","airChannelSync","airOwnSyncSend","airOwnSyncNext","airOwnSyncAck","airOwnSyncStatus","airClose"].includes(op) ||
          typeof json!=="string" || json.length>380000) throw new win.Error("Недоступно");
      return request(op,undefined,{json});
    },voice,{defineAs:"air"});
    Object.defineProperty(page, "altNetVoice", {value: voice, configurable: false});
    win.addEventListener("pagehide", () => sendAsyncMessage("AltNet:VoiceDetach", {inner}), {once: true});
  }
  function finish(msg, voice) {
    const {id,inner,ok,value}=msg.data;
    const job=pending.get(id);
    if (!job || job.inner !== inner || Boolean(job.voice) !== voice) return;
    pending.delete(id);
    if (job.win !== content || content.windowGlobalChild?.innerWindowId !== inner) return;
    job.win.clearTimeout(job.timer);
    if (ok) job.resolve(Cu.cloneInto(value,job.win));
    else job.reject(new job.win.Error(voice ? "Эфир недоступен в этом профиле" : "Операция не сохранена"));
  }
  // Только верхний документ. Нет объектов AltNet, событий или функций в контексте веб-сайта.
  addEventListener("pageshow",event=>{
    if(event.isTrusted&&content&&event.target===content.document&&content===content.top&&content.document.documentURI.startsWith("https://"))
      sendAsyncMessage("AltNet:TorReady",{id:content.windowGlobalChild.innerWindowId});
  },true);
  addMessageListener("AltNet:TorRead",msg=>{
    const {id,token,lang}=msg.data;
    const doc=content?.document;
    if(!doc||content!==content.top||id!==content.windowGlobalChild?.innerWindowId||
      !doc.documentURI.startsWith("https://")||!doc.nodePrincipal.isContentPrincipal||doc.contentType!=="text/html")return;
    const rows=[];
    let budget=48000,scanned=0;
    const root=doc.querySelector("article,main,[role=main]")||doc.body;
    if(root){
      const walker=doc.createTreeWalker(root,4);
      while(walker.nextNode()&&budget>0&&rows.length<600&&++scanned<=6000){
        const node=walker.currentNode,el=node.parentElement;
        if(!el||el.namespaceURI!=="http://www.w3.org/1999/xhtml"||
          el.closest("script,style,noscript,template,code,pre,nav,form,input,button,select,textarea,iframe,[hidden],[aria-hidden=true],[contenteditable],[translate=no],.notranslate")||
          !el.getClientRects().length||content.getComputedStyle(el).visibility!=="visible")continue;
        const declared=el.closest("[lang]")?.getAttribute("lang")?.split("-")[0]?.toLowerCase();
        if(declared&&declared!==(lang==="ru"?"en":"ru"))continue;
        if(!el.checkVisibility({opacityProperty:true,visibilityProperty:true,contentVisibilityAuto:true}))continue;
        const text=node.data.slice(0,budget).trim().replace(/\s+/g," ");
        if(!text)continue;
        for(const row of text.match(/.{1,850}(?:\s|$)|.{1,850}/gu)||[]){
          if(rows.length>=600)break;
          rows.push(row);budget-=row.length;
        }
      }
    }
    sendAsyncMessage("AltNet:TorRows",{id,token,rows});
  });
  addMessageListener("AltNet:TorTranslate",msg=>{
    const doc=content?.document;
    if(!doc||content!==content.top||content.windowGlobalChild?.innerWindowId!==msg.data.inner||
       doc.nodePrincipal.originNoSuffix!=="resource://altnet-workspace"||
       !/^resource:\/\/altnet-workspace\/index\.html(?:#section\/[a-z0-9/-]{1,64})?$/.test(doc.documentURI))return;
    content.dispatchEvent(new content.CustomEvent("altnet-tor-translate",{detail:Cu.cloneInto(msg.data,content)}));
  });
  addMessageListener("AltNet:DownloadsReady",msg=>{
    if(content?.windowGlobalChild?.innerWindowId===msg.data.inner &&
       content.document.nodePrincipal.originNoSuffix==="resource://altnet-workspace"){
      content.dispatchEvent(new content.Event("altnet-downloads-ready"));
    }
  });
  addMessageListener("AltNet:RecordsReply", msg => finish(msg, false));
  addMessageListener("AltNet:VoiceReply", msg => finish(msg, true));
  addEventListener("DOMWindowCreated", event=>install(event.target),true);
  addEventListener("pagehide", event=>{
    for (const [id, job] of pending) if (job.win.document === event.target) {
      pending.delete(id);
      job.win.clearTimeout(job.timer);
      job.reject(new job.win.Error("Окно закрыто"));
    }
  },true);
}
