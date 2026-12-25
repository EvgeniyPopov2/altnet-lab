/* Хранилище приложения принадлежит нативному окну. Обычные вкладки к нему не подключаются. */
import { setTimeout, clearTimeout } from "resource://gre/modules/Timer.sys.mjs";
import { createVoiceSession } from "moz-src:///browser/components/abouttor/VoiceSession.sys.mjs";
const BUCKETS = new Set(["localStorage", "altnet-published-sites", "altnet-ipfs-site-cache", "altnet-sitebuilder-drafts", "altnet-offline-audio"]);
const DB_NAME = "workspace-v1";
const STORE = "records";
const DATA_ORIGIN = "resource://altnet-client-data/";
let opening;

function database(window) {
  if (!opening) {
    const principal = Services.scriptSecurityManager.createContentPrincipal(Services.io.newURI(DATA_ORIGIN), {});
    opening = new Promise((resolve, reject) => {
      const req = window.indexedDB.openForPrincipal(principal, DB_NAME, 1);
      req.onupgradeneeded = () => req.result.createObjectStore(STORE);
      req.onerror = () => reject(new Error("Хранилище приложения недоступно"));
      req.onsuccess = () => {
        const db = req.result;
        db.onversionchange = () => { db.close(); opening = undefined; };
        resolve(db);
      };
    }).catch(error => { opening = undefined; throw error; });
  }
  return opening;
}

function keyFor(bucket, key) {
  if (!BUCKETS.has(bucket) || typeof key !== "string" || !key || key.length > 2048 ||
      (bucket === "localStorage" && !key.startsWith("altnet."))) throw new Error("Неизвестная запись приложения");
  return [bucket, key];
}

const CAR_BUCKET="altnet-ipfs-site-cache";
function previewTools(){
  return ChromeUtils.importESModule("moz-src:///browser/components/abouttor/PasswordRotation.sys.mjs");
}

// Только для доверенного владельца. Не экспортировать функцию сайту или через общий обработчик IPC.
export async function workspaceRecordBatch(window, bucket, changes) {
  if (!Array.isArray(changes) || !changes.length || changes.length > 10000) throw new Error("Некорректная операция");
  for (const item of changes) {
    if(bucket===CAR_BUCKET && changes.length===1 && ["preview","sweep"].includes(item?.op))continue;
    if (!item || !["read", "add", "put", "delete", "metadata"].includes(item.op)) throw new Error("Некорректная запись");
    keyFor(bucket, item.key);
    if (item.op === "metadata" && (bucket !== "altnet-published-sites" || item.key !== "meta:") &&
        !(bucket===CAR_BUCKET && changes.length===1 && /^profile:(fast|anon):$/.test(item.key))) throw new Error("Недоступно");
  }
  const db = await database(window);
  return new Promise((resolve, reject) => {
    const mode = changes.every(item => item.op === "read" || item.op === "metadata") ? "readonly" : "readwrite";
    const tx = db.transaction(STORE, mode, { durability: "strict" });
    const store = tx.objectStore(STORE), results = [];
    tx.oncomplete = () => resolve(results);
    tx.onabort = () => reject(new Error("Изменения хранилища отменены"));
    try {
      for (const [index, item] of changes.entries()) {
        if(item.op==="preview" || item.op==="sweep"){
          previewTools().previewBatch(window.IDBKeyRange,store,item,results);
          continue;
        }
        const key = keyFor(bucket, item.key);
        const part=bucket===CAR_BUCKET && /^profile:(anon|fast):(b[a-z2-7]{58})$/.exec(item.key);
        const range=part && previewTools().previewRange(window.IDBKeyRange,part[1],part[2]);
        if(range && item.op!=="read")store.delete(range);
        if (item.op === "read") {
          const req = store.get(key);
          req.onsuccess = () => {
            results[index] = req.result;
            if(req.result!==undefined || !range)return;
            const cached=store.openCursor(range,"prev");
            cached.onsuccess=()=>{
              if(cached.result && Date.now()-cached.result.key[3]<previewTools().PREVIEW_AGE)results[index]=cached.result.value;
            };
          };
        } else if(item.op==="metadata" && bucket===CAR_BUCKET){
          const range=window.IDBKeyRange.bound(key,[bucket,item.key+"\uffff"]);
          const request=store.getAllKeys(range,500);
          request.onsuccess=()=>{results[index]=request.result.map(row=>row[1]);};
        } else if (item.op === "metadata") {
          const range = window.IDBKeyRange.bound([bucket,"meta:"],[bucket,"meta:\uffff"]);
          const req = store.openCursor(range);
          const rows = results[index] = [];
          req.onsuccess = () => {
            if (req.result) { rows.push([req.result.key[1], req.result.value]); req.result.continue(); }
          };
        } else if (item.op === "delete") store.delete(key);
        else store[item.op](item.value, key);
      }
    } catch (error) { tx.abort(); reject(error); }
  });
}


let localDb, ring;
function localDatabase() {
  if (!localDb) {
    const file = Services.dirsvc.get("ProfD", Ci.nsIFile).clone();
    file.append("altnet-workspace.sqlite");
    const db = Services.storage.openDatabase(file);
    try {
      db.executeSimpleSQL("PRAGMA synchronous=FULL");
      db.executeSimpleSQL("CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, secret TEXT NOT NULL)");
      if (Services.appinfo.OS === "Linux") {
        ring = ChromeUtils.importESModule("moz-src:///browser/components/abouttor/LinuxWorkspaceCipher.sys.mjs").linuxRing();
      } else {
        const sdr = Cc["@mozilla.org/security/sdr;1"].getService(Ci.nsISecretDecoderRing);
        ring = {
          seal: (_, value) => sdr.encryptString(binaryText(value)),
          open: (_, value) => new TextDecoder().decode(Uint8Array.from(sdr.decryptString(value), ch => ch.charCodeAt(0))),
        };
      }
      localDb = db;
    } catch (error) { db.close(); throw error; }
  }
  return localDb;
}
function local(sql, values, read) {
  const stmt = localDatabase().createStatement(sql);
  try {
    for (const [key, value] of Object.entries(values)) stmt.params[key] = value;
    if (read) return stmt.executeStep() ? stmt.row.value : null;
    stmt.execute();
    return null;
  } finally { stmt.finalize(); }
}
function binaryText(text) {
  const bytes = new TextEncoder().encode(text), parts = [];
  for (let i = 0; i < bytes.length; i += 8192) parts.push(String.fromCharCode(...bytes.subarray(i, i + 8192)));
  return parts.join("");
}
// Только зашифрованная реплика конкретного устройства. Страница не получает
// привилегированный объект, ключи Tor и доступ к другим записям.
export function deviceReplicaRecord(key,expected,next) {
  const part=/^altnet\.device-part\.v1\.[a-f0-9]{64}$/.test(key);
  if(!part&&!(next===undefined&&/^altnet\.motion\.v1\.[a-f0-9]{64}\.(?:[0-9]|1[0-9]|2[0-3])$/.test(key))&&!/^altnet\.device-space\.v1\.[a-f0-9]{64}$/.test(key))throw Error("Некорректная запись устройства");
  const old=localOperation("panel","get",key);
  if(next===undefined)return old;
  if(part&&next===null&&old===expected)return localOperation("panel","remove",key);
  if(old!==expected || typeof next!=="string" || next.length>(part?120000:3200000))throw Error("История устройств изменилась");
  localOperation("panel","set",key,next);
}
function localOperation(role, op, name, value) {
  if (role === "viewer" && (op !== "get" || typeof name !== "string" || !name.startsWith("altnet.sites.published."))) throw new Error("Недоступно");
  if(name===PROFILE_KEY||name===PANIC_KEY){
    if(securityBusy||securityFailed)throw Error("Профиль закрыт");
    const state=readPolicy();
    if(state){
      if(op!=="get")throw Error("Используйте панель безопасности");
      return name===PROFILE_KEY?state.profile:(state.panic?"1":"0");
    }
  }
  if (op === "length") return local("SELECT count(*) AS value FROM settings", {}, true);
  if (op === "key" && Number.isSafeInteger(name) && name >= 0) return local("SELECT name AS value FROM settings ORDER BY rowid LIMIT 1 OFFSET :idx", {idx:name}, true);
  keyFor("localStorage", name);
  if (op === "get") {
    const secret = local("SELECT secret AS value FROM settings WHERE name=:name", {name}, true);
    return secret === null ? null : ring.open(name, secret);
  }
  if (op === "remove") return local("DELETE FROM settings WHERE name=:name", {name});
  if (op === "set" && typeof value === "string" && value.length <= 5 * 1024 * 1024) {
    localDatabase();
    return local("INSERT INTO settings(name,secret) VALUES(:name,:secret) ON CONFLICT(name) DO UPDATE SET secret=excluded.secret",
      {name, secret:ring.seal(name, value)});
  }
  throw new Error("Недоступно");
}

