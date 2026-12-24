/* Настройки обеих платформ и хранилище учётной записи Windows. */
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
    const call = (op, expected, next, security=false) => new win.Promise((resolve, reject) => {
      if (!current(doc) || jobs.size >= 8) { reject(new win.Error("Хранилище недоступно")); return; }
      const id = ++sequence;
      const timer = win.setTimeout(() => { jobs.delete(id); reject(new win.Error("Хранилище не ответило")); }, ["password","edit","unlock","mail","contactCar","torCopies","meshCar","meshStart"].includes(op)?180000:op==="desktopAir"?13000:10000);
      jobs.set(id, {inner, doc, resolve, reject, timer,security});
      const gesture=win.windowUtils.isHandlingUserInput===true&&win.navigator.userActivation?.isActive===true;
      try { sendAsyncMessage(security?"AltNet:Security":"AltNet:Account", {inner,id,op,expected,gesture,next:next && typeof next==="object" ? Cu.waiveXrays(next) : next}); }
      catch { jobs.delete(id); win.clearTimeout(timer); reject(new win.Error("Запись недоступна")); }
    });
    const policy=Cu.createObjectIn(win);
    Cu.exportFunction(()=>{
      if(!current(doc)||win.windowGlobalChild.innerWindowId!==inner)throw new win.Error("Окно закрыто");
      let legacy;
      if(Services.appinfo.OS==="WINNT"){
        try{legacy={profile:win.localStorage.getItem("altnet.profile.v1"),panic:win.localStorage.getItem("altnet.panic.v1")};}catch{}
      }
      return call("read",undefined,legacy,true);
    },policy,{defineAs:"read"});
    // Вызов только из исходной формы. Сайт не может предоставить свой
    // пароль, адрес хранилища или функцию для чтения секрета.
    Cu.exportFunction(revision=>{
      if(!current(doc)||win.windowGlobalChild.innerWindowId!==inner||!Number.isSafeInteger(revision))
        throw new win.Error("Окно закрыто");
      const button=doc.querySelector('button[data-identity-action="unlock"]');
      const input=button?.form?.querySelector('input[type="password"][data-identity-field="password"]');
      const active=win.windowUtils.isHandlingUserInput===true&&win.navigator.userActivation?.isActive===true;
      const password=active && input && input.value.length>=12 && input.value.length<=256 ? input.value : null;
      if(password!==null)input.value="";
      return call("unlock",revision,password,true);
    },policy,{defineAs:"openProfile"});
    Cu.exportFunction((profile,panic,expected)=>call("change",expected,{profile,panic},true),policy,{defineAs:"change"});
    Cu.exportFunction((revision,accountRevision)=>{
      if(!Number.isSafeInteger(revision)||!Number.isSafeInteger(accountRevision))throw new win.Error("Неверная ревизия");
      return call("password",revision,accountRevision,true);
    },policy,{defineAs:"changePassword"});
    Cu.exportFunction((revision,accountRevision,action)=>{
      if(!Number.isSafeInteger(revision)||!Number.isSafeInteger(accountRevision)||
         typeof action!=="string"||!action.length||action.length>6*1024*1024+1024)
        throw new win.Error("Неверное действие");
      return call("edit",revision,{accountRevision,action},true);
    },policy,{defineAs:"editAccount"});
    Cu.exportFunction(()=>call("deviceSyncMode",undefined,undefined,true),policy,{defineAs:"deviceSyncMode"});
    if(Services.appinfo.OS==="Linux" || (Services.appinfo.OS==="WINNT" &&
        sendSyncMessage("AltNet:MailAvailable",{}).some(value=>value===true))){
      Cu.exportFunction((revision,accountRevision,action)=>{
        if(!Number.isSafeInteger(revision)||!Number.isSafeInteger(accountRevision)||typeof action!=="string"||
           action.length>70000||!win.windowUtils.isHandlingUserInput)throw new win.Error("Нужно подтверждение");
        return call("mail",revision,{accountRevision,action},true);
      },policy,{defineAs:"mailbox"});
      Cu.exportFunction((issuer,device,token)=>{
        if(typeof token!=="string"||token.length>60000||![issuer,device].every(x=>typeof x==="string"&&/^[a-f0-9]{64}$/.test(x)))
          throw new win.Error("Недопустимый конверт");
        return call("mailChannel",undefined,{issuer,device,token},true);
      },policy,{defineAs:"mailChannel"});
      Cu.exportFunction(()=>call("mailStatus",undefined,undefined,true),policy,{defineAs:"mailStatus"});
      if(Services.appinfo.OS==="WINNT"){
        Cu.exportFunction(change=>call("torCopies",undefined,change,true),policy,{defineAs:"torCopies"});
        Cu.exportFunction(cid=>call("contactCar",undefined,cid,true),policy,{defineAs:"contactCar"});
      }
    }
    Cu.exportFunction((op,value)=>{
      if(typeof op!=="string"||op.length>16||typeof value!=="string"||value.length>4096)throw new win.Error("Команда недоступна");
      return call("desktopAir",undefined,{op,value},true);
    },policy,{defineAs:"desktopAir"});
    Object.defineProperty(page,"altNetDesktopRole",{value:Services.appinfo.OS==="WINNT"?"guest":"host",configurable:false});
    Cu.exportFunction(()=>call("lock",undefined,undefined,true),policy,{defineAs:"lock"});
    Object.defineProperty(page,"altNetSecurity",{value:policy,configurable:false});
    win.addEventListener("pagehide",()=>sendAsyncMessage("AltNet:SecurityDetach",{inner}),{once:true});
    if(Services.appinfo.OS!=="WINNT")return;
    Cu.exportFunction((op,key,value)=>call("web",undefined,{op,key,value:value && typeof value==="object"?Cu.waiveXrays(value):value},true),policy,{defineAs:"torWeb"});
    Cu.exportFunction((op,cid)=>{
      if(!["meshState","meshStart","meshStop","meshCar"].includes(op)||
          op==="meshCar" && (typeof cid!=="string"||cid.length!==59))throw new win.Error("Команда недоступна");
      return call(op,undefined,cid,true);
    },policy,{defineAs:"windowsMesh"});
    Cu.exportFunction(() => call("read"), api, {defineAs:"read"});
    Cu.exportFunction((expected,next) => call("put",expected,next), api, {defineAs:"write"});
    Object.defineProperty(page, "altNetAccount", {value:api, configurable:false});
  }, true);
  addMessageListener("AltNet:SecurityChanged",()=>{
    if(current(content.document))content.dispatchEvent(new content.CustomEvent("altnet:security-changed"));
  });
  addMessageListener("AltNet:CopiesChanged",msg=>{
    if(current(content.document)&&content.windowGlobalChild.innerWindowId===msg.data.inner)
      content.dispatchEvent(new content.CustomEvent("altnet:copies-changed"));
  });
  addMessageListener("AltNet:RatingsChanged",()=>{
    if(current(content.document))content.dispatchEvent(new content.CustomEvent("altnet:ratings-changed"));
  });
  addMessageListener("AltNet:AccountChanged",()=>{
    if(current(content.document))content.dispatchEvent(new content.CustomEvent("altnet:account-changed"));
  });
  addMessageListener("AltNet:SecurityReply",msg=>finish(msg,true));
  addMessageListener("AltNet:AccountReply", msg => {
    finish(msg,false);
  });
  function finish(msg,security){
    const {inner,id,ok,value} = msg.data, job = jobs.get(id);
    if (!job || job.security!==security || job.inner !== inner || !current(job.doc) || content.windowGlobalChild.innerWindowId !== inner) return;
    jobs.delete(id);
    content.clearTimeout(job.timer);
    if (ok) job.resolve(Cu.cloneInto(value,content));
    else job.reject(new content.Error("Хранилище не подтвердило операцию"));
  }
  addEventListener("pagehide", event => {
    for (const [id,job] of jobs) if (job.doc === event.target) {
      jobs.delete(id); job.doc.defaultView.clearTimeout(job.timer); job.reject(new content.Error("Окно закрыто"));
    }
  },true);
}