const PROFILE_KEY="altnet.profile.v1", PANIC_KEY="altnet.panic.v1";
const securityPanels=new Set();
let securityBusy=false, securityFailed=false, securityEpoch=0, privateSession=null, passwordChange=null;
function securityOwner(panel,inner) {
  const bc=panel?.browsingContext, doc=bc?.currentWindowGlobal;
  return securityPanels.has(panel) && panel.isConnected && bc===bc?.top && !!doc &&
    Number.isSafeInteger(inner) && inner>0 && doc.innerWindowId===inner &&
    !doc.documentPrincipal.isSystemPrincipal && doc.documentPrincipal.originNoSuffix==="resource://altnet-workspace" &&
    /^resource:\/\/altnet-workspace\/index\.html(?:#section\/[a-z0-9/-]{1,64})?$/.test(doc.documentURI.spec);
}
let openedPolicy=null,openingPolicy=null;
function policyRow() {
  const db=localDatabase();
  if(!db.tableExists("security_v1"))return null;
  const stmt=db.createStatement("SELECT revision,secret FROM security_v1 WHERE slot=1");
  try {
    if(!stmt.executeStep())throw Error("Нет записи безопасности");
    return {revision:stmt.row.revision,secret:stmt.row.secret};
  } finally {stmt.finalize();}
}
function readPolicy() {
  const row=policyRow();
  if(!row&&!openedPolicy)return null;
  if(!row||!openedPolicy||openedPolicy.secret!==row.secret||row.revision!==openedPolicy.value.revision)throw Error("Состояние не подтверждено");
  return Object.freeze({...openedPolicy.value,sessionLocked:!privateSession});
}
function windowsKeyStore(){
  return Cc["@mozilla.org/security/oskeystore;1"].getService(Ci.nsIOSKeyStore);
}
async function openPolicy(row) {
  let plain;
  if(Services.appinfo.OS==="WINNT"){
    const parts=row.secret.split(":");
    if(parts.length!==2||!/^AltNet-Policy-[a-f0-9-]{36}$/.test(parts[0]))throw Error("Ошибка ключа");
    const bytes=await windowsKeyStore().asyncDecryptBytes(parts[0],parts[1]);
    plain=new TextDecoder("utf-8",{fatal:true}).decode(Uint8Array.from(bytes));
  }else plain=ring.open("security_v1",row.secret);
  const value=JSON.parse(plain);
  if(!Number.isSafeInteger(row.revision)||row.revision<1||value?.revision!==row.revision||
     !["fast","anon"].includes(value.profile)||typeof value.panic!=="boolean"||
     Object.keys(value).sort().join(",")!=="panic,profile,revision")throw Error("Ошибка состояния");
  return Object.freeze({secret:row.secret,value:Object.freeze(value)});
}
// Только нативная панель. Старая пара значений остаётся на месте для отката.
async function writePolicy(prior,profile,panic,guard) {
  const db=localDatabase(),revision=(prior?.revision??0)+1;
  if(!Number.isSafeInteger(revision)||!["anon","fast"].includes(profile)||typeof panic!=="boolean")throw Error("Ошибка состояния");
  const plain=JSON.stringify({revision,profile,panic});
  let secret;
  if(Services.appinfo.OS==="WINNT"){
    const store=windowsKeyStore();
    const label=prior?openedPolicy.secret.split(":")[0]:"AltNet-Policy-"+Services.uuid.generateUUID().toString().slice(1,-1);
    if(!prior&&!await store.asyncSecretAvailable(label)){
      if(!guard())throw Error("Окно закрыто");
      await store.asyncGenerateSecret(label);
    }
    if(!guard())throw Error("Окно закрыто");
    secret=label+":"+await store.asyncEncryptBytes(label,Array.from(new TextEncoder().encode(plain)));
  }else secret=ring.seal("security_v1",plain);
  const opened=await openPolicy({revision,secret});
  if(!guard()||opened.value.profile!==profile||opened.value.panic!==panic)throw Error("Не удалось проверить запись");
  db.executeSimpleSQL("BEGIN IMMEDIATE");
  try {
    const current=readPolicy();
    if(!guard()||current?.revision!==prior?.revision||current?.profile!==prior?.profile||current?.panic!==prior?.panic)throw Error("Состояние изменилось");
    if(!prior)db.executeSimpleSQL("CREATE TABLE security_v1 (slot INTEGER PRIMARY KEY CHECK(slot=1), revision INTEGER NOT NULL, secret TEXT NOT NULL)");
    local("INSERT OR REPLACE INTO security_v1(slot,revision,secret) VALUES(1,:revision,:secret)",{revision,secret});
    const stored=policyRow();
    if(stored.revision!==revision||stored.secret!==secret||!guard())throw Error("Ошибка записи");
    db.executeSimpleSQL("COMMIT");
    openedPolicy=opened;
    return readPolicy();
  } catch(error) {
    try {db.executeSimpleSQL("ROLLBACK");} catch {securityFailed=true;}
    throw error;
  }
}
async function initializePolicy(panel,inner,legacy) {
  const epoch=securityEpoch;
  const guard=()=>!securityBusy&&!securityFailed&&epoch===securityEpoch&&securityOwner(panel,inner);
  if(!guard())throw Error("Недоступно");
  const stored=policyRow();
  if(stored&&!openedPolicy){
    const loaded=await openPolicy(stored);
    if(!guard())throw Error("Окно закрыто");
    if(!openedPolicy)openedPolicy=loaded;
  }
  const current=readPolicy();
  if(current&&guard())return current;
  if(current||!guard())throw Error("Недоступно");
  const localProfile=localOperation("panel","get",PROFILE_KEY),localPanic=localOperation("panel","get",PANIC_KEY);
  const dom=Services.appinfo.OS==="WINNT"?legacy:{profile:null,panic:null};
  if(!dom||![null,"anon","fast"].includes(dom.profile)||![null,"0","1"].includes(dom.panic)||
     ![null,"anon","fast"].includes(localProfile)||![null,"0","1"].includes(localPanic)||
     (dom.profile!==null&&localProfile!==null&&dom.profile!==localProfile)||
     (dom.panic!==null&&localPanic!==null&&dom.panic!==localPanic))throw Error("Конфликт настроек");
  return writePolicy(null,dom.profile??localProfile??"anon",(dom.panic??localPanic)==="1",guard);
}
async function securitySnapshot(panel,inner,legacy) {
  if(!securityOwner(panel,inner)||securityFailed||securityBusy)throw Error("Профиль закрыт");
  if(stopping)await stopping;
  if(!openedPolicy){
    if(!openingPolicy)openingPolicy=initializePolicy(panel,inner,legacy).finally(()=>{openingPolicy=null;});
    await openingPolicy;
  }
  if(!securityOwner(panel,inner)||securityFailed||securityBusy||stopping)throw Error("Профиль закрыт");
  if(privateSession?.vault){
    try {privateSession.vault.check();}
    catch {await revokePrivateSession();notifySecurity();throw Error("Хранилище изменилось");}
  }
  const state=readPolicy();
  return privateSession && (privateSession.panel!==panel||privateSession.inner!==inner)?
    Object.freeze({...state,sessionLocked:true}):state;
}
function notifyCopies(panel,inner){
  try{panel.messageManager?.sendAsyncMessage("AltNet:CopiesChanged",{inner});}catch{}
}
function notifySecurity() {
  for(const panel of securityPanels)try{panel.messageManager.sendAsyncMessage("AltNet:SecurityChanged");}catch{}
}
// Доступен только привилегированному владельцу процесса. Страница не передаёт
// ни функцию остановки, ни ключи. После перезапуска сеанс всегда закрыт.
export function attachPrivateSession(panel,inner,revision,stop) {
  const state=readPolicy();
  if(!securityOwner(panel,inner)||securityBusy||securityFailed||passwordChange||privateSession||stopping||typeof stop!=="function"||
     !state||state.revision!==revision||state.panic||state.profile!=="anon")throw Error("Сеанс недоступен");
  const session={panel,inner,stop};
  privateSession=session;
  return ()=>{
    if(privateSession!==session||securityBusy||securityFailed||!securityOwner(panel,inner))return false;
    try {return readPolicy()?.revision===revision;}catch{return false;}
  };
}
let stopping;
// Только привилегированный потребитель, без команды IPC для страницы.
// Возвращается результат проверки подписанного маршрута без адресов и ключей.
export async function verifyPrivateContact(panel,inner,issuer,device) {
  const current=privateSession;
  const valid=()=>current?.vault && privateSession===current && current.panel===panel && current.inner===inner &&
    securityOwner(panel,inner) && !securityBusy && !securityFailed && !passwordChange &&
    readPolicy()?.revision===current.revision;
  try {
    if(!valid())return false;
    const verified=await current.vault.verifyContact(issuer,device);
    if(!valid())return false;
    current.vault.check();
    return verified===true;
  } catch {
    if(current?.vault && current===privateSession){
      try {current.vault.check();}
      catch {await revokePrivateSession();notifySecurity();}
    }
    return false;
  }
}
function revokePrivateSession() {
  dropTorDesks();
  const active=privateSession;
  privateSession=null;
  if(!active)return stopping??Promise.resolve();
  const pending=Promise.resolve().then(()=>active.stop()).then(ok=>{
    if(ok!==true)throw Error("Остановка не подтверждена");
    stopping=null;
  }).catch(error=>{securityFailed=true;notifySecurity();throw error;});
  stopping=pending;
  return pending;
}
async function changeSecurity(panel,inner,expected,next) {
  if(passwordChange)await cancelPasswordChange();
  if(!securityOwner(panel,inner)||securityBusy||securityFailed||!next||
     !["fast","anon"].includes(next.profile)||typeof next.panic!=="boolean")throw Error("Недоступно");
  const prior=readPolicy();
  if(!prior||prior.revision!==expected||securityBusy||securityFailed)throw Error("Состояние изменилось");
  closeExternalMail();
  const issued=++securityEpoch;
  securityBusy=true;
  const guard=()=>securityOwner(panel,inner)&&issued===securityEpoch&&!securityFailed;
  try {
    const closing=revokePrivateSession();
    voice.release();closeAir();
    await Promise.all([closing,stopDesktop(),stopFastNode(),...Array.from(transports,async proc=>{await proc.kill();await proc.wait();})]);
    if(!guard())throw Error("Окно закрыто");
    if(Services.appinfo.OS==="Linux"&&next.panic)pausePublication(true);
    const state=await writePolicy(prior,next.profile,next.panic,guard);
    if(Services.appinfo.OS==="Linux"&&prior.panic&&!next.panic)pausePublication(false);
    if(prior.profile!==next.profile && protectedRows(localDatabase())){
      for(const other of securityPanels){
        try{other.messageManager.sendAsyncMessage("AltNet:AccountChanged");}catch{}
      }
    }
    return state;
  } catch(error){securityFailed=true;throw error;}
  finally {securityBusy=false;notifySecurity();}
}
function cancelPasswordChange() {
  if (!passwordChange) return Promise.resolve();
  passwordChange.cancelled=true;
  if(passwordChange.kept)void passwordChange.kept.close().catch(()=>{securityFailed=true;notifySecurity();});
  return passwordChange.done;
}

const mailWindows=new WeakMap();
function mailOwner(panel){
  const win=panel.ownerDocument.defaultView;
  return Services.appinfo.OS==="Linux"?owners.get(win)===panel:
    Services.appinfo.OS==="WINNT"&&mailWindows.get(win)===panel;
}
function windowsMailFiles(){
  const archive=Services.dirsvc.get("GreD",Ci.nsIFile).clone();
  archive.append("omni.ja");
  const zip=Cc["@mozilla.org/libjar/zip-reader;1"].createInstance(Ci.nsIZipReader);
  zip.open(archive);
  try{
    const name="altnet-native/mail.json";
    if(!zip.hasEntry(name))return null;
    const size=zip.getEntry(name).realSize;
    if(!size||size>128*1024)throw Error();
    const input=Cc["@mozilla.org/binaryinputstream;1"].createInstance(Ci.nsIBinaryInputStream);
    input.setInputStream(zip.getInputStream(name));
    try{return JSON.parse(new TextDecoder().decode(Uint8Array.from(input.readByteArray(size))));}
    finally{input.close();}
  }finally{zip.close();}
}
async function windowsMailProcess(mode,Subprocess){
  const manifest=windowsMailFiles();
  const storage=mode==="tor" || mode==="tor-read";
  if(storage && (!manifest?.["windows_replicas.py"]||!manifest["replica_car.py"]))throw Error();
  if(!manifest||!manifest["python.exe"]||!manifest["reputation_mailbox.py"]||
     !manifest["tor.exe"]||!manifest["lyrebird.exe"]||!manifest["catalog.json"])throw Error();
  const root=Services.dirsvc.get("GreD",Ci.nsIFile).clone();
  root.append("altnet-mail");
  // Запрещены добавленные модули, ссылки и расхождения с упакованным списком.
  const files=[];
  function collect(dir,prefix){
    if(dir.isSymlink()||!dir.isDirectory()||prefix.length>256)throw Error();
    for(const entry of dir.directoryEntries){
      const path=prefix+entry.leafName;
      if(entry.isSymlink()||!Object.keys(manifest).some(key=>key===path||key.startsWith(path+"/")))throw Error();
      if(entry.isDirectory())collect(entry,path+"/");
      else if(entry.isFile()&&/^[a-f0-9]{64}$/.test(manifest[path]))files.push([entry.path,manifest[path]]);
      else throw Error();
    }
  }
  collect(root,"");
  if(files.length!==Object.keys(manifest).length)throw Error();
  for(let i=0;i<files.length;i+=8){
    await Promise.all(files.slice(i,i+8).map(async([file,hash])=>{
      if(await IOUtils.computeHexDigest(file,"sha256")!==hash)throw Error();
    }));
  }
  // В графическом процессе Windows stderr может быть недействительным.
  // Не наследуем его и не отправляем диагностику в протокол или журнал.
  // Только собственному процессу обмена, только локальный каталог профиля Gecko.
  let profileCache="";
  if(mode==="serve") {
    try {profileCache=Services.dirsvc.get("ProfLD",Ci.nsIFile).path;} catch {}
  }
  const proc=await Subprocess.call({command:PathUtils.join(root.path,"python.exe"),workdir:root.path,stderr:"pipe",
    environmentAppend:true,environment:{ALTNET_MAIL_CACHE_PROFILE:profileCache,
      ALTNET_REPLICA_PROFILE:storage||mode==="serve"?Services.dirsvc.get("ProfD",Ci.nsIFile).path:""},
    arguments:["-I","-S","-B","-u",PathUtils.join(root.path,storage?"windows_replicas.py":"reputation_mailbox.py"),mode]});
  (async()=>{while((await proc.stderr.read()).byteLength){}})().catch(()=>{});
  return proc;
}
const mailRuntime={after:setTimeout,cancel:clearTimeout,spawn:mode=>{
  if(!["create","serve"].includes(mode))throw Error();
  const {Subprocess}=ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
  if(Services.appinfo.OS==="WINNT")return windowsMailProcess(mode,Subprocess);
  if(Services.appinfo.OS!=="Linux")throw Error();
  const script=PathUtils.join(Services.dirsvc.get("GreD",Ci.nsIFile).path,"altnet-linux","reputation_mailbox.py");
  return Subprocess.call({command:"/usr/bin/python3",arguments:["-I","-B",script,mode]});
}};
async function changeProtectedAccount(panel,inner,revision,accountRevision,edit,login) {
  if (!securityOwner(panel,inner) || securityBusy || securityFailed || passwordChange || stopping ||
      (!login && (!Number.isSafeInteger(accountRevision) || accountRevision<1)) || !Number.isSafeInteger(revision)) throw Error("Недоступно");
  const prior=readPolicy();
  if (!prior || prior.panic || prior.revision!==revision) throw Error("Профиль закрыт");
  if(login) {
    if(prior.profile!=="anon"||privateSession||edit)throw Error("Недоступно");
    if(!protectedRows(localDatabase()))return "ordinary";
    if(!login.gesture||typeof login.password!=="string"||login.password.length<12||login.password.length>256)
      return "denied";
    accountRevision=accountOperation([{op:"read",key:"current"}])[0]?.revision;
    if(!Number.isSafeInteger(accountRevision)||accountRevision<1)throw Error();
  }
  if (edit) {
    if(typeof edit.action!=="string"||!edit.action.length||edit.action.length>6*1024*1024+1024)throw Error();
    // Действие без секрета остаётся в обычном пути, который повторяет проверку под BEGIN IMMEDIATE.
    if(edit.mail){
      if(prior.profile!=="anon"||!mailOwner(panel))throw Error();
    }else if (!protectedRows(localDatabase())) return "ordinary";
    if (!edit.gesture) throw Error("Нужно нажатие в активной панели");
    if((air?.active || voice.active) && ["devicePrepare","deviceReceive","deviceResolve"].includes(JSON.parse(edit.action)?.op))
      return "invalid";
  }
  const parent=panel.ownerDocument.defaultView,clock=parent.performance;
  const epoch=securityEpoch,deadline=clock.now()+150000;
  let finish;
  const token={panel,inner,cancelled:false,done:new Promise(resolve=>{finish=resolve;})};
  // Только отправка уже связанной паре или локальная отметка материала.
  // Пароль, жест, владелец, CAS и полная проверка новых маршрутов обязательны.
  let retainedAction;
  if(edit && prior.profile==="anon" && privateSession?.worker && privateSession.vault &&
      privateSession.panel===panel && privateSession.inner===inner && privateSession.revision===revision &&
      privateSession.vault.revision===accountRevision && mailOwner(panel)){
    const action=JSON.parse(edit.action);
    if((edit.mail ? action?.op==="queue" : action?.op==="mark" && action.kind==="content") &&
        privateSession.worker.hold()){
      retainedAction=action;
      token.kept=privateSession.worker;
      privateSession.stop=privateSession.vault.close;
    }
  }
  closeExternalMail();
  passwordChange=token;
  const guard=()=>{
    if (token!==passwordChange || token.cancelled || securityBusy || securityFailed ||
        securityEpoch!==epoch || privateSession || stopping || clock.now()>=deadline ||
        !securityOwner(panel,inner) || readPolicy()?.revision!==revision)
      throw Error("Действие отменено");
  };
  const labels={
    current:"Введите текущий пароль учётной записи AltNet на этом устройстве.",
    new:"Введите новый пароль от 12 до 256 символов. После смены потребуется войти заново.",
    confirm:"Повторите новый пароль, чтобы подтвердить смену.",
  };
  const ask=(stage,description)=>{
    guard();
    const input={value:""};
    try {
      const title=edit?"AltNet · Подтверждение изменений":"AltNet · Изменение пароля";
      const prompt=edit?description+"\n\n"+labels.current:labels[stage];
      if (!Services.prompt.promptPassword(parent,title,prompt,input,null,{})) return null;
      guard();
      return input.value;
    } finally { input.value=""; }
  };
  const resume=edit && privateSession?.vault && privateSession.panel===panel && privateSession.inner===inner;
  let prepared;
  try {
    await revokePrivateSession();
    guard();
    const {rotateStoredPassword,editStoredAccount,openStoredTorSession,editMailbox,backgroundMailbox,makeEndpoint,runMailbox}=ChromeUtils.importESModule("moz-src:///browser/components/abouttor/PasswordRotation.sys.mjs");
    const activate=async()=>{
      guard();
      prepared.check();
      const vault=prepared,owner={panel,inner,revision,vault,stop:vault.close};
      if(backgroundMailbox && mailOwner(panel)){
        const valid=()=>{
          const policy=readPolicy();
          if(privateSession!==owner||!securityOwner(panel,inner)||securityFailed||securityBusy||passwordChange||
             policy?.panic||policy?.profile!=="anon"||policy.revision!==revision||!mailOwner(panel))throw Error();
        };
        const runtime={...mailRuntime,guard:valid,
          saveMirror:["Linux","WINNT"].includes(Services.appinfo.OS)?async(cid,car,current,group,packed,repair,via)=>{
            const check=()=>{current();valid();vault.check();};
            check();
            const expected=group===undefined || packed ? car.byteLength : 68+2*Math.ceil(car.byteLength/4);
            const [status]=await torReplicaCommand({op:"mirror",namespace:owner.replicaScope,cid,group,packed,repair,via},car,check);
            check();
            if(!status.online || !status.items?.some(row=>row.cid===cid && row.group===group && row.bytes===expected))
              throw Object.assign(Error(),{retryMirror:true});
          }:undefined,
          copiesChanged:()=>{if(privateSession===owner)notifyCopies(panel,inner);},
          failedRollback:()=>{securityFailed=true;notifySecurity();},
          changed:revoked=>{
            if(revoked){voice.release();closeAir();}
            for(const target of securityPanels)try{
              target.messageManager.sendAsyncMessage(target===panel?"AltNet:RatingsChanged":"AltNet:AccountChanged");
            }catch{}
          }
        };
        const box=backgroundMailbox(vault);
        owner.replicaScope=box.replicaScope;
        if(token.kept){
          const fresh=await box.routes(guard);
          guard();vault.check();
          if(!mailOwner(panel))throw Error();
          if(token.kept.attach(box,fresh,runtime,retainedAction)){
            owner.worker=token.kept;
            token.kept=null;
          }else{
            await token.kept.close();
            token.kept=null;
            guard();vault.check();
          }
        }
        owner.worker??=runMailbox(box,runtime);
        owner.stop=async()=>{await Promise.all([owner.worker.close(),vault.close()]);return !securityFailed;};
      }
      privateSession=owner;
      owner.worker?.setVoicePriority?.(voiceBusy());
      prepared=null;
      notifyDownloadSession(panel,inner);
    };
    if(login){
      try {
        prepared=await openStoredTorSession({db:localDatabase(),expected:accountRevision,guard,password:login.password});
        await activate();
        return accountRevision;
      } catch {return "denied";}
      finally {login.password=null;}
    }
    const options={db:localDatabase(),expected:accountRevision,guard,ask,failedRollback:()=>{securityFailed=true;}};
    let closeCalls=false;
    const result=edit?.mail?await editMailbox({...options,action:edit.action,generate:()=>makeEndpoint(mailRuntime),
      resume:vault=>{prepared=vault;}}):edit?await editStoredAccount({...options,profile:prior.profile,action:edit.action,
      resume:resume?vault=>{prepared=vault;}:undefined,
      identityChanged:()=>{closeCalls=true;},certificate:async()=>{
      guard();
      if (prior.profile!=="fast" || Services.appinfo.OS!=="Linux" || owners.get(parent)!==panel) throw Error();
      const {localCert}=await readVoicePins();
      guard();
      return localCert;
    }}):await rotateStoredPassword(options);
    if(prepared)await activate();
    if(result==="changed"||result==="rosterOnly"||result.startsWith("alt-approved-v2.")||(edit?.mail&&privateSession)) {
      if(closeCalls) {voice.release(); closeAir();}
      for (const other of securityPanels) if(other!==panel) {
        try {other.messageManager.sendAsyncMessage("AltNet:AccountChanged");}catch{}
      }
    }
    return result;
  } finally {
    try{
      await Promise.all([token.kept?.close(),prepared?.close()]);
    }catch(error){securityFailed=true;throw error;}
    finally{
      passwordChange=null;
      finish();
      notifySecurity();
    }
  }
}

// Сеанс Windows принадлежит одному документу панели. URI с ключом видит
// только нативное окно. Сайту нельзя передать адрес, порт или команду.

// One short-lived subprocess per desktop call or local device test. Only
// the authenticated application frame can request it. No arbitrary argv.
let desktopPair=null;
async function stopDesktop(owner=desktopPair){
  if(!owner)return;
  if(desktopPair===owner)desktopPair=null;
  if(owner.stopping)return owner.stopping;
  clearTimeout(owner.timer);
  owner.stopping=(async()=>{
    const proc=await owner.opening.catch(()=>null);
    if(!proc)return;
    const watchdog=setTimeout(()=>void proc.kill(0).catch(()=>{}),1400);
    try{
      try{await proc.stdin.close();}catch{await proc.kill(0).catch(()=>{});}
      await proc.wait();
    }finally{clearTimeout(watchdog);}
  })().catch(error=>{securityFailed=true;notifySecurity();throw error;});
  return owner.stopping;
}
async function desktopCommand(msg,arg){
  const panel=msg.target,inner=msg.data.inner,{op,value}=arg;
  const valid=()=>!securityBusy&&!securityFailed&&!passwordChange&&!privateSession&&
    securityOwner(panel,inner)&&!panel.parentElement.hidden&&!readPolicy()?.panic&&readPolicy()?.profile==="fast";
  if(!valid()||typeof value!=="string"||value.length>4096||
     !["host","join","confirm","poll","text","call","mute","unmute","videoOn","videoOff","end","close","microphone","preview","speaker"].includes(op))throw Error();
  if(!["poll","mute","videoOff","end","close"].includes(op)&&(msg.data.gesture!==true||Services.focus.activeWindow!==panel.ownerDocument.defaultView))throw Error();
  const test=["microphone","speaker","preview"].includes(op);
  if(op==="close"){
    if(desktopPair?.panel===panel&&desktopPair.inner===inner&&desktopPair.test===(value==="test"))await stopDesktop();
    return [];
  }
  if(test||op==="host"||op==="join"){
    if(desktopPair||fastNode||voiceBusy()||(!test&&!hasAccountRecord()))throw Error();
    if(op==="join"&&!/^alt:\/\/air\/v1\/[A-Za-z0-9_-]{400,2400}$/.test(value))throw Error();
    const {Subprocess}=ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
    const dir=Services.dirsvc.get("GreD",Ci.nsIFile).parent;
    const exe=Services.appinfo.OS==="WINNT"?"AltNet.exe":"altnet-setup";
    desktopPair={panel,inner,test,epoch:documentEpoch,chain:Promise.resolve(),count:0,
      opening:Subprocess.call({command:PathUtils.join(dir.path,exe),arguments:["desktop-air"],workdir:dir.path,stderr:"pipe"})};
  }
  const o=desktopPair;
  if(!o||o.panel!==panel||o.inner!==inner||o.count>=4||o.test&&!test&&op!=="poll")throw Error();
  const guard=()=>{if(desktopPair!==o||o.epoch!==documentEpoch||!valid())throw Error();};
  o.count++;
  const request=o.chain.then(async()=>{
    guard();
    clearTimeout(o.timer);
    o.timer=setTimeout(()=>void stopDesktop(o).catch(()=>{}),o.test&&op==="poll"?5000:12000);
    const proc=await o.opening;
    guard();
    await proc.stdin.write(JSON.stringify({op,value})+"\n");
    let line="";
    while(!line.endsWith("\n")){
      const part=await proc.stdout.readString();
      if(!part||line.length+part.length>750000)throw Error();
      line+=part;
    }
    guard();
    const rows=JSON.parse(line);
    if(!Array.isArray(rows)||rows.length>130)throw Error();
    if(rows.some(row=>row.op==="closed"||o.test&&["played","deviceError"].includes(row.op)))await stopDesktop(o);
    return rows;
  });
  o.chain=request.catch(()=>{});
  try{return await request;}catch(error){await stopDesktop(o);throw error;}finally{o.count--;}
}

let fastNode=null;
async function stopFastNode(owner=fastNode){
  if(!owner)return;
  if(fastNode===owner)fastNode=null;
  if(owner.closing)return owner.closing;
  owner.closing=(async()=>{
    if(owner.timer)clearTimeout(owner.timer);
    const proc=await owner.opening.catch(()=>null);
    if(!proc)return;
    try{await proc.kill(0);}catch{}
    await proc.wait();
  })().catch(error=>{securityFailed=true;notifySecurity();throw error;});
  return owner.closing;
}
function fastGuard(o){
  const state=readPolicy();
  if(!o||fastNode!==o||o.closing||!securityOwner(o.panel,o.inner)||securityFailed||securityBusy||
     privateSession||passwordChange||state?.panic||state?.profile!=="fast"||state.revision!==o.revision||
     o.epoch!==documentEpoch)throw Error();
}
async function fastExchange(o,command,car=false){
  if(o.busy)throw Error();
  fastGuard(o);
  o.busy=true;
  const timer=setTimeout(()=>void stopFastNode(o).catch(()=>{}),car?95000:25000);
  try{
    const proc=await o.opening;
    fastGuard(o);
    await proc.stdin.write(command+"\n");
    const header=await proc.stdout.read(4);
    if(header.byteLength!==4)throw Error();
    const length=new DataView(header).getUint32(0);
    if(!car&&length!==1 || length>72*1024*1024)throw Error();
    fastGuard(o);
    if(!car)return true;
    if(!length)return null;
    const bytes=await proc.stdout.read(length);
    if(bytes.byteLength!==length)throw Error();
    fastGuard(o);
    return bytes;
  }catch(error){await stopFastNode(o);throw error;}
  finally{clearTimeout(timer);o.busy=false;}
}
async function windowsMesh(panel,inner,gesture,op,arg){
  const win=panel.ownerDocument.defaultView;
  const valid=()=>!securityBusy&&!securityFailed&&!passwordChange&&!privateSession&&
    securityOwner(panel,inner)&&!readPolicy()?.panic&&readPolicy()?.profile==="fast";
  if(!valid())throw Error();
  if(op==="meshState")return fastNode?.panel===panel&&fastNode.inner===inner&&fastNode.ready===true;
  if(gesture!==true||Services.focus.activeWindow!==win)throw Error();
  if(op==="meshStart"){
    if(fastNode||desktopPair||!hasAccountRecord())throw Error();
    const input={value:""},revision=readPolicy().revision,epoch=documentEpoch;
    if(!Services.prompt.prompt(win,"AltNet · Быстрый профиль",
      "Вставьте подписанное приглашение alt://join/v2/… или адрес доверенного узла Yggdrasil 0.4. Узлы увидят ваш сетевой адрес. Сверьте источник по другому каналу. Приглашение используется только для входа в сеть.\n\ntls://IP:порт?key=64 шестнадцатеричных знака",input,null,{}))return false;
    const peer=input.value.trim();
    if(!valid()||revision!==readPolicy().revision||epoch!==documentEpoch||fastNode||
       (!/^alt:\/\/join\/v2\/[A-Za-z0-9_-]{260,1400}$/.test(peer)&&!/^tls:\/\/(?:[0-9.]{7,15}|\[[0-9a-f:]{2,39}\]):[1-9]\d{0,4}\?key=[a-f0-9]{64}$/.test(peer)))throw Error();
    const {Subprocess}=ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
    const dir=Services.dirsvc.get("GreD",Ci.nsIFile).parent;
    const o={panel,inner,revision,epoch,opening:Subprocess.call({
      command:PathUtils.join(dir.path,"AltNet.exe"),arguments:["fast-session"],workdir:dir.path,stderr:"pipe"})};
    fastNode=o;
    await fastExchange(o,"fast "+peer);
    fastGuard(o);
    o.ready=true;
    const ping=async()=>{
      try{
        fastGuard(o);
        if(!o.busy)await fastExchange(o,"ping");
        fastGuard(o);
        o.timer=setTimeout(ping,20000);
      }catch{await stopFastNode(o);}
    };
    o.timer=setTimeout(ping,20000);
    return true;
  }
  const o=fastNode;
  if(!o||o.panel!==panel||o.inner!==inner)throw Error();
  if(op==="meshStop"){await stopFastNode(o);return false;}
  if(op!=="meshCar"||!o.ready||typeof arg!=="string"||!/^b[a-z2-7]{58}$/.test(arg)||reads>=2)throw Error();
  reads++;
  try{
    const car=await fastExchange(o,arg,true);
    if(!car)throw Error();
    return car;
  }finally{reads--;}
}

function bindSecurity(panel) {
  const mm=panel.messageManager;
  securityPanels.add(panel);
  const command=async msg=>{
    const {inner,id,op,expected,next,gesture}=msg.data??{};
    if(msg.target!==panel||!securityOwner(panel,inner)||!Number.isSafeInteger(id)||id<1)return;
    let reply={id,inner,ok:false};
    try{
      if(op==="read")reply={id,inner,ok:true,value:await securitySnapshot(panel,inner,next)};
      else if(op==="deviceSyncMode" && !securityBusy && !securityFailed && !passwordChange){
        const state=readPolicy();
        if(state && !state.panic)reply={id,inner,ok:true,value:protectedRows(localDatabase())?"confirm":"ordinary"};
      }
      else if(op==="unlock")reply={id,inner,ok:true,value:await changeProtectedAccount(panel,inner,expected,null,null,
        {gesture:gesture===true,password:next})};
      else if(op==="change"&&gesture===true)reply={id,inner,ok:true,value:await changeSecurity(panel,inner,expected,next)};
      else if(op==="password"&&gesture===true)reply={id,inner,ok:true,value:await changeProtectedAccount(panel,inner,expected,next)};
      else if(op==="edit"||op==="mail")reply={id,inner,ok:true,value:await changeProtectedAccount(panel,inner,expected,next?.accountRevision,
        {action:next?.action,gesture:gesture===true,mail:op==="mail"})};
      else if(Services.appinfo.OS==="WINNT" && ["meshState","meshStart","meshStop","meshCar"].includes(op)){
        reply={id,inner,ok:true,value:await windowsMesh(panel,inner,gesture,op,next)};
      }
      else if(op==="desktopAir"){
        reply={id,inner,ok:true,value:await desktopCommand(msg,next)};
      }
      else if(op==="web" && Services.appinfo.OS==="WINNT"){
        reply={id,inner,ok:true,value:torDesk(msg,[next])[0]};
      }
      else if(op==="torCopies" && Services.appinfo.OS==="WINNT"){
        const [value]=await torReplicaSettings(msg,[next]);
        reply={id,inner,ok:true,value};
      }
      else if(op==="contactCar" && Services.appinfo.OS==="WINNT"){
        if(reads>=2 || typeof next!=="string" || !/^b[a-z2-7]{58}$/.test(next))throw Error();
        const owner=privateSession;
        const check=()=>checkReplicaOwner(msg,owner);
        check();
        reads++;
        try{
          let car;
          try{[car]=await torReplicaCommand({op:"local",namespace:owner.replicaScope,cid:next},null,check);}
          catch{check();car=await owner.worker.lookup(next,check);}
          check();
          reply={id,inner,ok:true,value:car};
        }finally{reads--;}
      }
      else if(op==="mailChannel" && !securityBusy && !securityFailed && !passwordChange){
        const active=privateSession,policy=readPolicy();
        if(active?.panel===panel&&active.inner===inner&&active.worker&&policy?.revision===active.revision&&
           policy.profile==="anon"&&!policy.panic){
          active.vault.check();
          const queued=await active.worker.channel(next?.issuer,next?.device,next?.token);
          active.vault.check();
          if(active===privateSession)reply={id,inner,ok:true,value:queued};
        }
      }
      else if(op==="mailStatus" && !securityBusy && !securityFailed && !passwordChange){
        const active=privateSession;
        if(active?.panel===panel && active.inner===inner && active.worker && readPolicy()?.revision===active.revision){
          active.vault.check();
          reply={id,inner,ok:true,value:active.worker.status()};
        }else reply={id,inner,ok:true,value:null};
      }
      else if(op==="lock"){
        closeExternalMail();
        documentEpoch++;
        await Promise.all([cancelPasswordChange(),revokePrivateSession(),stopDesktop(),stopFastNode()]);
        if(securityFailed)throw Error("Блокировка не подтверждена");
        notifySecurity();reply={id,inner,ok:true,value:true};
      }
    }catch{}
    if(securityOwner(panel,inner))mm.sendAsyncMessage("AltNet:SecurityReply",reply);
  };
  const detach=msg=>{
    if(desktopPair?.panel===panel&&(!msg||msg.data?.inner===desktopPair.inner))void stopDesktop().catch(()=>{});
    if(fastNode?.panel===panel && (!msg||msg.data?.inner===fastNode.inner))void stopFastNode().catch(()=>{});
    if(!msg||msg.data?.inner===torDesks.get(panel)?.inner)dropTorDesks(panel);
    if(externalSession?.panel===panel && (!msg || msg.data?.inner===externalSession.inner))closeExternalMail();
    if(passwordChange?.panel===panel && (!msg || (msg.target===panel && msg.data?.inner===passwordChange.inner)))
      void cancelPasswordChange();
    if(msg&&(msg.target!==panel||msg.data?.inner!==privateSession?.inner))return;
    if(privateSession?.panel===panel)void revokePrivateSession().then(notifySecurity,()=>{});
  };
  const crashed=()=>detach();
  const desktopVisibility=new panel.ownerDocument.defaultView.MutationObserver(()=>{
    if(desktopPair?.panel===panel&&(!panel.isConnected||panel.parentElement.hidden))void stopDesktop().catch(()=>{});
  });
  desktopVisibility.observe(panel.parentElement,{attributes:true,attributeFilter:["hidden"]});
  panel.addEventListener("oop-browser-crashed",crashed);
  mm.addMessageListener("AltNet:Security",command);
  mm.addMessageListener("AltNet:SecurityDetach",detach);
  return ()=>{
    desktopVisibility.disconnect();securityPanels.delete(panel);detach();
    panel.removeEventListener("oop-browser-crashed",crashed);
    mm.removeMessageListener("AltNet:Security",command);
    mm.removeMessageListener("AltNet:SecurityDetach",detach);
  };
}
export function selectedProfile() {
  if(securityBusy||securityFailed)throw Error("Профиль закрыт");
  return readPolicy()?.profile??(localOperation("panel", "get", PROFILE_KEY)==="fast"?"fast":"anon");
}
export function confirmedViewerProfile() {
  const state=readPolicy();
  if(securityBusy||securityFailed||!state||state.panic)throw Error("Доступ к сайтам закрыт");
  return state.profile;
}

let frameUsers = 0;
const panels = new WeakSet(), owners = new WeakMap();
const FRAME = "moz-src:///browser/components/abouttor/WorkspaceRecordsFrame.js";
function scope(message) {
  const b = message.target, bc = b?.browsingContext, doc = bc?.currentWindowGlobal;
  if (!doc || bc !== bc.top || doc.innerWindowId !== message.data?.inner || doc.documentPrincipal.isSystemPrincipal ||
      doc.documentPrincipal.originNoSuffix !== "resource://altnet-workspace") return null;
  const uri = doc.documentURI.spec, window = b.ownerDocument.defaultView;
  if (!owners.has(window)) return null;
  if (panels.has(b) && /^resource:\/\/altnet-workspace\/index\.html(?:#section\/[a-z0-9/-]{1,64})?$/.test(uri)) return "panel";
  if (!panels.has(b) && window.gBrowser?.getTabForBrowser(b) &&
      /^resource:\/\/altnet-workspace\/index\.html#altnet-(open|view)\?/.test(uri)) return "viewer";
  return null;
}
const transports = new Set();
function launchVoice(args = []) {
    const { Subprocess } = ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
    const script = PathUtils.join(Services.dirsvc.get("GreD", Ci.nsIFile).path, "altnet-linux", "voice_transport.py");
    return Subprocess.call({command: "/usr/bin/python3", arguments: ["-I", "-B", script, ...args]});
}
const voice = createVoiceSession({setTimeout, clearTimeout, launch: launchVoice});
const airOps = new Set(["airEndpoint","airEnable","airCreate","airAdd","airAccept","airDecline","airLeave","airMute","airPoll","airNoise","airTrackOpen","airTrackPush","airTrackPoll","airTrackStop","airCameraOn","airCameraOff","airVideoFrames","airPresented","airReadMissed","airEntryStatus","airEntryStart","airEntryStop","airLinkCreate","airLinkRedeem","airLinkRoute","airLinkApprove","airLinkCancel","airNetworkInvite","airNetworkJoin","airNetworkDecline","airSkipUpdate","airReputationSend","airReputationNext","airReputationAck","airReputationDiscard","airReputationStatus","airChannelSync","airOwnSyncSend","airOwnSyncNext","airOwnSyncAck","airOwnSyncStatus","airClose"]);
const anonymousOps = new Set(["anonCreate","anonJoin","anonApprove","anonMicOn","anonMicOff","anonPoll","anonLeave"]);
let air;
function voiceBusy(){
  return !!(voice.active || air?.active || air?.speakingSession);
}
// Состояние берём только у нативных транспортов, включая ожидание восстановления.
function updatePriority(){
  const busy=voiceBusy();
  privateSession?.worker?.setVoicePriority?.(busy);
  const target=selectedProfile()==="anon"?privateSession:air;
  if(!target||!!target.lastPriority===busy)return;
  target.lastPriority=busy;
  if(target===air&&air.profile==="fast"&&air.owner&&(!air.active || voice.active)){
    void fastReplica(air,"priority",{busy:!!voice.active}).catch(()=>{});
  }
  notifyDownloadSession(target.panel,target.inner);
}
function closeAir(panel, inner) {
  if (!air || (panel && (air.panel !== panel || (inner !== undefined && air.inner !== inner)))) return;
  const prev=air;
  air=null;
  if(prev.speakingSession)updatePriority();
  clearTimeout(prev.timer);
  if (prev.proc) void prev.proc.kill(1200).catch(()=>{});
}
// Только внутри Gecko. Веб-страницы и даже панель не могут вызвать commit.
async function fastReplica(current,op,params={}){
  if(current!==air || current.profile!=="fast" || !current.owner)throw Error();
  const msg={target:current.panel,data:{inner:current.inner}};
  return airCommand(msg,"airReplica",JSON.stringify({op,...params}),true);
}
async function readFastCopy(current,id,requested,check,select,volume){
  if(!/^[a-f0-9]{32}$/.test(id))throw Error();
  const deadline=Date.now()+105000;
  let bytes,cid,offset=0;
  try{
    while(!bytes || offset<bytes.length){
      check();
      if(Date.now()>=deadline || current.active)throw Error();
      const part=await fastReplica(current,"chunk",{id,offset});
      if(part?.waiting && requested && !offset){
        await new Promise(resolve=>setTimeout(resolve,200));
        continue;
      }
      if(!part?.chunk || !Number.isSafeInteger(part.size) || part.size<=0 || part.size>72*1024*1024 ||
         !/^b[a-z2-7]{58}$/.test(part.cid) || (requested && requested!==part.cid))throw Error();
      if(!bytes){cid=part.cid;bytes=new Uint8Array(part.size);}
      if(cid!==part.cid || bytes.length!==part.size)throw Error();
      const data=new Uint8Array(ChromeUtils.base64URLDecode(part.chunk,{padding:"reject"}));
      if(!data.length || data.length>bytes.length-offset)throw Error();
      bytes.set(data,offset);
      offset+=data.length;
    }
    check();
    const {verifySitePackage,verifySiteSlice}=ChromeUtils.importESModule("moz-src:///browser/components/abouttor/PasswordRotation.sys.mjs");
    if(volume)await filmTools().volumeBlocks(bytes,cid,select);
    else if(requested && select)await verifySiteSlice(bytes,cid,Array.isArray(select)?select:undefined);
    else await verifySitePackage(bytes,cid);
    check();
    if(!requested && !(await fastReplica(current,"commit",{id,cid}))?.stored)throw Error();
    return bytes.buffer;
  }finally{
    await fastReplica(current,"drop",{id}).catch(()=>{});
  }
}

async function airCommand(msg, op, raw, internal=false) {
  const panel=msg.target, inner=msg.data.inner;
  const anonymous=anonymousOps.has(op);
  const profile=anonymous?"anon":"fast";
  if (!voiceReady(msg,profile) || (!anonymous && (!hasAccountRecord() || (!airOps.has(op) && !(internal && op==="airReplica")))) ||
      typeof raw!=="string" || raw.length>(anonymous?5000:380000)) throw new Error();
  if (air && (air.panel!==panel || air.inner!==inner || air.profile!==profile)) throw new Error();
  if (op==="airClose") { closeAir(panel,inner); return null; }
  if (op==="anonLeave" && !air) return null;
  if (!air) {
    if (!["airEndpoint","anonCreate","anonJoin"].includes(op)) throw new Error();
    air={panel,inner,profile,tail:Promise.resolve(),queued:0,active:false};
  }
  const current=air;
  if (current.queued>=4) throw new Error();
  if ((["airCreate","airAccept","airAdd"].includes(op) && voice.active) || (op==="airCreate" && current.active)) throw new Error();
  const starting=op==="airCreate" || op==="airAccept";
  const previousActive=current.active;
  if (starting) current.active=true;
  current.queued++;
  clearTimeout(current.timer);
  current.timer=setTimeout(()=>{if(current===air)closeAir();},15000);
  const work=current.tail.then(async()=>{
    if (current!==air || !voiceReady(msg,profile)) throw new Error();
    if (!current.proc) {
      const proc=await launchVoice([anonymous?"--anonymous-air":"--contact-air"]);
      if (current!==air) { await proc.kill(); throw new Error(); }
      current.proc=proc;
    }
    await current.proc.stdin.write(JSON.stringify({op,arg:JSON.parse(raw)})+"\n");
    let line="";
    while (!line.endsWith("\n")) {
      const part=await current.proc.stdout.readString();
      if (!part || line.length+part.length>600000) throw new Error();
      line+=part;
    }
    if (current!==air || !voiceReady(msg,profile)) throw new Error();
    const result=JSON.parse(line);
    if ("error" in result) {
      if (starting) current.active=previousActive;
      return {airError:result.error};
    }
    if (result.value && Object.hasOwn(result.value,"room")) current.active=!!(result.value.room||result.value.liveActive);
    if(anonymous)current.speakingSession=op!=="anonLeave"&&
      ["accepted","connecting","ringing","connected","reconnecting"].includes(result.value?.phase);
    if(op==="airEnable"){
      const owner=JSON.parse(raw).me?.id;
      if(current.owner!==owner)downloadSessions.delete(current);
      current.owner=/^[a-f0-9]{64}$/.test(owner)?owner:null;
      if(current.owner&&!downloadSessions.has(current))notifyDownloadSession(panel,inner);
      current.stats=null;
    }
    if(op==="airPoll" && result.value?.replicas && current.owner){
      const {pending,...stats}=result.value.replicas;
      const prior=current.stats;
      current.stats=stats;
      if(["stored","copies","published","target","relief","indirect","speedChoices"].some(k=>stats[k]!==prior?.[k]))
        notifyCopies(panel,inner);
      delete result.value.replicas;
      if(pending && !current.active && !current.mirroring){
        current.mirroring=true;
        const check=()=>{if(current!==air || !voiceReady(msg) || current.active)throw Error();};
        void readFastCopy(current,pending,null,check).catch(()=>{}).finally(()=>{current.mirroring=false;});
      }
    }
    return result.value;
  });
  current.tail=work.catch(()=>{ if(current===air)closeAir(); });
  try {return await work;} finally {
    current.queued--;
    if (op==="anonLeave" && current===air) closeAir(panel,inner);
  }
}

let readingVoicePins;
async function readVoicePins() {
  const proc = await launchVoice(["--identity"]);
  const timer = setTimeout(() => proc.kill(), 3500);
  try {
    await proc.stdin.close();
    let data = "", chunk;
    while ((chunk = await proc.stdout.readString())) {
      data += chunk;
      if (data.length > 256) throw new Error();
    }
    if ((await proc.wait()).exitCode !== 0) throw new Error();
    const {localCert,peerCert} = JSON.parse(data);
    if (![localCert,peerCert].every(s => typeof s === "string" && /^[a-f0-9]{64}$/.test(s)) || localCert === peerCert) throw new Error();
    return {localCert,peerCert};
  } finally { clearTimeout(timer); await proc.kill(); }
}
function voiceAccess(msg) {
  return Services.appinfo.OS === "Linux" && scope(msg) === "panel" &&
    owners.get(msg.target.ownerDocument.defaultView) === msg.target;
}
function voiceReady(msg,profile="fast") {
  return voiceAccess(msg) && msg.target.isConnected && !msg.target.parentElement.hidden &&
    selectedProfile() === profile && localOperation("panel", "get", "altnet.panic.v1") !== "1";
}
async function listenVoice(msg) {
  if (!voiceAccess(msg)) return;
  const { inner, id, op, muted, gesture } = msg.data;
  if (!Number.isSafeInteger(id) || id < 1) return;
  const panel = msg.target;
  let reply = { inner, id, ok: false };
  try {
    // Gesture is attested by our frame script; web callers cannot set it or send this IPC.
    if ((["anonCreate","anonJoin","anonApprove","anonMicOn","join","dial","listen","accept","airCreate","airAdd","airAccept","airUnmute","airTrackOpen","airCameraOn","airEntryStart","airEntryStop","airLinkCreate","airLinkRedeem","airLinkRoute","airLinkApprove","airLinkCancel","airNetworkInvite","airNetworkJoin","airNetworkDecline","airReputationSend"].includes(op) || (op === "mute" && muted === false)) &&
        (gesture !== true || Services.focus.activeWindow !== panel.ownerDocument.defaultView)) throw new Error();
    let state;
    if (airOps.has(op) || anonymousOps.has(op) || op==="airUnmute") {
      const raw=op==="airUnmute" ? '{"muted":false}' : op==="airMute" ? '{"muted":true}' : msg.data.details?.json;
      state=await airCommand(msg,op==="airUnmute"?"airMute":op,raw);
    } else if (op === "identity") {
      if (!voiceReady(msg)) throw new Error();
      readingVoicePins ??= readVoicePins().finally(() => { readingVoicePins = null; });
      state = await readingVoicePins;
    } else {
      if (air?.active && ["join","dial","listen"].includes(op)) throw new Error();
      if (["join","dial","listen"].includes(op) && hasAccountRecord() !== (op !== "join")) throw new Error();
      state = await voice.command(panel, inner, () => voiceReady(msg), op, muted, msg.data.details);
    }
    reply = { inner, id, ok: true, value: state };
  } catch { /* closed document, blocked privacy profile, or invalid command */ }
  updatePriority();
  if (voiceAccess(msg)) panel.messageManager?.sendAsyncMessage("AltNet:VoiceReply", reply);
}
function detachVoice(msg) {
  if (panels.has(msg.target) && Number.isSafeInteger(msg.data?.inner)) {voice.release(msg.target, msg.data.inner); closeAir(msg.target,msg.data.inner);}
}
function pausePublication(enabled) {
  const dir = Services.dirsvc.get("Home", Ci.nsIFile).clone();
  for (const part of [".local","share","altnet","published-car"]) dir.append(part);
  if (!dir.exists()) return;
  if (!dir.isDirectory() || dir.isSymlink()) throw Error("Недоступен каталог публикации");
  const paused = dir.clone(); paused.append("paused");
  if (enabled) {
    if (!paused.exists()) paused.create(Ci.nsIFile.NORMAL_FILE_TYPE, 0o600);
    const current = dir.clone(); current.append("current");
    if (current.exists()) current.remove(false);
  } else if (paused.exists()) paused.remove(false);
}
const listenLocal = msg => {
  try {
    const role = scope(msg);
    if (!role) throw new Error();
    const {op,key,value} = msg.data;
    if(role==="panel"&&(key===PROFILE_KEY||key===PANIC_KEY)&&op!=="get"&&securityPanels.size)throw Error("Недоступно");
    if (role === "panel" && (op === "remove" && key === "altnet.profile.v1" ||
        op === "set" && (key === "altnet.profile.v1" && value !== selectedProfile() || key === "altnet.panic.v1" && value === "1"))) {
      voice.release(); closeAir();
    }
    if (role === "panel" && op === "set") {
      if (key === "altnet.panic.v1" && value === "1" || key === "altnet.profile.v1" && value !== selectedProfile()) {
        for (const proc of transports) void proc.kill();
      }
      if (key === "altnet.panic.v1") pausePublication(value === "1");
    }
    return { ok:true, value:localOperation(role,op,key,value) };
  } catch { return {ok:false}; }
};
// Операции с добровольными копиями разрешены только владельцу открытой
// панели. CID, файл или путь из содержимого сайта здесь не принимаются.
function checkReplicaOwner(msg,owner){
  const windows=Services.appinfo.OS==="WINNT";
  if(!owner?.replicaScope || owner!==privateSession || owner.panel!==msg.target ||
     owner.inner!==msg.data.inner || !mailOwner(owner.panel) || securityBusy || securityFailed || passwordChange ||
     !securityOwner(owner.panel,owner.inner) || selectedProfile()!=="anon" || readPolicy()?.panic ||
     (!windows && (scope(msg)!=="panel" || localOperation("panel","get","altnet.panic.v1")==="1")))throw Error();
  owner.vault.check();
}
async function torReplicaSettings(msg,changes){
  const owner=privateSession,win=msg.target.ownerDocument.defaultView;
  const check=()=>checkReplicaOwner(msg,owner);
  check();
  if(!Array.isArray(changes)||changes.length!==1)throw Error();
  const {op,key,value}=changes[0];
  if(!["status","configure","pin","unpin"].includes(op) ||
     (op!=="status" && (!msg.data.gesture || Services.focus.activeWindow!==win)))throw Error();
  const command={op,namespace:owner.replicaScope};
  let car;
  if(op==="configure"){
    if(![value?.quota,value?.reserve].every(n=>Number.isSafeInteger(n)&&n>=0&&n<=8388608))throw Error();
    command.quota=value.quota;
    command.reserve=value.reserve;
    for(const flag of ["automatic","distribute","striped","repair","balance","extend","assist","accept"]){
      if(value[flag]!==undefined){
        if(typeof value[flag]!=="boolean")throw Error();
        command[flag]=value[flag];
      }
    }
  }else if(op==="pin" || op==="unpin"){
    if(typeof key!=="string" || !/^b[a-z2-7]{58}$/.test(key) || value!==undefined)throw Error();
    command.cid=key;
    if(op==="pin"){
      // Панель заново собирает проверенный CAR, не подменяем его исходным
      // кэшем. На Linux сохраняем требование наличия этого CID в профиле.
      car=changes[0].archive;
      if(Services.appinfo.OS!=="WINNT"){
        const [saved]=await workspaceRecordBatch(win,"altnet-ipfs-site-cache",[{op:"read",key:"profile:anon:"+key}]);
        const size=Object.getOwnPropertyDescriptor(ArrayBuffer.prototype,"byteLength").get;
        if(!saved||!size.call(saved)||size.call(saved)>72*1024*1024||size.call(car)!==size.call(saved))throw Error();
        const original=new Uint8Array(saved),approved=new Uint8Array(car);
        for(let i=0;i<original.length;i++)if(original[i]!==approved[i])throw Error();
      }
      check();
      // IndexedDB возвращает буфер из окна браузера. Проверяем его тип
      // встроенным геттером без привязки к конструктору текущего модуля.
      const length=Object.getOwnPropertyDescriptor(ArrayBuffer.prototype,"byteLength").get.call(car);
      if(!length || length>72*1024*1024)throw Error();
      car=new Uint8Array(car).slice().buffer;
    }
  }
  const [status]=await torReplicaCommand(command,car,check);
  if(!status.automatic)owner.worker?.cancelStandby();
  if(!status.repair)owner.worker?.cancelRepair();
  status.transfers=owner.worker?.transfers();
  status.standby=status.automatic?owner.worker?.standbyCount()??0:0;
  const publication=status.publication;
  if(publication){
    const summary=await owner.worker?.copyHealth(publication.cid);
    check();
    status.health=summary??null;
    status.custodians=summary?(publication.striped?summary.groups.filter(Boolean).length:summary.full):null;
  }
  // Разрешено проверить только уже сохранённую локально копию. Запрос
  // не инициирует трафик и не возвращает идентификаторы контактов.
  if(op==="status" && key && status.items.some(item=>item.cid===key)){
    status.inspected={cid:key,health:await owner.worker?.copyHealth(key,false)??null};
    check();
  }
  return [status];
}
async function torReplicaCommand(command,car,check){
  check();
  const {Subprocess}=ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
  const script=PathUtils.join(Services.dirsvc.get("GreD",Ci.nsIFile).path,"altnet-linux","network_store.py");
  const film=command.op.startsWith("film-");
  const reading=command.op==="local" || command.op==="film-read";
  const mode=film?"film":reading?"tor-read":"tor";
  const proc=Services.appinfo.OS==="WINNT"?await windowsMailProcess(mode,Subprocess):
    await Subprocess.call({command:"/usr/bin/python3",arguments:["-I","-B",script,mode]});
  transports.add(proc);
  const timer=setTimeout(()=>proc.kill(),film?118000:24000);
  try{
    check();
    await proc.stdin.write(JSON.stringify(command)+"\n");
    if(car && command.op==="mirror"){
      // Subprocess отсоединяет записанный буфер. Сохраняем проверенный
      // оригинал для локального повтора, копируя за раз не более 1 МиБ.
      for(let pos=0;pos<car.byteLength;pos+=1048576){
        check();
        await proc.stdin.write(car.slice(pos,pos+1048576));
      }
    }else if(car){check();await proc.stdin.write(car);}
    check();
    await proc.stdin.close();
    if(reading){
      const chunks=[];
      let total=0;
      while(true){
        const part=await proc.stdout.read();
        if(!part.byteLength)break;
        check();
        total+=part.byteLength;
        if(total>72*1024*1024)throw Error();
        chunks.push(new Uint8Array(part));
      }
      if((await proc.wait()).exitCode!==0 || !total)throw Error();
      check();
      const bytes=new Uint8Array(total);
      let offset=0;
      for(const chunk of chunks){bytes.set(chunk,offset);offset+=chunk.length;}
      return [bytes.buffer];
    }
    let result="",part;
    while((part=await proc.stdout.readString())){result+=part;if(result.length>32768)throw Error();}
    const {exitCode}=await proc.wait();
    if(exitCode!==0)throw Object.assign(Error(),{retryMirror:command.op==="mirror" && exitCode===75});
    check();
    return [JSON.parse(result)];
  }finally{clearTimeout(timer);transports.delete(proc);await proc.kill();}
}

async function replicaSettings(msg, changes, mediaCheck) {
  if (owners.get(msg.target.ownerDocument.defaultView)!==msg.target) throw new Error();
  if (scope(msg)!=="panel" || Services.appinfo.OS!=="Linux" || selectedProfile()!=="fast" ||
      localOperation("panel","get","altnet.panic.v1")==="1" || !Array.isArray(changes) || changes.length!==1) throw new Error();
  const {op,key,value}=changes[0];
  if(!["status","configure","pin","unpin","contacts"].includes(op) || (op!=="status" && !(op==="pin" && mediaCheck) &&
      (!msg.data.gesture || Services.focus.activeWindow!==msg.target.ownerDocument.defaultView))) throw new Error();
  const session=air?.profile==="fast" && air.panel===msg.target && air.inner===msg.data.inner && air.owner?air:null;
  const args=session?["--account",op]:[op];
  if(op==="contacts"){
    if(!session || typeof value?.automatic!=="boolean" || typeof value?.distribute!=="boolean")throw Error();
    if(value.automatic)args.push("--automatic");
    if(value.distribute)args.push("--distribute");
    for(const key of ["extend","assist","accept"]){
      if(value[key]!==undefined && typeof value[key]!=="boolean")throw Error();
      if(value[key]===true)args.push("--"+key);
    }
  }else if(op==="configure"){
    if(typeof value?.directory!=="string" || !value.directory.startsWith("/") || value.directory.length>4096 ||
        ![value.quota,value.reserve].every(n=>Number.isSafeInteger(n)&&n>=0&&n<=8388608)) throw new Error();
    args.push(value.directory,"--quota-gib",String(value.quota),"--reserve-gib",String(value.reserve));
  } else if(op==="pin" || op==="unpin"){
    if(!/^b[a-z2-7]{58}$/.test(key) || (op==="pin" && (!(value instanceof ArrayBuffer)||!value.byteLength||value.byteLength>72*1024*1024))) throw new Error();
    args.push(key);
  }
  const {Subprocess}=ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
  const script=PathUtils.join(Services.dirsvc.get("GreD",Ci.nsIFile).path,"altnet-linux","network_store.py");
  const proc=await Subprocess.call({command:"/usr/bin/python3",arguments:["-I","-B",script,...args]});
  const timer=setTimeout(()=>proc.kill(),24000);
  try {
    if(session){
      if(session!==air || !voiceReady(msg))throw Error();
      await proc.stdin.write(session.owner+"\n");
    }
    mediaCheck?.();
    if(op==="pin") await proc.stdin.write(value);
    await proc.stdin.close();
    let result="",chunk;
    while((chunk=await proc.stdout.readString())){result+=chunk;if(result.length>24576)throw new Error();}
    if((await proc.wait()).exitCode!==0 || scope(msg)!=="panel" || selectedProfile()!=="fast") throw new Error();
    if(session && (session!==air || !voiceReady(msg)))throw Error();
    if(session && op!=="status")await fastReplica(session,"refresh").catch(()=>{});
    return [{...JSON.parse(result),stats:session?.stats}];
  } finally {clearTimeout(timer);await proc.kill();}
}

async function bridgeSettings(msg, changes) {
  if (owners.get(msg.target.ownerDocument.defaultView)!==msg.target) throw new Error();
  if (Services.appinfo.OS!=="Linux" || scope(msg)!=="panel" || !Array.isArray(changes) || changes.length!==1) throw new Error();
  let {op,value}=changes[0];
  if (!["status","enable","disable","refresh","switch","manual","exchange","pause","resume","import"].includes(op)) throw new Error();
  if (op!=="status" && op!=="pause" && localOperation("panel","get","altnet.panic.v1")==="1") throw new Error();
  if (["enable","disable","switch","manual","exchange","refresh","import"].includes(op) &&
      (!msg.data.gesture || Services.focus.activeWindow!==msg.target.ownerDocument.defaultView)) throw new Error();
  if (op==="exchange" && (!["off","receive","both"].includes(value) || (value!=="off" && selectedProfile()!=="fast"))) throw new Error();
  if (op==="manual" && (typeof value!=="string" || value.length>16384)) throw new Error();
  if (op==="import") {
    if (value != null) throw new Error();
    const win=msg.target.ownerDocument.defaultView;
    const profile=selectedProfile();
    const started=Date.now();
    const picker=Cc["@mozilla.org/filepicker;1"].createInstance(Ci.nsIFilePicker);
    picker.init(win.browsingContext,"Выберите архив Tor Expert Bundle",Ci.nsIFilePicker.modeOpen);
    picker.appendFilter("Архив Tor Project","*.tar.gz");
    const result=await new Promise(resolve=>picker.open(resolve));
    if (owners.get(win)!==msg.target || scope(msg)!=="panel" || selectedProfile()!==profile ||
        localOperation("panel","get","altnet.panic.v1")==="1" || Date.now()-started>480000) throw new Error();
    if (result===Ci.nsIFilePicker.returnCancel) {
      op="status";
    } else {
      const archive=picker.file.path;
      if (!archive.endsWith(".tar.gz")) throw new Error();
      value=[archive,archive+".asc"];
    }
  }
  const {Subprocess}=ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
  const script=PathUtils.join(Services.dirsvc.get("GreD",Ci.nsIFile).path,"altnet-linux","bridge_runtime.py");
  const proc=await Subprocess.call({command:"/usr/bin/python3",arguments:["-I","-B",script,op]});
  const timer=setTimeout(()=>proc.kill(),op==="import"?125000:20000);
  try {
    if (["manual","exchange","import"].includes(op)) await proc.stdin.write(JSON.stringify(value));
    await proc.stdin.close();
    let result="", chunk;
    while ((chunk=await proc.stdout.readString())) { result+=chunk; if(result.length>8192) throw new Error(); }
    if ((await proc.wait()).exitCode!==0 || scope(msg)!=="panel") throw new Error();
    const status=JSON.parse(result);
    if (op==="import") status.importedFile=true;
    return [status];
  } finally {clearTimeout(timer);await proc.kill();}
}

async function publication(msg, changes) {
  if (scope(msg) !== "panel" || Services.appinfo.OS !== "Linux" || !Array.isArray(changes) || changes.length !== 1) throw new Error();
  const {op, key, value} = changes[0];
  if (op === "mesh-configured") return [await IOUtils.exists("/etc/altnet-browser/mesh.json")];
  if (!["status","stop","start","route-status"].includes(op)) throw new Error();
  const args = ["share",op];
  if (op === "start") {
    if (localOperation("panel","get","altnet.panic.v1") === "1") throw new Error("Паника включена");
    if (!/^b[a-z2-7]{58}$/.test(key) || !["both","tor"].includes(value?.mode) ||
        !(value.car instanceof ArrayBuffer) || !value.car.byteLength || value.car.byteLength > 72*1024*1024) throw new Error();
    args.push(key,value.mode);
  }
  const { Subprocess } = ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
  const script = PathUtils.join(Services.dirsvc.get("GreD",Ci.nsIFile).path,"altnet-linux","site_transport.py");
  const proc = await Subprocess.call({command:"/usr/bin/python3", arguments:["-I","-B",script,...args]});
  const timer = setTimeout(()=>proc.kill(),20000);
  try {
    if (op === "start") await proc.stdin.write(value.car);
    await proc.stdin.close();
    let text = "";
    for (;;) {
      const chunk = await proc.stdout.readString();
      if (!chunk) break;
      text += chunk;
      if (text.length > 2048) throw new Error();
    }
    if ((await proc.wait()).exitCode !== 0) throw new Error();
    return [JSON.parse(text)];
  } finally { clearTimeout(timer); await proc.kill(); }
}

// Разрешение только на тома проверенного индекса, в пределах одной разблокированной
// сессии. Отдельная команда не даёт прав на изменение квоты или удаление копий.
const filmPlans=new WeakMap();
const downloadSessions=new WeakMap();
let downloadSessionId=0;
// После изменения контактов процесс транспорта может смениться без смены
// профиля. Уведомление только запрашивает перечитывание, без прав на запись.
function notifyDownloadSession(panel,inner){
  try{panel.messageManager?.sendAsyncMessage("AltNet:DownloadsReady",{inner});}catch{}
}
function filmTools(){
  return ChromeUtils.importESModule("moz-src:///browser/components/abouttor/PasswordRotation.sys.mjs");
}
// Один локальный процесс на разблокированный сеанс. Страницы и просмотрщик
// не получают этот канал. Из интерфейса не принимаем пути или аргументы FFmpeg.
let movieJob=null;
const movieBlock=2*1024*1024;
function stopMovie(job){
  if(!job || job!==movieJob)return;
  movieJob=null;
  clearTimeout(job.watch);
  if(job.proc){
    transports.delete(job.proc);
    void job.proc.kill().catch(()=>{});
  }
}

async function movieReply(proc,binary){
  const prefix=new Uint8Array(5);
  let length=0,bytes,offset=0;
  while(true){
    const chunk=new Uint8Array(await proc.stdout.read());
    if(!chunk.length)throw Error();
    const take=Math.min(5-length,chunk.length);
    prefix.set(chunk.subarray(0,take),length);
    length+=take;
    if(length<5)continue;
    if(!bytes){
      const size=new DataView(prefix.buffer).getUint32(1);
      if(!size || prefix[0]>1 || (prefix[0]&&!binary) || size>(prefix[0]?movieBlock:2048))throw Error();
      bytes=new Uint8Array(size);
    }
    bytes.set(chunk.subarray(take),offset);
    offset+=chunk.length-take;
    if(offset===bytes.length){
      if(prefix[0])return bytes.buffer;
      const reply=JSON.parse(new TextDecoder().decode(bytes));
      if(binary && !reply.error)throw Error();
      return reply;
    }
  }
}

// The page never supplies a path, command, MIME result or scanner option.
const documentTypes=new Set(["png","pdf","txt","docx","xlsx","pptx","odt","ods","odp","zip"]);
let checkingDocument=false, documentEpoch=0;
// Большие записи в один вызов Subprocess могут занять десятки секунд.
// Отсоединяется только текущий буфер. Между блоками снова проверяем сеанс.
async function writeTransferInput(proc,buffer,check){
  const step=512*1024;
  if(buffer.byteLength<=step){check();await proc.stdin.write(buffer);return;}
  for(let offset=0;offset<buffer.byteLength;offset+=step){
    check();
    await proc.stdin.write(buffer.slice(offset,offset+step));
  }
}

// Запись доступна только активной внутренней панели. Нет глобального
// разрешения браузеру и нет входных параметров выбора устройств или файлов.
let recording=null;
async function messageCapture(msg,changes){
  const panel=msg.target,inner=msg.data.inner,win=panel.ownerDocument.defaultView;
  if(Services.appinfo.OS!=="Linux"||!Array.isArray(changes)||changes.length!==1)throw Error();
  const {op,key,value}=changes[0];
  if(!["voice","circle"].includes(key)||!["fast","anon"].includes(value)||
     key==="circle"&&value!=="fast")throw Error();
  if(op!=="start"){
    const job=recording;
    if(!job||panel!==job.panel||job.inner!==inner||job.kind!==key||job.profile!==value)throw Error();
    if(op==="cancel"){job.close();return [true];}
    job.check();
    if(op==="stop"&&job.proc&&!job.stopped){
      job.stopped=true;
      await job.proc.stdin.write(new TextEncoder().encode("q").buffer);
      return [true];
    }
    if(op!=="read"||job.reading||!job.proc)throw Error();
    job.reading=true;
    try{
      const data=[];
      let size=0;
      for(;;){
        const chunk=await job.proc.stdout.read();
        job.check();
        if(!chunk.byteLength)break;
        size+=chunk.byteLength;
        if(size>10*1024*1024)throw Error();
        data.push(chunk);
      }
      const result=await job.proc.wait();
      job.check();
      if(result.exitCode!==0||!size)throw Error();
      const bytes=new Uint8Array(size);
      let offset=0;
      for(const chunk of data){bytes.set(new Uint8Array(chunk),offset);offset+=chunk.byteLength;}
      return [bytes.buffer];
    }finally{job.close();}
  }
  if(recording||msg.data.gesture!==true||Services.focus.activeWindow!==win)throw Error();
  const epoch=securityEpoch,generation=documentEpoch,session=privateSession;
  const job={panel,inner,kind:key,profile:value,check(){
    if(recording!==job||securityEpoch!==epoch||documentEpoch!==generation||securityBusy||securityFailed||
       passwordChange||session!==privateSession||!voiceReady(msg,value)||!hasAccountRecord()||
       !securityOwner(panel,inner)||scope(msg)!=="panel"||readPolicy()?.panic||
       Services.focus.activeWindow!==win||Date.now()>job.until)throw Error();
    if(value==="anon"){
      if(session)checkReplicaOwner(msg,session);
      else if(protectedRows(localDatabase()))throw Error();
    }
  },close(){
    if(recording===job)recording=null;
    if(job.timer)clearTimeout(job.timer);
    if(job.proc){transports.delete(job.proc);void job.proc.kill();}
  }};
  recording=job;
  job.until=Date.now()+65000;
  try{
    job.check();
    const text=key==="circle"?"Включить камеру и микрофон для кружочка?":"Включить микрофон для голосового сообщения?";
    if(!Services.prompt.confirm(win,"AltNet · Запись",text+"\nДо 60 секунд. Перед отправкой вы сможете проверить запись.")){
      job.close();return [false];
    }
    job.check();
    const {Subprocess}=ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
    const path=PathUtils.join(Services.dirsvc.get("GreD",Ci.nsIFile).path,"altnet-linux","document_cdr.py");
    job.proc=await Subprocess.call({command:"/usr/bin/python3",arguments:["-IB",path,"--capture",key]});
    job.until=Date.now()+67000;
    job.check();
    transports.add(job.proc);
    function watch(){
      try{job.check();job.timer=setTimeout(watch,250);}
      catch{job.close();}
    }
    watch();
    return [true];
  }catch{job.close();throw Error();}
}

async function documentCdr(msg,changes){
  const large=changes?.[0]?.op==="sanitize-transfer";
  const limit=(large?64:10)*1024*1024;
  if(Services.appinfo.OS!=="Linux" || checkingDocument || !Array.isArray(changes) || changes.length!==1)throw Error();
  const {op,key,value}=changes[0];
  // Типы диалогов не расширяют список разрешённых вложений внешней почты.
  const media=!large&&["voice","circle","gif","animated","transcribe","music-source","music-cut"].includes(key);
  if((!large && op!=="sanitize") || (!documentTypes.has(key)&&!media) || !(value instanceof ArrayBuffer) ||
     !value.byteLength || value.byteLength>limit)throw Error();
  const panel=msg.target,inner=msg.data.inner,profile=selectedProfile(),epoch=securityEpoch;
  if(key==="circle"&&profile!=="fast")throw Error();
  // A local account need not have provisioned Tor keys or started the voice transport.
  // Never downgrade an existing protected account to the ordinary local path.
  const owner=profile==="anon"?privateSession:null, generation=documentEpoch;
  const expires=Date.now()+230000;
  function check(){
    if(documentEpoch!==generation || securityEpoch!==epoch || securityFailed || securityBusy || passwordChange ||
       !securityOwner(panel,inner) || !voiceReady(msg,profile) || Date.now()>expires ||
       !hasAccountRecord() || readPolicy()?.panic)throw Error();
    if(profile==="anon"){
      if(owner)checkReplicaOwner(msg,owner);
      else if(privateSession || protectedRows(localDatabase()))throw Error();
    }else if(profile!=="fast")throw Error();
  }
  check();
  checkingDocument=true;
  let proc,timer;
  try{
    const {Subprocess}=ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
    const path=PathUtils.join(Services.dirsvc.get("GreD",Ci.nsIFile).path,"altnet-linux","document_cdr.py");
    proc=await Subprocess.call({command:"/usr/bin/python3",arguments:["-IB",path,...(large?["--transfer"]:[]),key]});
    transports.add(proc);
    check();
    const watch=()=>{
      try{check();timer=setTimeout(watch,500);}
      catch{void proc.kill();}
    };
    watch();
    await writeTransferInput(proc,value,check);
    await proc.stdin.close();
    const parts=[];
    let size=0;
    while(true){
      const part=await proc.stdout.read();
      if(!part.byteLength)break;
      size+=part.byteLength;
      if(size>limit)throw Error();
      parts.push(new Uint8Array(part));
    }
    const {exitCode}=await proc.wait();
    check();
    if(exitCode===10)return ["blocked"];
    if(exitCode!==0 || !size)return ["unavailable"];
    const bytes=new Uint8Array(size);
    let offset=0;
    for(const part of parts){bytes.set(part,offset);offset+=part.length;}
    return [bytes.buffer];
  }finally{
    checkingDocument=false;
    if(timer)clearTimeout(timer);
    if(proc){transports.delete(proc);await proc.kill();}
  }
}

// Только доверенная панель. Пространство хранения и маршрут определяет
// открытый нативный профиль, а не поля полученного файла.
let fileFlow;
function stopFileFlow(job){
  if(!job||fileFlow!==job)return;
  fileFlow=null;
  clearTimeout(job.watch);
  if(job.proc){
    transports.delete(job.proc);
    void job.proc.kill().catch(()=>{});
  }
}
async function advanceFileFlow(session,owner,check,value){
  const {phase,id,bytes,kind,size,receive,cid}=value;
  if(!/^[a-f0-9]{64}$/.test(id))throw Error();
  let job=fileFlow;
  if(phase==="open"){
    if(job||!(receive?["txt","webm","film"]:["txt","mp4","webm","mkv","avi","mp3","flac","m4a","wav","ogg","opus","aac","clip"]).includes(kind)||
      (kind==="clip"&&size!==1)||typeof receive!=="boolean"||
      !Number.isSafeInteger(size)||size<=0||size>3*1024**3||
      (receive&&!/^cidv1-sha256-[a-f0-9]{64}$/.test(cid)))throw Error();
    job=fileFlow={id,session,owner,until:Date.now()+135000};
  }
  if(!job||job.session!==session||job.owner!==owner||job.id!==id)throw Error();
  if(phase==="close"){stopFileFlow(job);return [true];}
  if(job.busy)throw Error();
  job.busy=true;
  const guard=()=>{
    check();
    if(job!==fileFlow||job.until<Date.now())throw Error();
  };
  try{
    guard();
    if(phase==="open"){
      const {Subprocess}=ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
      const path=PathUtils.join(Services.dirsvc.get("GreD",Ci.nsIFile).path,"altnet-linux","document_cdr.py");
      job.proc=await Subprocess.call({command:"/usr/bin/python3",arguments:["-IB",path,"--stream"]});
      if(job!==fileFlow){await job.proc.kill();throw Error();}
      transports.add(job.proc);
      const watch=()=>{
        try{guard();job.watch=setTimeout(watch,1000);}
        catch{stopFileFlow(job);}
      };
      watch();
      guard();
      await job.proc.stdin.write(JSON.stringify({kind,size,receive,cid:receive?cid:undefined,
        vod:!receive&&value.vod===true&&kind!=="txt"&&kind!=="clip"})+"\n");
    }else if(phase==="write"){
      if(!(bytes instanceof ArrayBuffer)||bytes.byteLength<1||bytes.byteLength>1572864)throw Error();
      await job.proc.stdin.write(JSON.stringify({n:bytes.byteLength})+"\n");
      await writeTransferInput(job.proc,bytes,guard);
    }else{
      if(!["read","save","poll"].includes(phase))throw Error();
      await job.proc.stdin.write(JSON.stringify(phase==="poll"&&value.text===true?{phase,text:true}:{phase})+"\n");
    }
    const result=await movieReply(job.proc,phase==="read");
    guard();
    if(result?.error)throw Error();
    job.until=Date.now()+135000;
    if(phase==="save")stopFileFlow(job);
    return [result];
  }catch(e){stopFileFlow(job);throw e;}
  finally{job.busy=false;}
}

let namesBusy=false;
async function nameRegistryCommand(msg,changes){
  if(Services.appinfo.OS!=="Linux"||!Array.isArray(changes)||changes.length!==1)throw Error();
  const {op,key:profile,value=null}=changes[0];
  const panel=msg.target,inner=msg.data.inner,epoch=securityEpoch,generation=documentEpoch;
  if(!["status","registry"].includes(op)||!["fast","anon"].includes(profile))throw Error();
  const online=op==="registry",session=profile==="anon"?privateSession:air;
  if(online&&(namesBusy||!value||!/^([a-z][a-z0-9_-]{2,31})$/.test(value.name)||
     !/^[a-f0-9]{64}$/.test(value.root)||!(value.ticket===null||typeof value.ticket==="string"&&value.ticket.length<=1600)))throw Error();
  function check(){
    if(scope(msg)!=="panel"||!mailOwner(panel)||!securityOwner(panel,inner)||epoch!==securityEpoch||
       generation!==documentEpoch||selectedProfile()!==profile||securityFailed)throw Error();
    if(!online)return;
    if(securityBusy||passwordChange||!voiceReady(msg,profile)||readPolicy()?.panic||!hasAccountRecord())throw Error();
    // Новый локальный профиль может ещё не иметь транспортной сессии контактов.
    // Реестр использует собственные закреплённые маршруты. Защищённый профиль требует открытого хранилища.
    if(profile==="anon"){
      if(session)checkReplicaOwner(msg,session);
      else if(privateSession||protectedRows(localDatabase()))throw Error();
    }else if(session!==air||session&&(session.panel!==panel||session.inner!==inner||session.profile!==profile))throw Error();
  }
  check();
  if(online)namesBusy=true;
  let proc,timer;
  try{
    const {Subprocess}=ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
    const file=PathUtils.join(Services.dirsvc.get("GreD",Ci.nsIFile).path,"altnet-linux","network_names.py");
    proc=await Subprocess.call({command:"/usr/bin/python3",arguments:["-I","-B",file]});
    const deadline=Date.now()+(online?104000:8000);
    function watch(){
      try{check();if(Date.now()>=deadline)throw Error();timer=setTimeout(watch,250);}
      catch{void proc.kill();}
    }
    check();watch();
    const trail=online?value.trail:undefined;
    const pages=online?(value.checkpoints??[]):[];
    if(!Array.isArray(pages)||trail!==undefined&&(!Array.isArray(trail)||trail.length>12))throw Error();
    // Каждый завершённый интервал передаётся отдельно, в том же сеансе профиля.
    async function writePart(data){
      check();
      const line=JSON.stringify(data)+"\n";
      if(line.length>65536)throw Error();
      await proc.stdin.write(line);
    }
    await writePart({op,profile,pages:pages.length,value:online?{name:value.name,root:value.root,ticket:value.ticket,trail,origin:value.origin,control:value.control}:null});
    for(const part of pages)await writePart(part);
    await proc.stdin.close();
    const checkpoints=[];
    let buffer="",chunk,result;
    while((chunk=await proc.stdout.readString())){
      check();
      buffer+=chunk;
      let end;
      while((end=buffer.indexOf("\n"))>=0){
        if(end>65536||result!==undefined)throw Error();
        const part=JSON.parse(buffer.slice(0,end));
        buffer=buffer.slice(end+1);
        if(part?.checkpoint){
          if(!Array.isArray(part.checkpoint.proof)||part.checkpoint.proof.length!==12)throw Error();
          checkpoints.push(part.checkpoint);
        }else result=part;
      }
      if(buffer.length>65536)throw Error();
    }
    if(buffer||result===undefined||(await proc.wait()).exitCode!==0)throw Error();
    check();
    if(checkpoints.length)result.checkpoints=checkpoints;
    return [result];
  }finally{
    if(online)namesBusy=false;
    clearTimeout(timer);
    await proc?.kill();
  }
}

const attachmentRequests=new Set();
async function contactAttachment(msg,changes){
  if(Services.appinfo.OS!=="Linux"||attachmentRequests.size>=4||!Array.isArray(changes)||changes.length!==1)throw Error();
  const {op,key:action,value}=changes[0];
  const {issuer,device,id,header,part,bytes,helper,origin,span,size,until:expiry,digest,target,helpers,automatic,quota,mode,paused,permanent,background,stripe,plan,replacement}=value;
  const hex=v=>typeof v==="string"&&/^[a-f0-9]{64}$/.test(v);
  if(op!=="attachment"||!hex(issuer)||!hex(device)||
     !["send","outbox","inbox","start","pause","resume","forget","read","reread","append","list","pull","held","keep","allow","drop","seal","pick","offers","proof","capacity","index","primeIndex","settings","usage","purge","flow","stage","begin","commit","stripeCapacity","sixCapacity","reserveCapacity","probe","share"].includes(action))throw Error();
  if(!["inbox","outbox","list","offers","held","capacity","index","primeIndex","stripeCapacity","sixCapacity","reserveCapacity","settings","usage","purge"].includes(action)&&!hex(id))throw Error();
  if(["pull","read","reread","append","pick","seal","stage","share"].includes(action)&&(!Number.isSafeInteger(part)||part<0||part>=16384))throw Error();
  if(helper!==undefined&&(action!=="send"||!hex(helper)))throw Error();
  if(helpers!==undefined&&(!["send","commit"].includes(action)||!Array.isArray(helpers)||helpers.length>(stripe===true?12:2)||!helpers.every(hex)))throw Error();
  const {poolLanes,grant}=value;
  if(grant!==undefined&&(!["pull","list"].includes(action)||!hex(id)||origin!==undefined||
     typeof grant!=="string"||grant.length>1024||!/^[-_A-Za-z0-9]+\.[-_A-Za-z0-9]+\.[-_A-Za-z0-9]{86}$/.test(grant)||
     typeof value.keeper!=="boolean"||action==="list"&&!value.keeper))throw Error();
  if(poolLanes!==undefined&&(value.profile!=="fast"||!stripe||!Array.isArray(helpers)||
     !(poolLanes===3&&helpers.length>=6&&helpers.length<=8||poolLanes===6&&helpers.length>=11&&helpers.length<=12)))throw Error();
  if(stripe!==undefined&&(stripe!==true||!["send","commit"].includes(action)||!automatic))throw Error();
  if(plan!==undefined&&(action!=="keep"||!automatic||!Array.isArray(plan?.members)||plan.members.length>12||
     !plan.members.every(hex)||!Array.isArray(plan.hashes)||!(plan.hashes.length===3&&plan.members.length<=8||plan.hashes.length===6&&plan.members.length>=6)||!plan.hashes.every(hex)||
     (plan.pool===true)!==(plan.members.length>(plan.hashes.length===6?10:5))))throw Error();
  if(replacement!==undefined&&(!plan||plan.lane<plan.hashes.length||!Number.isInteger(replacement)||replacement<0||replacement>=plan.hashes.length))throw Error();
  if(action==="allow"&&(automatic!==true||!Number.isSafeInteger(size)||size<=0||size>196624*8))throw Error();
  const {autonomous,delegates}=value;
  if(autonomous!==undefined&&(action!=="settings"||value.profile!=="fast"||typeof autonomous!=="boolean"))throw Error();
  if(delegates!==undefined&&(!["settings","usage"].includes(action)||value.profile!=="fast"||
     !Array.isArray(delegates)||delegates.length>24||!delegates.every(hex)))throw Error();
  if(action==="settings"&&((permanent!==undefined&&typeof permanent!=="boolean")||(background!==undefined&&!Number.isSafeInteger(background))))throw Error();
  if(["probe","share"].includes(action)&&!hex(origin))throw Error();
  if(automatic!==undefined&&typeof automatic!=="boolean")throw Error();
  if(action==="settings"&&(!Number.isSafeInteger(quota)||!Number.isSafeInteger(mode)||typeof paused!=="boolean"))throw Error();
  if(origin!==undefined&&(!["pull","list","probe","share"].includes(action)||!hex(origin)))throw Error();
  if(span!==undefined&&(!["pull","pick","read","reread","share"].includes(action)||!Number.isSafeInteger(span)||span<1||
       span>8||part+span>16384))throw Error();
  if(action==="keep"&&(!hex(digest)||!hex(target)||!Number.isSafeInteger(size)||!Number.isSafeInteger(expiry)))throw Error();
  if(["send","start","keep","begin"].includes(action)&&(typeof header!=="string"||!/^[A-Za-z0-9._-]{64,4096}$/.test(header)))throw Error();
  if(["send","append","seal","stage"].includes(action)||(action==="flow"&&bytes!==undefined)){
    if(!(bytes instanceof ArrayBuffer)||bytes.byteLength<=(action==="flow"?0:16)||
       bytes.byteLength>(action==="send"?67108864+342*16:196624*8))throw Error();
  }else if(bytes!==undefined)throw Error();
  const panel=msg.target,inner=msg.data.inner,profile=selectedProfile(),epoch=securityEpoch,generation=documentEpoch;
  const session=profile==="anon"?privateSession:air;
  const owner=profile==="anon"?session?.replicaScope:session?.owner;
  function check(){
    if(!hex(owner)||value.profile!==profile||epoch!==securityEpoch||generation!==documentEpoch||
       securityBusy||securityFailed||passwordChange||!securityOwner(panel,inner)||!voiceReady(msg,profile))throw Error();
    if(profile==="anon")checkReplicaOwner(msg,session);
    else if(profile!=="fast"||session!==air||session.owner!==owner||session.profile!==profile||
            session.inner!==inner||session.panel!==panel)throw Error();
  }
  check();
  // Четыре места только для короткого поиска у разных владельцев
  // в одной разблокированной сессии. Данные и смешанные запросы как прежде.
  const index=action==="index"&&profile==="fast";
  if(attachmentRequests.size===3){
    const peers=[...attachmentRequests];
    if(!index||peers.some(p=>!p.index||p.session!==session)||
       new Set([...peers.map(p=>p.issuer),issuer]).size!==4||
       new Set([...peers.map(p=>p.device),device]).size!==4)throw Error();
  }
  const transfer={session,issuer,device,index};
  attachmentRequests.add(transfer);
  let proc,timer;
  try{
    if(action==="flow")return await advanceFileFlow(session,owner,check,value);
    if(["pull","list","offers","pick","proof","capacity","index","primeIndex","stripeCapacity","sixCapacity","reserveCapacity","probe","share"].includes(action)){
      if(voiceBusy()||(action==="primeIndex"&&profile!=="fast"))throw Error();
      const query=grant!==undefined?{mode:value.keeper?"forward":"linked",id,grant,...(action==="pull"?{part,span}:{})}:
        action==="probe"?{mode:"probe",id,origin}:action==="share"?{mode:"share",id,origin,part,span}:
        ["offers","capacity","index","primeIndex","stripeCapacity","sixCapacity","reserveCapacity"].includes(action)?{mode:action}:action==="proof"?{mode:"proof",id}:
        action==="pick"?{mode:"pick",id,part,span}:
        origin?{mode:"forward",origin,...(action==="pull"?{id,part,span}:{})}:
        action==="list"?{list:true}:{id,part,span};
      if(profile==="anon"){
        const data=await session.worker.attachment(issuer,device,query,check);
        check();
        if(action==="pull" && data==="attachment-interrupted" && !voiceBusy())return [data];
        if(!(data instanceof ArrayBuffer)||!data.byteLength||data.byteLength>196624*(span??1))throw Error();
        return [data];
      }
      if(["capacity","stripeCapacity","sixCapacity","reserveCapacity"].includes(action)&&target!==undefined){
        if(!hex(target))throw Error();
        query.target=target;
      }
      if(span)query.batch=1;
      const {ticket}=await fastReplica(session,"attachment",{issuer,device,query});
      if(!/^[a-f0-9]{32}$/.test(ticket))throw Error();
      const until=Date.now()+52000;
      const buffer=new Uint8Array(196624*(span??1));
      let offset=0;
      while(Date.now()<until){
        if(!offset)await new Promise(resolve=>setTimeout(resolve,120));
        check();
        if(voiceBusy())throw Error();
        const result=await fastReplica(session,"attachment",{issuer,device,ticket,offset});
        check();
        if(result?.waiting)continue;
        if(action==="pull" && !offset && result?.interrupted===true && !result.chunk && !voiceBusy())return ["attachment-interrupted"];
        if(!result?.chunk||result.chunk.length>262166)throw Error();
        const data=ChromeUtils.base64URLDecode(result.chunk,{padding:"reject"});
        if(!data.byteLength||data.byteLength>196624)throw Error();
        buffer.set(new Uint8Array(data),offset);
        offset+=data.byteLength;
        if(!result.more)return [buffer.slice(0,offset).buffer];
      }
      throw Error();
    }
    const {Subprocess}=ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
    const path=PathUtils.join(Services.dirsvc.get("GreD",Ci.nsIFile).path,"altnet-linux","attachment_store.py");
    proc=await Subprocess.call({command:"/usr/bin/python3",arguments:["-IB",path]});
    transports.add(proc);
    const deadline=Date.now()+115000;
    const watch=()=>{
      if(timer)clearTimeout(timer);
      check();
      if(Date.now()>=deadline)throw Error();
      // Ограничиваем зависание без прогресса отдельно от общего времени передачи.
      timer=setTimeout(()=>proc.kill(),Math.min(["seal","commit"].includes(action)?110000:18000,deadline-Date.now()));
    };
    watch();
    check();
    const cmd={action,owner,profile,issuer,device,id,part,header,helper,helpers,automatic,span,stripe,poolLanes,plan,replacement,
      ...(action==="settings"?{quota,mode,paused,permanent,background,autonomous}:{}),...(delegates?{delegates}:{}),
      ...(["allow","begin"].includes(action)?{size}:{}),
      ...(action==="keep"?{target,digest,size,until:expiry}:{})};
    const line=JSON.stringify(cmd);
    if(line.length>7000)throw Error();
    await proc.stdin.write(line+"\n");
    if(bytes)await writeTransferInput(proc,bytes,watch);
    watch();
    await proc.stdin.close();
    const out=new Uint8Array(196624*(span??1));
    let offset=0;
    for(;;){
      const data=new Uint8Array(await proc.stdout.read());
      if(!data.length)break;
      out.set(data,offset);
      offset+=data.length;
    }
    if(!offset||(await proc.wait()).exitCode!==0)throw Error();
    check();
    return [out.slice(0,offset).buffer];
  }finally{
    attachmentRequests.delete(transfer);
    if(timer)clearTimeout(timer);
    if(proc){transports.delete(proc);await proc.kill();}
  }
}

async function movieEncode(msg,changes){
  if(Services.appinfo.OS!=="Linux" || !Array.isArray(changes) || changes.length!==1)throw Error();
  const {op,key,value}=changes[0];
  const panel=msg.target,inner=msg.data.inner,win=panel.ownerDocument.defaultView;
  if(op==="start"){
    if(movieJob || !msg.data.gesture || Services.focus.activeWindow!==win ||
       !/^[a-f0-9]{32}$/.test(key) || !["mp4","webm","mkv","avi","mp3","ogg","opus","flac","m4a","wav","aac"].includes(value?.container) ||
       ![360,720,1080,2160].includes(value.ceiling) || !Number.isSafeInteger(value.size) ||
       value.size<1 || value.size>2**30 || !Number.isSafeInteger(value.budget) ||
       value.budget<0 || value.budget>2**30)throw Error();
    const profile=selectedProfile();
    if(value.profile!==profile)throw Error();
    const session=profile==="anon"?privateSession:air;
    const job={key,panel,inner,busy:false,last:Date.now(),until:Date.now()+7200000};
    job.check=()=>{
      if(movieJob!==job || !session || scope(msg)!=="panel" || owners.get(win)!==panel ||
         profile!==selectedProfile() || localOperation("panel","get","altnet.panic.v1")==="1" ||
         Date.now()>job.until || Date.now()-job.last>28000)throw Error();
      if(profile==="anon")checkReplicaOwner(msg,session);
      else if(profile!=="fast" || session!==air || session.profile!=="fast" || session.panel!==panel ||
         !session.owner || session.inner!==inner || !voiceReady(msg) || session.active)throw Error();
    };
    movieJob=job;
    const watch=()=>{
      try{job.check();job.watch=setTimeout(watch,500);}
      catch{stopMovie(job);}
    };
    watch();
  }
  const job=movieJob;
  if(!job || job.panel!==panel || job.key!==key || job.inner!==inner)throw Error();
  if(op==="cancel"){stopMovie(job);return [true];}
  if(job.busy)throw Error();
  job.busy=true;
  try{
    job.check();
    job.last=Date.now();
    let command;
    if(op==="start"){
      const {Subprocess}=ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
      const script=PathUtils.join(Services.dirsvc.get("GreD",Ci.nsIFile).path,"altnet-linux","movie_encoder.py");
      const proc=await Subprocess.call({command:"/usr/bin/python3",arguments:["-IB",script]});
      if(job!==movieJob){await proc.kill();throw Error();}
      job.proc=proc;
      transports.add(proc);
      command={op,container:value.container,ceiling:value.ceiling,size:value.size,budget:value.budget};
    }else if(op==="put"){
      if(!(value instanceof ArrayBuffer) || !value.byteLength || value.byteLength>movieBlock)throw Error();
      command={op,bytes:value.byteLength};
    }else if(op==="status" || op==="read"){
      command={op};
    }else throw Error();
    job.check();
    await job.proc.stdin.write(JSON.stringify(command)+"\n");
    if(op==="put")await job.proc.stdin.write(value);
    const reply=await movieReply(job.proc,op==="read");
    job.check();
    if(reply.error)stopMovie(job);
    return [reply];
  }catch(e){stopMovie(job);throw e;}
  finally{job.busy=false;}
}

async function mediaStorage(msg,changes){
  if(Services.appinfo.OS!=="Linux" || !Array.isArray(changes) || changes.length!==1)throw Error();
  const {op,key,value}=changes[0];
  const panel=msg.target,profile=selectedProfile(),session=profile==="anon"?privateSession:air;
  const win=panel.ownerDocument.defaultView;
  function check(){
    if(!session || scope(msg)!=="panel" || owners.get(win)!==panel || selectedProfile()!==profile ||
       localOperation("panel","get","altnet.panic.v1")==="1")throw Error();
    if(profile==="anon")checkReplicaOwner(msg,session);
    else if(profile!=="fast" || session!==air || session.profile!=="fast" || session.panel!==panel ||
         !session.owner || session.inner!==msg.data.inner || !voiceReady(msg))throw Error();
    if(voiceBusy()&&!["queue","traffic","schedule","budget","control","pending","cancel","forget"].includes(op))throw Error();
  }
  check();
  const journal=(op,cid,params={},car=null,guard=check)=>torReplicaCommand({
    op:"film-"+op,profile,namespace:profile==="anon"?session.replicaScope:session.owner,cid,...params
  },car,guard);
  if(op==="pending")return journal("list");
  if(!downloadSessions.has(session))downloadSessions.set(session,++downloadSessionId);
  const ticket=downloadSessions.get(session);
  const activated=msg.data.gesture===true && Services.focus.activeWindow===win;
  const meter=()=>profile==="fast"?session.stats:session.worker?.transfers();
  if(op==="traffic"){
    if(value?.ticket!==ticket)throw Error();
    const counts=meter();
    return [{ticket,profile,call:voiceBusy(),incoming:counts?.incomingBytes??0,outgoing:counts?.outgoingBytes??0,
             resources:counts?.resources??null}];
  }
  const reply=state=>[{...state,ticket,profile,call:voiceBusy(),resources:meter()?.resources??null}];
  if(op==="queue" || op==="schedule" || op==="budget"){
    if(op!=="queue"&&(!activated||value?.ticket!==ticket))throw Error();
    const [state]=await journal(op,"",op==="queue"?{}:{[op]:value[op]});
    check();
    return reply(state);
  }
  if(op==="site-done"){
    if(value?.ticket!==ticket || typeof value.stage!=="string" || !/^[a-f0-9]{32}$/.test(value.stage))throw Error();
    return journal("site-done",key,{stage:value.stage});
  }
  if(op==="control" || op==="enqueue"){
    if(!activated || value?.ticket!==ticket)throw Error();
    if(op==="control"){
      const {action,limit}=value;
      if(!["site","limit","pause-all","run-all","pause","run","first"].includes(action))throw Error();
      const [state]=await journal("control",key,{action,limit});
      check();
      return reply(state);
    }
    const index=value.index;
    if(!(index instanceof ArrayBuffer) || !index.byteLength || index.byteLength>1024*1024 ||
       typeof key!=="string" || !/^b[a-z2-7]{58}$/.test(key))throw Error();
    const {tracks,title}=await filmTools().filmIndex(new Uint8Array(index),key);
    check();
    const sizes=new Map();
    const volume=8*1024*1024;
    for(const t of tracks)t.parts.forEach((cid,i)=>sizes.set(cid.toString(),Math.min(volume,t.size-i*volume)));
    await journal("plan",key,{parts:[...sizes.keys()],remote:true,enqueue:true,title,sizes:[...sizes.values()]},index);
    const [state]=await journal("queue");
    check();
    return reply(state);
  }
  if(op==="cancel"){
    const active=filmPlans.get(panel);
    if(active?.root===key && active.session===session)filmPlans.delete(panel);
    return [true];
  }
  const automatic=op==="dequeue";
  if(op==="plan" || op==="resume" || op==="forget" || automatic){
    if((automatic?value?.ticket!==ticket:!activated) ||
       typeof key!=="string" || !/^b[a-z2-7]{58}$/.test(key))throw Error();
    const current=filmPlans.get(panel);
    if(op==="forget"){
      if(current?.root===key && current.session===session)throw Error();
      return journal("forget",key);
    }
    if(current?.session===session && current.until>Date.now())throw Error();
    const plan={profile,session,inner:msg.data.inner,root:key,automatic,until:Date.now()+3600000,writing:true};
    filmPlans.set(panel,plan);
    const guard=()=>{
      check();
      if(filmPlans.get(panel)!==plan)throw Error();
    };
    try{
      const resume=op==="resume" || automatic;
      const index=resume?(await journal("read",key,{automatic},null,guard))[0]:value?.index;
      const remote=resume || value?.remote;
      if(typeof remote!=="boolean" || !(index instanceof ArrayBuffer) || !index.byteLength || index.byteLength>1024*1024)throw Error();
      const {tracks}=await filmTools().filmIndex(new Uint8Array(index),key);
      guard();
      const parts=[...new Set(tracks.flatMap(t=>t.parts.map(c=>c.toString())))];
      if(!parts.length || parts.length>130 || parts.includes(key))throw Error();
      // Subprocess.stdin.write передаёт владение буфером рабочему потоку Gecko.
      // При продолжении оригинал ещё нужен для ответа панели.
      const [missing]=await journal("plan",key,{parts,remote,automatic},resume?index.slice(0):index,guard);
      guard();
      if(!Array.isArray(missing) || new Set(missing).size!==missing.length || missing.some(k=>!parts.includes(k)))throw Error();
      plan.parts=parts;
      plan.remaining=[...missing,key];
      plan.writing=false;
      return [{missing,...(resume?{index}:{})}];
    }catch(error){
      if(filmPlans.get(panel)===plan)filmPlans.delete(panel);
      throw error;
    }
  }
  const plan=filmPlans.get(panel);
  const current=()=>{
    check();
    if(!plan || filmPlans.get(panel)!==plan || plan.inner!==msg.data.inner ||
       plan.session!==session || plan.profile!==profile || plan.until<Date.now() ||
       plan.remaining[0]!==key)throw Error();
  };
  current();
  if(op!=="store" || plan.writing || !(value instanceof ArrayBuffer) ||
     !value.byteLength || value.byteLength>8*1024*1024+8192)throw Error();
  plan.writing=true;
  try{
    if(key===plan.root)await filmTools().filmIndex(new Uint8Array(value),key);
    else await filmTools().volumeBlocks(new Uint8Array(value),key);
    current();
    if(key===plan.root){
      await journal("commit",key,{parts:plan.parts},value,current);
      if(profile==="fast")await fastReplica(session,"refresh").catch(()=>{});
    }else if(profile==="anon"){
      await torReplicaCommand({op:"pin",namespace:session.replicaScope,cid:key},value,current);
    }else{
      await replicaSettings(msg,[{op:"pin",key,value}],current);
    }
    current();
    plan.remaining.shift();
    if(!plan.remaining.length)filmPlans.delete(panel);
    return [true];
  }finally{plan.writing=false;}
}

let reads = 0;
const pendingMovieLinks=new WeakMap();
async function fetchSite(msg, role, changes) {
  if (!["panel","viewer"].includes(role) ||
      !Array.isArray(changes) || changes.length !== 1) throw new Error("Маршрут недоступен");
  if (changes[0]?.op==="cancel") {
    const current=pendingMovieLinks.get(msg.target);
    if(role!=="panel" || !current || current.inner!==msg.data.inner || current.key!==changes[0].key)throw Error();
    pendingMovieLinks.delete(msg.target);
    return [true];
  }
  if(reads>=2)throw new Error("Маршрут недоступен");
  const { profile, cid:root, onion = "", select, volume, proof } = changes[0];
  let cid=root,volumeIds;
  if(select!==undefined){
    if(onion!=="" || (select!=="start" && (!Array.isArray(select) ||
       !select.length || select.length>64 || new Set(select).size!==select.length ||
       !select.every(id=>typeof id==="string" && /^bafkrei[a-z2-7]{52}$/.test(id)))))throw Error();
  }
  const contacts = profile === "anon" && onion === "";
  const viewerURI=role==="viewer"?msg.target.browsingContext.currentWindowGlobal.documentURI.spec:null;
  if (Services.appinfo.OS !== "Linux" && !(Services.appinfo.OS === "WINNT" && contacts)) throw new Error();
  if (localOperation("panel","get","altnet.panic.v1") === "1" || profile !== selectedProfile() || !/^b[a-z2-7]{40,119}$/.test(cid) ||
      (!contacts && (profile === "anon" ? !/^[a-z2-7]{56}\.onion$/.test(onion) : onion !== ""))) throw new Error("Некорректный маршрут");
  if (role === "viewer") {
    const params = new URLSearchParams(viewerURI.split("?")[1]);
    const address = params.get("address");
    if ((params.get("profile") ?? "anon") !== profile ||
        (profile === "anon" && !contacts ? address !== `alt://onion/${onion}/${cid}` :
          !(address === `ipfs://${cid}` || address?.startsWith(`ipfs://${cid}/`) || address?.startsWith(`ipfs://${cid}#`)))) throw new Error("Адрес вкладки изменился");
  }
  if(volume!==undefined || proof!==undefined){
    if(onion || typeof volume!=="string" || !(proof instanceof ArrayBuffer) || !proof.byteLength ||
       proof.byteLength>512*1024 || (select!==undefined && (!Array.isArray(select)||select.length>2)))throw Error();
    volumeIds=await filmTools().verifyFilmLink(new Uint8Array(proof),root,volume,select);
    if(scope(msg)!==role || selectedProfile()!==profile || reads>=2 ||
       (role==="viewer" && msg.target.browsingContext.currentWindowGlobal.documentURI.spec!==viewerURI) ||
       localOperation("panel","get","altnet.panic.v1")==="1")throw Error();
    cid=volume;
  }
  // Ожидать объявления после входа может только текущая загрузка из медиатеки.
  const offline=changes[0].offlineTicket;
  const checkOffline=()=>{
    if(offline!==undefined && (role!=="panel" || volume || !select || !Number.isSafeInteger(offline) ||
       downloadSessions.get(contacts?privateSession:air)!==offline))throw Error();
  };
  checkOffline();
  const queued=changes[0].queueTicket;
  const movie=role==="panel" && volume && (!select || queued!==undefined) ? filmPlans.get(msg.target) : null;
  if(queued!==undefined && (!movie?.automatic || downloadSessions.get(movie.session)!==queued))throw Error();
  const checkMovie=()=>{
    if(movie && (movie!==filmPlans.get(msg.target) || movie.session!==(contacts?privateSession:air) ||
       movie.inner!==msg.data.inner || movie.profile!==profile || movie.root!==root ||
       movie.remaining?.[0]!==volume || movie.writing || movie.until<Date.now()))throw Error();
  };
  checkMovie();
  // Для полного тома список блоков берём из проверенного индекса, а не из запроса вкладки.
  const range=select??(movie?volumeIds:undefined);
  if (contacts) {
    const owner=privateSession;
    const key=changes[0].movieLink;
    const ticket=key===undefined?null:{key,inner:msg.data.inner};
    if(ticket && (role!=="panel" || !msg.data.gesture || volume!==undefined || select!==undefined ||
       typeof key!=="string" || !/^[a-f0-9]{32}$/.test(key) || pendingMovieLinks.has(msg.target)))throw Error();
    const check=()=>{
      checkMovie();checkOffline();
      if (ticket && pendingMovieLinks.get(msg.target)!==ticket)throw Error("Запрос отменён");
      if (!owner?.worker || privateSession!==owner || scope(msg)!==role || !mailOwner(owner.panel) ||
          (role==="viewer" && msg.target.browsingContext.currentWindowGlobal.documentURI.spec!==viewerURI) ||
          owner.panel.ownerDocument.defaultView!==msg.target.ownerDocument.defaultView ||
          (role==="panel" && owner.panel!==msg.target) || selectedProfile()!=="anon" ||
          localOperation("panel","get","altnet.panic.v1")==="1") throw new Error("Запрос отменён");
    };
    if(ticket)pendingMovieLinks.set(msg.target,ticket);
    reads++;
    try {
      check();
      if(Services.appinfo.OS==="Linux" && owner.replicaScope){
        // Своя закреплённая копия доступна и без работающего контакта.
        try{
          return await torReplicaCommand({op:"local",namespace:owner.replicaScope,cid},null,check);
        }catch{check();}
      }
      const opening=!!ticket || !!movie || offline!==undefined || (role==="viewer" && !volume && select==="start");
      if(Array.isArray(range) && (volume || range.length>=3)){
        const tools=filmTools();
        const replies=await owner.worker.lookupVolume(cid,check,range,
          volume?tools.volumeBlocks:tools.verifySiteSlice,
          {whole:select===undefined,opening,refresh:opening && Services.appinfo.OS==="Linux",
            playback:role==="viewer" && volume && Services.appinfo.OS==="Linux"
              ? msg.target.browsingContext.currentWindowGlobal : undefined});
        check();
        const merged=volume?await tools.mergeVolumes(replies,cid,range):
          replies.length===1?replies[0]:await tools.mergeSiteSlices(replies,cid,range);
        check();
        return [merged];
      }
      const car=await owner.worker.lookup(cid,check,select,opening,opening && Services.appinfo.OS==="Linux",
        volume && select ? filmTools().volumeBlocks : undefined);
      check();
      return [car];
    } finally {
      if(ticket && pendingMovieLinks.get(msg.target)===ticket)pendingMovieLinks.delete(msg.target);
      reads--;
    }
  }
  const { Subprocess } = ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
  const script = PathUtils.join(Services.dirsvc.get("GreD", Ci.nsIFile).path, "altnet-linux", "site_transport.py");
  let proc, timer;
  reads++;
  try {
    const session=air;
    if(profile==="fast" && session?.profile==="fast" && session.owner && !session.active &&
       session.panel.ownerDocument.defaultView===msg.target.ownerDocument.defaultView){
      const check=()=>{
        checkMovie();checkOffline();
        if(session!==air || scope(msg)!==role || selectedProfile()!=="fast" ||
           (role==="viewer" && msg.target.browsingContext.currentWindowGlobal.documentURI.spec!==viewerURI) ||
           localOperation("panel","get","altnet.panic.v1")==="1")throw Error();
      };
      check();
      // По нажатию можно дождаться объявления, не передавая CID другим узлам.
      const mediaIndex=role==="panel" && msg.data.gesture===true && changes[0].mediaIndex===true && !volume && !select;
      const until=Date.now()+16000;
      let request;
      for(let delay=250;;delay=Math.min(2000,delay*2)){
        request=await fastReplica(session,"lookup",{cid,select:range}).catch(()=>null);
        check();
        if(request?.id || (!movie && offline===undefined && !mediaIndex) || session.active || Date.now()+delay>until)break;
        await new Promise(resolve=>setTimeout(resolve,delay));
        check();
      }
      if(request?.id){
        try{return [await readFastCopy(session,request.id,cid,check,range,volume)];}
        catch(error){
          check();
          // Сбой выборочной загрузки не разрешает отправить CID другому шлюзу.
          if(Array.isArray(range))throw error;
        }
      }
    }
    proc = await Subprocess.call({command:"/usr/bin/python3", arguments:["-I","-B",script,"get",profile,cid,onion]});
    transports.add(proc);
    timer = setTimeout(() => proc.kill(), 125000);
    await proc.stdin.close();
    const chunks = [];
    let size = 0;
    while (true) {
      const part = await proc.stdout.read();
      if (!part.byteLength) break;
      size += part.byteLength;
      if (size > 72*1024*1024 || !scope(msg) || selectedProfile() !== profile || localOperation("panel","get","altnet.panic.v1") === "1") throw new Error("Запрос отменён");
      chunks.push(new Uint8Array(part));
    }
    if ((await proc.wait()).exitCode !== 0 || !size) throw new Error("Сайт недоступен");
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const part of chunks) { bytes.set(part, offset); offset += part.length; }
    return [bytes.buffer];
  } finally {
    if (timer) clearTimeout(timer);
    transports.delete(proc);
    if (proc) await proc.kill();
    reads--;
  }
}
// Separate sealed account slot. It is never listed by localStorage, workspaceRecordBatch, or the viewer.
function encryptedAccountField(item) {
  return typeof item === "string" && item.length <= 8*1024*1024 && /^[\w-]+\.[\w-]*\.[\w-]+\.[\w-]+\.[\w-]+$/.test(item);
}
function protectedRows(db) {
  for(const name of ["tor_secret_qa","tor_anchor_qa","tor_secret_v1","tor_anchor_v1"]) {
    if(!db.tableExists(name))continue;
    const check=db.createStatement("SELECT 1 FROM "+name+" LIMIT 1");
    try {if(check.executeStep())return true;}finally{check.finalize();}
  }
  return false;
}
function accountOperation(changes) {
  if (!Array.isArray(changes) || changes.length !== 1 || changes[0]?.key !== "current") throw new Error();
  const {op, value} = changes[0];
  if (op !== "read" && op !== "put") throw new Error();
  const db = localDatabase();
  db.executeSimpleSQL("CREATE TABLE IF NOT EXISTS account_v1 (slot INTEGER PRIMARY KEY CHECK(slot=1), revision INTEGER NOT NULL, vault TEXT NOT NULL, book TEXT NOT NULL, reputation TEXT)");
  const column = db.createStatement("SELECT COUNT(*) AS count FROM pragma_table_info('account_v1') WHERE name='reputation'");
  let count;
  try {
    if (!column.executeStep()) throw new Error();
    count = column.row.count;
  } finally { column.finalize(); }
  if (count === 0) db.executeSimpleSQL("ALTER TABLE account_v1 ADD COLUMN reputation TEXT");
  else if (count !== 1) throw new Error();
  if (op === "read") {
    const read = db.createStatement("SELECT revision,vault,book,reputation FROM account_v1 WHERE slot=1");
    try {
      if (!read.executeStep()) return [null];
      const {revision,vault,book,reputation} = read.row;
      return [{revision,vault,book,...(reputation === null ? {} : {reputation})}];
    } finally { read.finalize(); }
  }
  const {expected,next} = value ?? {};
  if (!Number.isSafeInteger(expected) || expected < 0 || !Number.isSafeInteger(next?.revision) || next.revision !== expected+1 ||
      !encryptedAccountField(next.vault) || !encryptedAccountField(next.book) ||
      (next.reputation !== undefined && !encryptedAccountField(next.reputation)) || localOperation("panel","get","altnet.panic.v1") === "1") throw new Error();
  // Старый IPC не умеет перепривязывать секрет к новой ревизии аккаунта.
  // Проверка и запись выполняются под одной блокировкой SQLite на обеих ОС.
  const policy=readPolicy();
  if(securityBusy||securityFailed||passwordChange||privateSession||stopping||policy?.panic||
     (securityPanels.size&&!policy))throw Error("Запись закрыта");
  db.executeSimpleSQL("BEGIN IMMEDIATE");
  try {
  if(protectedRows(db))throw Error("Требуется защищённое изменение аккаунта");
  // Either write statement can affect exactly one row. No previous revision is overwritten on conflict.
  const write = db.createStatement(expected === 0
    ? "INSERT OR IGNORE INTO account_v1(slot,revision,vault,book,reputation) VALUES (1,:revision,:vault,:book,:reputation)"
    : "UPDATE account_v1 SET revision=:revision,vault=:vault,book=:book,reputation=:reputation WHERE slot=1 AND revision=:expected");
  try {
    if (expected !== 0) write.params.expected = expected;
    write.params.revision = next.revision; write.params.vault = next.vault; write.params.book = next.book;
    write.params.reputation = next.reputation ?? null;
    write.execute();
    const changed=db.affectedRows===1;
    db.executeSimpleSQL("COMMIT");
    return [changed];
  } finally { write.finalize(); }
  } catch(error){try{db.executeSimpleSQL("ROLLBACK");}catch{securityFailed=true;}throw error;}
}
function hasAccountRecord() {
  // Do not return false for an unavailable database, unsupported schema, or failed key access.
  const db = localDatabase();
  if (!db.tableExists("account_v1")) return false;
  const read = db.createStatement("SELECT revision FROM account_v1 WHERE slot=1");
  try { return read.executeStep(); } finally { read.finalize(); }
}
let windowsReaders=0;
export function bindWindowsAccount(panel) {
  if (Services.appinfo.OS !== "WINNT") throw new Error("Неизвестная платформа");
  const mm = panel.messageManager, frame = "moz-src:///browser/components/abouttor/AccountRecordsFrame.js";
  const receive = msg => {
    const bc = panel.browsingContext, doc = bc?.currentWindowGlobal;
    if (msg.target !== panel || !panel.isConnected || !doc || bc !== bc.top || doc.innerWindowId !== msg.data?.inner ||
        doc.documentPrincipal.isSystemPrincipal || doc.documentPrincipal.originNoSuffix !== "resource://altnet-workspace" ||
        !/^resource:\/\/altnet-workspace\/index\.html(?:#section\/[a-z0-9/-]{1,64})?$/.test(doc.documentURI.spec)) return;
    const {id,inner,op,expected,next} = msg.data;
    if (!Number.isSafeInteger(id) || id <= 0) return;
    let reply = {id,inner,ok:false};
    try {
      const [value] = accountOperation([{op,key:"current",value:{expected,next}}]);
      reply = {id,inner,ok:true,value};
    } catch { /* Encrypted records are never disclosed to the wrong owner. */ }
    mm.sendAsyncMessage("AltNet:AccountReply",reply);
  };
  const unbindSecurity=bindSecurity(panel);
  const win=panel.ownerDocument.defaultView;
  if(!windowsReaders++)Services.mm.loadFrameScript(FRAME,true);
  const available=!!windowsMailFiles();
  if(available)mailWindows.set(win,panel);
  const canMail=msg=>msg.target===panel&&available&&mailOwner(panel);
  mm.addMessageListener("AltNet:MailAvailable",canMail);
  mm.addMessageListener("AltNet:Account",receive);
  mm.loadFrameScript(frame,true);
  return () => {
    mm.removeMessageListener("AltNet:MailAvailable",canMail);
    if(!--windowsReaders)Services.mm.removeDelayedFrameScript(FRAME);
    if(mailWindows.get(win)===panel)mailWindows.delete(win);
    unbindSecurity();
    mm.removeMessageListener("AltNet:Account",receive);
    mm.removeDelayedFrameScript(frame);
  };
}
// Один сеанс внешней почты на окно. Пароль не проходит через JS страницы,
// командную строку, переменные среды, архив учётной записи или журнал.
let externalSession=null;
function closeExternalMail(session=externalSession){
  if(!session || session!==externalSession)return;
  externalSession=null;
  session.password="";
  clearTimeout(session.timer);
  if(session.proc)void session.proc.kill(0).catch(()=>{});
}

async function externalAttachment(msg,file,guard){
  const limit=5*1024*1024;
  if(!documentTypes.has(file?.kind)||!(file.bytes instanceof ArrayBuffer)||
     !file.bytes.byteLength||file.bytes.byteLength>limit)throw Error();
  guard();
  const [clean]=await documentCdr(msg,[{op:"sanitize",key:file.kind,value:file.bytes}]);
  guard();
  if(!(clean instanceof ArrayBuffer)||!clean.byteLength||clean.byteLength>limit)return null;
  const kind=["png","txt","zip","pdf"].includes(file.kind)?file.kind:"pdf";
  return {kind,bytes:clean};
}

async function mailProcess(session,request,guard,googleParent=null){
  const {Subprocess}=ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
  const path=PathUtils.join(Services.dirsvc.get("GreD",Ci.nsIFile).path,"altnet-linux","external_mail.py");
  const proc=await Subprocess.call({command:"/usr/bin/python3",arguments:["-IB",path]});
  transports.add(proc);
  session.proc=proc;
  const end=Date.now()+(googleParent?330000:request.sentFolder?100000:65000);
  let timer;
  try{
    guard();
    const watch=()=>{
      try{guard();if(Date.now()>=end)throw Error();timer=setTimeout(watch,250);}
      catch{void proc.kill(0).catch(()=>{});}
    };
    watch();
    const input=new TextEncoder().encode(JSON.stringify({
      profile:"fast",box:session.box,password:session.password,request
    }));
    try{await writeTransferInput(proc,input.buffer,guard);}
    finally{if(input.byteLength)input.fill(0);}
    await proc.stdin.close();
    const decoder=new TextDecoder("utf-8",{fatal:true});
    let raw="",size=0,shown=false;
    while(true){
      const part=await proc.stdout.read();
      if(!part.byteLength)break;
      size+=part.byteLength;
      if(size>8*1024*1024)throw Error();
      raw+=decoder.decode(part,{stream:true});
      if(googleParent&&!shown&&raw.includes("\n")){
        const line=raw.slice(0,raw.indexOf("\n"));
        const {google,error}=JSON.parse(line);
        if(error)continue;
        if(typeof google!=="string"||google.length>2048||
           !google.startsWith("https://accounts.google.com/o/oauth2/v2/auth?"))throw Error();
        shown=true;
        raw=raw.slice(line.length+1);
        guard();
        const field={value:google};
        if(!Services.prompt.prompt(googleParent,"AltNet · Вход в Gmail",
            "Скопируйте одноразовую ссылку и откройте её в обычном браузере на этом компьютере. "+
            "Google увидит подключение браузера. Выберите нужный ящик и подтвердите доступ. "+
            "Вернитесь и нажмите ОК в течение 5 минут. Не пересылайте ссылку.",
            field,null,{}))return {error:"cancelled"};
        guard();
      }
    }
    const {exitCode}=await proc.wait();
    guard();
    if(exitCode!==0)throw Error();
    return JSON.parse(raw+decoder.decode());
  }finally{
    clearTimeout(timer);
    session.proc=null;
    transports.delete(proc);
    await proc.kill().catch(()=>{});
  }
}

// Код устройства и токен никогда не возвращаются в страницу рабочего пространства.
function mailToken(session,result){
  if(!result.token)return result.error||"denied";
  session.password=result.token;
  session.expires=Math.min(session.expires,Date.now()+result.expires*1000);
  clearTimeout(session.timer);
  session.timer=setTimeout(()=>closeExternalMail(session),Math.max(0,session.expires-Date.now()));
  return null;
}

async function authorizeMail(session,parent,guard){
  const {email,imap,smtp,auth,clientId,gateway}=session.box;
  const issuer=auth==="microsoft"?"login.microsoftonline.com":auth==="gmail"?
    "accounts.google.com · oauth2.googleapis.com":auth==="yandex"?"oauth.yandex.ru":"id."+email.split("@")[1].toLowerCase();
  if(!Services.prompt.confirm(parent,"AltNet · Вход OAuth",
      "Внешняя почта без сквозного шифрования AltNet. Провайдер видит письма.\n\n"+
      email+"\nВход · "+issuer+"\nПриложение · "+clientId+
      "\nЧтение и изменение почты · "+imap+"\nОтправка · "+smtp+
      "\nДоверенный шлюз Yggdrasil · "+gateway+
      (auth==="gmail"?"\n\nСоздать ссылку для браузера и временно принять ответ на 127.0.0.1?":
        "\n\nЗапросить код через доверенный шлюз?")))return "cancelled";
  guard();
  const field={value:""};
  try{
    if(auth==="gmail"||auth==="yandex"){
      if(!Services.prompt.promptPassword(parent,"AltNet · Регистрация приложения",
          "Client secret вашей регистрации "+clientId+" для "+issuer+".\n"+
          "Не вводите пароль от почты. Секрет не сохраняется."+
          (auth==="gmail"?" Если Google не выдал Client secret, оставьте поле пустым.":""),
          field,null,{}))return "cancelled";
      guard();
      if((auth!=="gmail"||field.value!=="")&&!/^[!-~]{8,512}$/.test(field.value))return "invalid";
    }
    if(auth==="gmail"){
      const result=await mailProcess(session,{op:"authorize",clientSecret:field.value},guard,parent);
      guard();
      return mailToken(session,result);
    }
    return await authorizeDevice(session,parent,guard,field.value);
  }finally{field.value="";}
}

async function authorizeDevice(session,parent,guard,clientSecret){
  const ticket=await mailProcess(session,{op:"authorize"},guard);
  if(ticket.error)return ticket.error;
  const deadline=Math.min(session.expires,Date.now()+ticket.expires*1000);
  let delay=ticket.interval*1000,next=Date.now()+delay;
  if(!Services.prompt.confirm(parent,"AltNet · Код устройства",
      "Откройте на доверенном устройстве\n"+ticket.site+"\n\nВведите код\n"+ticket.code+
      "\n\nНикому не сообщайте код. Проверьте имя приложения и права. "+
      "Используйте обычный браузер вне анонимного профиля. После подтверждения входа нажмите ОК."))return "cancelled";
  while(Date.now()<deadline){
    guard();
    if(Date.now()<next){
      await new Promise(resolve=>setTimeout(resolve,Math.min(500,next-Date.now())));
      continue;
    }
    const result=await mailProcess(session,{op:"poll",device:ticket.device,clientSecret},guard);
    guard();
    if(Date.now()>=deadline)return "expired";
    if(result.wait){
      if(result.wait==="slow_down")delay+=5000;
      next=Date.now()+delay;
      continue;
    }
    return mailToken(session,result);
  }
  return "expired";
}

async function externalMail(msg,changes){
  const panel=msg.target,inner=msg.data.inner;
  if(!Array.isArray(changes)||changes.length!==1||changes[0]?.op!=="external")throw Error();
  const {key:op,value}=changes[0];
  const current=externalSession;
  if(op==="close"){
    if(current?.panel===panel && current.inner===inner)closeExternalMail(current);
    return [true];
  }
  const policy=readPolicy(),epoch=securityEpoch,generation=documentEpoch;
  function access(){
    const state=readPolicy();
    if(msg.data.gesture!==true || securityBusy || securityFailed || passwordChange || stopping || privateSession ||
       !securityOwner(panel,inner) || !voiceReady(msg,"fast") || !hasAccountRecord() ||
       !state || state.profile!=="fast" || state.panic || state.revision!==policy?.revision ||
       documentEpoch!==generation || securityEpoch!==epoch)throw Error();
  }
  access();
  if(current?.busy || !["open","list","read","part","send","move","create"].includes(op))throw Error();
  const parent=panel.ownerDocument.defaultView;
  let session=current;
  if(op==="open"){
    const {email,imap,smtp,gateway,auth="password",clientId=""}=value.box;
    if(!["password","microsoft","domain","gmail","yandex"].includes(auth) || typeof clientId!=="string" ||
       !/^[a-zA-Z0-9._-]{0,128}$/.test(clientId))throw Error();
    if(![email,imap,smtp,gateway].every(s=>typeof s==="string") ||
       !/^[a-zA-Z0-9_+.%=-]{1,64}@[a-zA-Z0-9.-]{3,189}$/.test(email) ||
       ![imap,smtp].every(s=>/^[a-z0-9.-]{3,253}$/.test(s)) ||
       !/^[a-fA-F0-9:]{3,39}$/.test(gateway))throw Error();
    closeExternalMail();
    session=externalSession={panel,inner,id:Services.uuid.generateUUID().toString(),
      box:{email,imap,smtp,gateway,auth,clientId},password:'',expires:Date.now()+600000,revision:policy.revision};
    session.timer=setTimeout(()=>closeExternalMail(session),600000);
  }else if(!session || panel!==session.panel || inner!==session.inner || value.session!==session.id){
    return [{error:"expired"}];
  }
  function guard(){
    access();
    if(session!==externalSession || session.revision!==policy.revision || Date.now()>=session.expires)throw Error();
  }
  session.busy=true;
  let submitted=false;
  try{
    guard();
    if(op==="open" && session.box.auth!=="password"){
      const error=await authorizeMail(session,parent,guard);
      if(error){closeExternalMail(session);return [{error}];}
      guard();
    }else if(op==="open"){
      const {email,imap,smtp,gateway}=session.box;
      const input={value:""};
      try{
        const warning="Внешняя почта без сквозного шифрования AltNet. Провайдер видит письма. "+
          "Проверьте оба сервера. Они получат пароль приложения для "+email+".\n\n"+
          "IMAP · "+imap+":993\nSMTP · "+smtp+":465\nШлюз Yggdrasil · "+gateway+
          "\n\nПароль приложения на 10 минут";
        if(!Services.prompt.promptPassword(parent,"AltNet · Внешняя почта",warning,input,null,{})){
          closeExternalMail(session);
          return [{error:"cancelled"}];
        }
        guard();
        session.password=input.value;
      }finally{input.value="";}
    }
    let request={op,uid:value.uid,validity:value.validity,part:value.part,offset:value.offset,
      folder:value.folder,query:value.query,refresh:value.refresh===true};
    if(op==="move"||op==="create"){
      const dest=op==="move"?value.dest:value.label;
      if(typeof dest!=="string" || !dest.length || dest.length>512 || /[\p{Cc}\p{Cf}]/u.test(dest))throw Error();
      if(!Services.prompt.confirm(parent,"AltNet · Папки IMAP",
          session.box.email+"\n"+(op==="move"?"Переместить письмо на сервере в папку (IMAP) ":"Создать на сервере папку ")+dest+"?"))
        return [{error:"cancelled"}];
      guard();
      request[op==="move"?"dest":"label"]=dest;
    }
    if(op==="send"){
      const {to,subject,text,file}=value;
      if(typeof to!=="string"||!/^[a-zA-Z0-9_+.%=-]{1,64}@[a-zA-Z0-9.-]{3,189}$/.test(to)||
         typeof subject!=="string"||subject.length>160||typeof text!=="string"||text.length>50000)throw Error();
      if(!Services.prompt.confirm(parent,"Отправить через внешнюю почту?",
        "От "+session.box.email+"\nКому "+to+(file?"\nС вложением":"")+
        "\n\nПровайдер сможет прочитать письмо. Сквозное шифрование AltNet здесь не действует.")){
        return [{error:"cancelled"}];
      }
      guard();
      request={op,to,subject,text,sentFolder:value.sentFolder};
      if(file){
        const clean=await externalAttachment(msg,file,guard);
        if(!clean)return [{error:"blocked"}];
        const bytes=ChromeUtils.base64URLEncode(clean.bytes,{pad:true}).replace(/-/g,"+").replace(/_/g,"/");
        request.file={kind:clean.kind,bytes};
      }
      submitted=true;
    }
    const result=await mailProcess(session,request,guard);
    guard();
    if(result.error){
      if(op==="open"||result.error==="auth"||result.error==="tls")closeExternalMail(session);
      return [{error:result.error}];
    }
    if(op==="part"){
      const bytes=ChromeUtils.base64URLDecode(result.bytes.replace(/\+/g,"-").replace(/\//g,"_"),{padding:"ignore"});
      const clean=await externalAttachment(msg,{kind:result.kind,bytes},guard);
      return [clean??{error:"blocked"}];
    }
    if(op==="open")return [{...result,session:session.id,expires:session.expires}];
    return [result];
  }catch{
    closeExternalMail(session);
    return [{error:submitted?"uncertain":"closed"}];
  }finally{
    session.busy=false;
  }
}

// Only a foreground trusted click may request the system's current-user fingerprint check.
// Retain a random factor only in this window. Never receive fingerprint data or a username.
const fingerprints=new WeakMap();
let checkingFinger=false;
async function localFingerprint(msg,changes) {
  const panel=msg.target,win=panel.ownerDocument.defaultView;
  const {inner,gesture}=msg.data;
  const {op,key}=changes?.[0]??{};
  function check(){
    if(!voiceReady(msg)||gesture!==true||Services.focus.activeWindow!==win||securityBusy||securityFailed||
       passwordChange||privateSession||stopping||!hasAccountRecord()||readPolicy()?.panic)throw Error();
  }
  check();
  const prior=fingerprints.get(panel);
  if(checkingFinger||changes.length!==1||!(op==="add"&&key===""||op==="read"&&prior?.inner===inner&&
      key===prior.id&&Date.now()<prior.until))throw Error();
  checkingFinger=true;
  try{
    const {Subprocess}=ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
    const proc=await Subprocess.call({command:"/usr/bin/fprintd-verify",arguments:[],
      environment:{LANG:"C",LC_ALL:"C",PATH:"/usr/bin:/bin"},environmentAppend:false});
    let timedOut=false;
    const timer=setTimeout(()=>{timedOut=true;void proc.kill();},20000);
    try{
      await proc.stdin.close();
      let line="",chunk;
      while((chunk=await proc.stdout.readString())){
        line+=chunk;
        if(line.length>4096)throw Error();
      }
      if((await proc.wait()).exitCode!==0||timedOut||!/^Verify result: verify-match \(done\)\r?$/m.test(line))throw Error();
      check();
      if(op==="add"){
        const bytes=win.crypto.getRandomValues(new Uint8Array(64));
        const id=ChromeUtils.base64URLEncode(bytes.slice(0,32).buffer,{pad:false});
        fingerprints.set(panel,{id,bytes,inner,until:Date.now()+8*3600000});
      }
      return [fingerprints.get(panel).bytes.slice().buffer];
    }finally{clearTimeout(timer);await proc.kill();}
  }finally{checkingFinger=false;}
}

// Список доменов живёт только в сеансе. Текст сайта никогда не вставляется в DOM сайта.
const torDesks=new Map();
function dropTorDesks(panel){
  for(const [owner,desk] of torDesks)if(!panel||panel===owner)desk.destroy();
}
function publicHost(host){
  return typeof host==="string"&&host.length<=253&&
    /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$/.test(host) &&
    !/(?:^|\.)(?:localhost|local|internal|intranet|onion|alt|arpa|test|invalid|lan|home|i2p)$/.test(host);
}
function torAddress(raw){
  if(typeof raw!=="string"||raw.length>2048||!/^https:\/\/[a-z0-9.-]+(?:[/?#]|$)/.test(raw)||/[^\x21-\x7e]|\\/.test(raw))throw Error();
  const uri=Services.io.newURI(raw);
  if(!uri.schemeIs("https")||uri.userPass||uri.port!==-1||!publicHost(uri.asciiHost))throw Error();
  return uri;
}
function ensureProxy(){
  const prefs=Services.prefs;
  if(prefs.getIntPref("network.proxy.type")!==1||prefs.getStringPref("network.proxy.socks")!=="127.0.0.1"||
     prefs.getIntPref("network.proxy.socks_port")!==(Services.appinfo.OS==="WINNT"?9150:9050)||prefs.getIntPref("network.proxy.socks_version")!==5||
     !prefs.getBoolPref("network.proxy.socks_remote_dns")||prefs.getStringPref("network.proxy.ssl","")||
     prefs.getStringPref("network.proxy.http","")||prefs.getBoolPref("network.proxy.failover_direct",false)||
     prefs.getStringPref("network.proxy.no_proxies_on","").split(/[\s,]+/).some(x=>!["","localhost","127.0.0.1","::1","[::1]"].includes(x)))throw Error();
}
function webReady(){
  if(Services.appinfo.OS!=="WINNT")return true;
  const {TorConnect,TorConnectStage}=ChromeUtils.importESModule("moz-src:///toolkit/modules/TorConnect.sys.mjs");
  return TorConnect.enabled && TorConnect.stageName===TorConnectStage.Bootstrapped;
}
function showConnection(win){
  const gb=win.gBrowser;
  const tab=gb.tabs.find(t=>t.linkedBrowser.currentURI?.spec?.startsWith("about:torconnect"));
  if(tab)gb.selectedTab=tab;
  else win.openTrustedLinkIn("about:torconnect","tab",{allowInheritPrincipal:false});
}
// В памяти только последнее подтверждённое назначение. При возврате в приложение,
// закрытии вкладки или смене контекста ожидающий переход утрачивает силу.
function waitForWeb(win,panel,resume){
  showConnection(win);
  const tab=win.gBrowser.selectedTab, toggle=win.document.getElementById("altnet-workspace-toggle");
  if(!panel.parentElement.hidden)toggle?.doCommand();
  let timer,finished=false;
  const expires=Date.now()+180000;
  function cancel(){
    if(finished)return;
    finished=true;
    win.clearTimeout(timer);
    toggle?.removeEventListener("command",cancel);
    tab?.removeEventListener("TabClose",cancel);
  }
  function check(){
    if(finished)return;
    if(Date.now()>=expires||!panel.parentElement.hidden||win.closed)return cancel();
    try{
      if(webReady()){
        if(Services.focus.activeWindow===win){cancel();resume();return;}
      }
      timer=win.setTimeout(check,350);
    }catch{cancel();}
  }
  toggle?.addEventListener("command",cancel);
  tab?.addEventListener("TabClose",cancel);
  timer=win.setTimeout(check,350);
  return cancel;
}
export function fromAltNetHome(win,term){
  const panel=win.document.getElementById("altnet-workspace-client");
  const inner=panel?.browsingContext?.currentWindowGlobal?.innerWindowId;
  if(!panel?.parentElement.hidden||typeof term!=="string"||!term.trim()||term.length>2048||/[\x00-\x1f\x7f\\]/.test(term))throw Error();
  const q=term.trim();
  let key;
  if(/^https:\/\//i.test(q))key=q;
  else if(/^[^\s/]+\.[^\s/?#]+(?:[/?#]|$)/u.test(q))key="https://"+q;
  else{
    if(/[:@/#]|(?:^|[^a-z0-9])(?:b[a-z2-7]{40,}|Qm[1-9A-HJ-NP-Za-km-z]{44})\b|\.(?:alt|onion|local|internal|lan)\b/i.test(q)
      ||q.length>256||/^\d+(?:\.\d+)*$/.test(q))throw Error();
    key="https://duckduckgo.com/?q="+encodeURIComponent(q);
  }
  if(!/^https:\/\/[^/@:?#\\]+(?:[/?#]|$)/i.test(key)||/\s/u.test(key))throw Error();
  key=Services.io.newURI(key).asciiSpec;
  return torDesk({target:panel,data:{inner,gesture:true}},[{op:"start",key}])[0];
}
function torDesk(msg,changes){
  const panel=msg.target,win=panel.ownerDocument.defaultView,inner=msg.data.inner;
  const valid=()=>{
    if((Services.appinfo.OS==="WINNT"?!securityPanels.has(panel):Services.appinfo.OS!=="Linux"||owners.get(win)!==panel)||!securityOwner(panel,inner)||
      confirmedViewerProfile()!=="anon"||passwordChange||stopping||
      (protectedRows(localDatabase())&&(!privateSession?.vault||privateSession.panel!==panel||privateSession.inner!==inner||privateSession.revision!==readPolicy().revision)))throw Error();
    ensureProxy();
    if(!ChromeUtils.importESModule("resource://gre/modules/PrivateBrowsingUtils.sys.mjs").PrivateBrowsingUtils.isWindowPrivate(win))throw Error();
  };
  valid();
  if(!Array.isArray(changes)||changes.length!==1)throw Error();
  const {op,key,value}=changes[0];
  if(op!=="read"&&op!=="put"&&(msg.data.gesture!==true||Services.focus.activeWindow!==win))throw Error();
  if(Services.appinfo.OS==="WINNT" && ["connect","status","bridges"].includes(op)){
    const ready=webReady();
    if(op==="status")return [ready];
    if(op==="bridges")win.openPreferences("paneConnection");
    else if(!ready)showConnection(win);
    if(!panel.parentElement.hidden)win.document.getElementById("altnet-workspace-toggle")?.doCommand();
    return [true];
  }
  if(torDesks.get(panel)?.inner!==inner)dropTorDesks(panel);
  if(!torDesks.has(panel)){
    if(op==="put")throw Error();
    torDesks.set(panel,createTorDesk(win,panel,inner,valid));
  }
  return [torDesks.get(panel).command(op,key,value)];
}

function openTorBrowser(win,panel,tracked,uri){
  const gb=win.gBrowser;
  const principal=Services.scriptSecurityManager.createNullPrincipal({});
  const tab=gb.addTab("about:blank",{triggeringPrincipal:principal,inBackground:false});
  const b=tab.linkedBrowser;
  tracked.add(b);
  try{
    gb.selectedTab=tab;
    b.loadURI(uri,{triggeringPrincipal:principal,allowInheritPrincipal:false});
    if(!panel.parentElement.hidden)win.document.getElementById("altnet-workspace-toggle")?.doCommand();
  }catch(e){tracked.delete(b);gb.removeTab(tab,{skipSessionStore:true});throw e;}
}
function createTorDesk(win,panel,inner,valid){
  const doc=win.document,gb=win.gBrowser,tracked=new Set(),rules=new Map(),denied=new Map();
  let active,job,cancelWait,dead=false,remember=false,language="off",log=[];
  const data=b=>b?.browsingContext?.currentWindowGlobal;
  const eligible=(b,id)=>{
    if(dead||!tracked.has(b)||!id||id!==data(b)?.innerWindowId||b!==gb.selectedBrowser)throw Error();
    valid();
    const principal=data(b).documentPrincipal;
    const uri=torAddress(b.currentURI.spec);
    if(!principal?.isContentPrincipal||principal.originNoSuffix!=="https://"+uri.asciiHost||
      !principal.originAttributes.privateBrowsingId)throw Error();
    return {host:uri.asciiHost,principal};
  };
  const make=(tag,style,label)=>{
    const el=doc.createElementNS("http://www.w3.org/1999/xhtml",tag);
    el.style.cssText=style;
    if(label)el.textContent=label;
    return el;
  };
  const card=make("div","position:fixed;z-index:5;box-sizing:border-box;overflow:auto;max-height:68vh;border:1px solid #536368;border-radius:15px;padding:12px;background:#1a2228;color:#edf4f5;box-shadow:0 10px 32px #0005;font:14px/1.5 system-ui;display:none");
  card.id="altnet-tor-reader";
  const bar=make("div","display:flex;align-items:center;gap:8px;flex-wrap:wrap");
  const status=make("strong","color:#c5ed97;overflow-wrap:anywhere;flex:1");
  const body=make("div","background:#222e36;border-radius:10px;margin-top:8px;padding:12px;max-height:38vh;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;font-size:16px;user-select:text;unicode-bidi:plaintext");
  body.setAttribute("role","status");
  const settings=make("div","display:none;line-height:1.5;padding-top:12px");
  function button(label,fn,parent=bar){
    const el=make("button","font:inherit;border:0;border-radius:8px;padding:6px 10px;color:#edfff8;background:#32434b;cursor:pointer",label);
    el.type="button";el.addEventListener("click",event=>{
      if(!event.isTrusted||!active)return;
      try{eligible(active.b,active.id);fn(el);}catch{status.textContent="Действие недоступно";}
    });
    parent.append(el);return el;
  }
  bar.append(status);
  button("На русский",()=>translate("ru"));
  button("На английский",()=>translate("en"));
  button("Права",()=>{settings.style.display=settings.style.display==="none"?"block":"none";permissions();});
  button("Оригинал",()=>{cancel();body.textContent="";body.style.display=settings.style.display="none";status.textContent=active.host;});
  button("×",()=>{cancel();compact(true);}).setAttribute("aria-label","Свернуть панель перевода");
  const handle=button("Перевод и права",()=>compact(false),card);
  handle.style.color="#c5ed97";
  function compact(mini){
    body.textContent="";
    bar.style.display=mini?"none":"flex";
    settings.style.display=body.style.display="none";
    handle.style.display=mini?"block":"none";
    card.style.padding=mini?"3px":"12px";
    resize();
  }
  card.append(bar,settings,body);
  doc.documentElement.append(card);
  function resize(){
    if(!active)return;
    const rect=active.b.getBoundingClientRect();
    card.style.width=Math.max(0,Math.min(bar.style.display==="none"?175:620,rect.width-28))+"px";
    card.style.right=Math.max(12,win.innerWidth-rect.right+12)+"px";
    card.style.bottom=Math.max(12,win.innerHeight-rect.bottom+12)+"px";
    card.style.display=rect.width>160&&!doc.fullscreenElement?"block":"none";
  }
  function show(text){
    body.textContent=text;body.scrollTop=0;body.style.display=text?"block":"none";resize();
  }
  function cancel(){
    if(!job)return;
    clearTimeout(job.timer);job=null;
    try{panel.messageManager.sendAsyncMessage("AltNet:TorTranslate",{inner});}catch{}
  }
  function hide(){
    cancel();active=null;card.style.display=settings.style.display="none";
    settings.replaceChildren();body.textContent=status.textContent="";
  }
  function permissions(){
    const {host,principal}=eligible(active.b,active.id);
    settings.replaceChildren(make("div","color:#c7d6db;margin-bottom:10px","Дополнительные запреты действуют до конца сеанса. Снять их можно только до уровня защиты Tor."));
    for(const [key,name] of [["camera","Камера"],["microphone","Микрофон"],["geo","Геопозиция"],["desktop-notification","Уведомления"]]){
      const token=principal.origin+" "+key,pm=Services.perms,perm=pm.getPermissionObject(principal,key,true);
      const row=make("div","display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:5px 0;border-top:1px solid #40505a;line-height:1.45");
      row.append(make("span","flex:1",name));
      const own=denied.get(token);
      if(own&&ours(own)){
        button("Снять запрет AltNet",()=>{restore(own);denied.delete(token);permissions();},row);
      }else if(perm||pm.testPermissionFromPrincipal(principal,key)===pm.DENY_ACTION){
        row.append(make("span","",perm?.capability===pm.ALLOW_ACTION?"Задано в Tor":"Ограничено Tor"));
      }else{
        button("Запретить",()=>{
          const now=eligible(active.b,active.id);
          if(!now.principal.equals(principal)||denied.size>=128||pm.getPermissionObject(principal,key,true))throw Error();
          pm.addFromPrincipal(principal,key,pm.DENY_ACTION,pm.EXPIRE_SESSION);
          const item={principal,key,stamp:pm.getPermissionObject(principal,key,true)?.modificationTime};
          if(!ours(item))throw Error();
          denied.set(token,item);permissions();
        },row);
      }
      settings.append(row);
    }
    button(rules.get(host)==="skip"?"Разрешить автоперевод":"Не переводить автоматически",()=>{
      rule(host,rules.get(host)==="skip"?"default":"skip");permissions();
    },settings);
  }
  function ours(item){
    const p=Services.perms.getPermissionObject(item.principal,item.key,true);
    return p&&p.capability===Services.perms.DENY_ACTION&&p.expireType===Services.perms.EXPIRE_SESSION&&p.modificationTime===item.stamp;
  }
  function restore(item){if(ours(item))Services.perms.removeFromPrincipal(item.principal,item.key);}
  function rule(host,value){
    if(!publicHost(host)||!["default","skip","block"].includes(value))throw Error();
    if(value==="default")rules.delete(host);
    else{if(!rules.has(host)&&rules.size>=128)throw Error();rules.set(host,value);}
    if(active?.host===host&&value!=="default"){cancel();show("");}
  }
  function translate(lang){
    const {b,id}=active;
    eligible(b,id);cancel();
    const token=Services.uuid.generateUUID().toString();
    job={token,b,id,lang,timer:setTimeout(()=>{if(job?.token===token){cancel();show("Перевод недоступен. Оригинал сохранён.");}},65000)};
    show("Переводим на устройстве…");
    b.messageManager.sendAsyncMessage("AltNet:TorRead",{token,id,lang});
  }
  function receive(msg){
    if(!job||job.b!==msg.target||job.token!==msg.data?.token||job.id!==msg.data?.id||job.sent)return;
    try{
      eligible(job.b,job.id);
      const rows=msg.data.rows;
      if(!Array.isArray(rows)||rows.length>600||rows.some(t=>typeof t!=="string"||t.length>1200)||rows.join("").length>48000)throw Error();
      job.sent=true;
      panel.messageManager.sendAsyncMessage("AltNet:TorTranslate",{inner,token:job.token,lang:job.lang,rows});
    }catch{cancel();show("Страница недоступна для перевода.");}
  }
  const seen=new WeakMap();
  function visit(b,id,record){
    if(!tracked.has(b)||!id||id!==data(b)?.innerWindowId)return;
    try{
      const host=torAddress(b.currentURI.spec).asciiHost;
      valid();
      if(record&&remember&&seen.get(b)!==id&&data(b).documentPrincipal.originNoSuffix==="https://"+host){
        log=[{host,at:Date.now()},...log.filter(e=>e.host!==host)].slice(0,100);seen.set(b,id);
      }
      if(b!==gb.selectedBrowser||active?.id===id&&active.b===b)return;
      eligible(b,id);hide();active={b,id,host};status.textContent=host;compact(language==="off"||rules.has(host));
      if(language!=="off"&&!rules.has(host))translate(language);
    }catch{if(b===gb.selectedBrowser)hide();}
  }
  const ready=msg=>visit(msg.target,msg.data?.id,true);
  function select(){
    hide();
    const b=gb.selectedBrowser;
    if(tracked.has(b)&&!b.webProgress?.isLoadingDocument)visit(b,data(b)?.innerWindowId,false);
  }
  function close(event){
    const b=event.target.linkedBrowser;
    if(!tracked.has(b))return;
    // Удаление вручную также не оставляет адрес для повторного открытия через меню Gecko.
    if(event.detail&&!event.detail.adoptedBy)event.detail.skipSessionStore=true;
    if(active?.b===b)hide();
    tracked.delete(b);
  }
  const progress={onLocationChange(b,wp){
    if(!tracked.has(b)||!wp?.isTopLevel)return;
    if(active?.b===b&&active.id!==data(b)?.innerWindowId)hide();
  }};
  const check={observe(subject){
    const channel=subject.QueryInterface(Ci.nsIHttpChannel);
    const b=channel.loadInfo?.browsingContext?.top?.embedderElement;
    if(!tracked.has(b))return;
    try{
      ensureProxy();
      const host=torAddress(channel.URI.spec).asciiHost;
      if(rules.get(host)==="block")throw Error();
    }catch{channel.cancel(Cr.NS_ERROR_ABORT);}
  }};
  function changed(){try{ensureProxy();}catch{destroy();}}
  function destroy(){
    if(dead)return;
    dead=true;cancelWait?.();torDesks.delete(panel);hide();card.remove();
    Services.mm.removeMessageListener("AltNet:TorReady",ready);
    Services.mm.removeMessageListener("AltNet:TorRows",receive);
    gb.tabContainer.removeEventListener("TabSelect",select);
    win.removeEventListener("TabClose",close,true);
    gb.removeTabsProgressListener(progress);
    win.removeEventListener("resize",resize);
    doc.removeEventListener("fullscreenchange",resize);
    Services.obs.removeObserver(check,"http-on-modify-request");
    Services.prefs.removeObserver("network.proxy.",changed);
    for(const item of denied.values())try{restore(item);}catch{}
    for(const b of tracked)try{
      const tab=gb.getTabForBrowser(b);
      if(tab){b.stop();gb.removeTab(tab,{animate:false,skipPermitUnload:true,skipSessionStore:true});}
    }catch{}
    denied.clear();tracked.clear();log=[];rules.clear();
  }
  function command(op,key,value){
    if(dead)throw Error();
    if(op==="put"){
      if(!job||!job.sent||key!==job.token)throw Error();
      eligible(job.b,job.id);clearTimeout(job.timer);job=null;
      show(value===null?"Не удалось перевести страницу. Доступен оригинал.":
        typeof value==="string"&&value.length<=110000?value||"Текста для перевода не найдено.":"Текст слишком большой.");
      return true;
    }
    if(op==="start"){
      const uri=torAddress(key);
      const allowed=()=>!dead&&rules.get(uri.asciiHost)!=="block"&&tracked.size<24;
      if(!allowed())throw Error();
      cancelWait?.();
      if(webReady())openTorBrowser(win,panel,tracked,uri);
      else cancelWait=waitForWeb(win,panel,()=>{
        valid();
        if(allowed())openTorBrowser(win,panel,tracked,uri);
      });
      return true;
    }
    if(op==="configure"&&key==="history"&&typeof value==="boolean"){remember=value;if(!value)log=[];}
    else if(op==="configure"&&key==="language"&&["ru","en","off"].includes(value))language=value;
    else if(op==="configure"&&key==="rule")rule(value?.host,value?.action);
    else if(op==="delete"&&key==="history"&&(value===""||publicHost(value)))log=log.filter(row=>value&&row.host!==value);
    else if(op==="stop"&&key==="reset"){destroy();return true;}
    else if(op!=="read"||key!=="state")throw Error();
    return {remember,language,log,rules:Array.from(rules),count:tracked.size};
  }
  Services.mm.addMessageListener("AltNet:TorReady",ready);
  Services.mm.addMessageListener("AltNet:TorRows",receive);
  gb.tabContainer.addEventListener("TabSelect",select);
  win.addEventListener("TabClose",close,true);
  gb.addTabsProgressListener(progress);
  win.addEventListener("resize",resize);
  doc.addEventListener("fullscreenchange",resize);
  Services.obs.addObserver(check,"http-on-modify-request");
  Services.prefs.addObserver("network.proxy.",changed);
  return {inner,command,destroy};
}

// Только явный переход из доверенной панели в обычную вкладку системного Tor.
// Частный SOCKS профиля, рассчитанный на onion, не является выходом в интернет.
function mediaTab(msg,changes){
  const panel=msg.target,win=panel.ownerDocument.defaultView;
  if(Services.appinfo.OS!=="Linux"||msg.data.gesture!==true||Services.focus.activeWindow!==win||
      owners.get(win)!==panel||confirmedViewerProfile()!=="anon"||!securityOwner(panel,msg.data.inner)||
      !Array.isArray(changes)||changes.length!==1||changes[0]?.op!=="start")throw Error();
  const url=changes[0].key;
  if(typeof url!=="string"||url.length>320||!/^[!-~]+$/.test(url)||
      !/^https:\/\/(?:www\.youtube\.com\/(?:watch\?v=[\w-]{11})?|www\.tiktok\.com\/(?:@[\w.-]{1,48}\/video\/\d{8,26})?|soundcloud\.com\/(?:[\w-]{1,100}\/(?:sets\/)?[\w-]{1,140})?|www\.twitch\.tv\/(?:videos\/\d{1,20}|[\w]{2,36})?|vkvideo\.ru\/(?:video-?\d+_\d+)?|music\.yandex\.ru\/(?:album\/\d+(?:\/track\/\d+)?)?)$/.test(url))throw Error();
  return torDesk(msg,changes);
}

const listenRecords = async msg => {
  const inner = msg.data?.inner, id = msg.data?.id;
  if (!Number.isSafeInteger(id)) return;
  let reply = {inner,id,ok:false};
  try {
    const role = scope(msg);
    const { bucket, changes } = msg.data;
    if (role === "panel" && bucket === "altnet-account-v1") {
      // The slot is opaque: only an unchanged vault AND unchanged contact book,
      // with separately sealed reputation on both sides, can retain a call.
      // This synchronous read and CAS run without yielding to another handler.
      const before = changes?.[0]?.op === "put" ? accountOperation([{op:"read",key:"current"}])[0] : null;
      reply = {inner,id,ok:true,value:accountOperation(changes)};
      if (changes[0]?.op === "put" && reply.value[0] === true) {
        const {expected,next} = changes[0].value ?? {};
        if (!before || before.revision !== expected || !encryptedAccountField(before.reputation) || !encryptedAccountField(next.reputation) ||
            before.vault !== next.vault || before.book !== next.book) {closeExternalMail();voice.release(); closeAir();}
      }
    } else if (role === "panel" && bucket === "local-fingerprint") {
      reply = {inner,id,ok:true,value:await localFingerprint(msg,changes)};
    } else if (role === "panel" && bucket === "name-registry") {
      reply = {inner,id,ok:true,value:await nameRegistryCommand(msg,changes)};
    } else if (role === "panel" && bucket === "external-mail") {
      throw Error("Internal mail only");
    } else if (role === "panel" && bucket === "bridge-settings") {
      reply = {inner,id,ok:true,value:await bridgeSettings(msg,changes)};
    } else if (role === "panel" && bucket === "tor-replica-settings") {
      reply = {inner,id,ok:true,value:await torReplicaSettings(msg,changes)};
    } else if (role === "panel" && bucket === "contact-attachments") {
      reply = {inner,id,ok:true,value:await contactAttachment(msg,changes)};
    } else if (role === "panel" && bucket === "message-capture") {
      reply = {inner,id,ok:true,value:await messageCapture(msg,changes)};
    } else if (role === "panel" && bucket === "document-cdr") {
      reply = {inner,id,ok:true,value:await documentCdr(msg,changes)};
    } else if (role === "panel" && bucket === "tor-sites") {
      reply={inner,id,ok:true,value:torDesk(msg,changes)};
    } else if (role === "panel" && bucket === "media-tab") {
      reply={inner,id,ok:true,value:mediaTab(msg,changes)};
    } else if (role === "panel" && bucket === "movie-encoder") {
      reply = {inner,id,ok:true,value:await movieEncode(msg,changes)};
    } else if (role === "panel" && bucket === "media-storage") {
      reply = {inner,id,ok:true,value:await mediaStorage(msg,changes)};
    } else if (role === "panel" && bucket === "replica-settings") {
      reply = {inner,id,ok:true,value:await replicaSettings(msg,changes)};
    } else if (role === "panel" && bucket === "site-publication") {
      reply = {inner,id,ok:true,value:await publication(msg,changes)};
    } else if (role && bucket === "site-transport") {
      reply = {inner,id,ok:true,value:await fetchSite(msg,role,changes)};
    } else {
    if (!role || !BUCKETS.has(bucket) || bucket === "localStorage" || !Array.isArray(changes)) throw new Error();
    if (role === "viewer" && (bucket === "altnet-sitebuilder-drafts" || changes.some(item => item?.op !== "read"))) throw new Error();
    if(bucket==="altnet-offline-audio"){
      const profile=confirmedViewerProfile();
      if(role!=="panel"||!profile||!securityOwner(msg.target,inner)||changes.length>12||
         changes.some(i=>!i||!["put","add","read","delete"].includes(i.op)||typeof i.key!=="string"||
           !i.key.startsWith(profile+":")||!/^(fast|anon):[0-9a-f]{64}$/.test(i.key)))throw Error();
    }
    if(bucket===CAR_BUCKET && changes.some(i=>i?.op==="metadata")){
      const profile=confirmedViewerProfile();
      if(role!=="panel"||!profile||!securityOwner(msg.target,inner)||changes.length!==1||
          changes[0].key!=="profile:"+profile+":")throw Error();
    }
    const value = await workspaceRecordBatch(msg.target.ownerDocument.defaultView,bucket,changes);
    reply = {inner,id,ok:true,value};
    }
  } catch { /* закрытый документ или отклонённая транзакция */ }
  if (scope(msg)) msg.target.messageManager?.sendAsyncMessage("AltNet:RecordsReply",reply);
};

export function bindWorkspaceRecords(window, panel) {
  const unbindSecurity=bindSecurity(panel);
  const policyFrame="moz-src:///browser/components/abouttor/AccountRecordsFrame.js";
  panel.messageManager.loadFrameScript(policyFrame,true);
  owners.set(window,panel);
  panels.add(panel);
  const closeVoice = () => {if(movieJob?.panel===panel)stopMovie(movieJob);voice.release(panel); closeAir(panel);};
  const visibility = new window.MutationObserver(() => {
    if (!panel.isConnected || panel.parentElement.hidden) closeVoice();
  });
  visibility.observe(panel.parentElement, { attributes: true, attributeFilter: ["hidden"] });
  panel.addEventListener("oop-browser-crashed", closeVoice);
  window.addEventListener("unload", closeVoice);
  if (!frameUsers++) {
    Services.mm.addMessageListener("AltNet:Local",listenLocal);
    Services.mm.addMessageListener("AltNet:Records",listenRecords);
    Services.mm.addMessageListener("AltNet:VoiceAccess",voiceAccess);
    Services.mm.addMessageListener("AltNet:Voice",listenVoice);
    Services.mm.addMessageListener("AltNet:VoiceDetach",detachVoice);
    Services.mm.loadFrameScript(FRAME,true);
  }
  return () => {
    unbindSecurity();
    panel.messageManager?.removeDelayedFrameScript(policyFrame);
    closeVoice();
    visibility.disconnect();
    panel.removeEventListener("oop-browser-crashed", closeVoice);
    window.removeEventListener("unload", closeVoice);
    panels.delete(panel);
    owners.delete(window);
    if (!--frameUsers) {
      Services.mm.removeDelayedFrameScript(FRAME);
      Services.mm.removeMessageListener("AltNet:Local",listenLocal);
      Services.mm.removeMessageListener("AltNet:Records",listenRecords);
      Services.mm.removeMessageListener("AltNet:VoiceAccess",voiceAccess);
      Services.mm.removeMessageListener("AltNet:Voice",listenVoice);
      Services.mm.removeMessageListener("AltNet:VoiceDetach",detachVoice);
      if (localDb) { localDb.asyncClose(); localDb=null; }
    }
  };
}
