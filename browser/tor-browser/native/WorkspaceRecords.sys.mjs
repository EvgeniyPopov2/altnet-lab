/* Хранилище приложения принадлежит нативному окну. Обычные вкладки к нему не подключаются. */
import { setTimeout, clearTimeout } from "resource://gre/modules/Timer.sys.mjs";
import { createVoiceSession } from "moz-src:///browser/components/abouttor/VoiceSession.sys.mjs";
const BUCKETS = new Set(["localStorage", "altnet-published-sites", "altnet-ipfs-site-cache", "altnet-sitebuilder-drafts"]);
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

// Только для доверенного владельца. Не экспортировать функцию сайту или через общий обработчик IPC.
export async function workspaceRecordBatch(window, bucket, changes) {
  if (!Array.isArray(changes) || !changes.length || changes.length > 10000) throw new Error("Некорректная операция");
  for (const item of changes) {
    if (!item || !["read", "add", "put", "delete", "metadata"].includes(item.op)) throw new Error("Некорректная запись");
    keyFor(bucket, item.key);
    if (item.op === "metadata" && (bucket !== "altnet-published-sites" || item.key !== "meta:")) throw new Error("Недоступно");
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
        const key = keyFor(bucket, item.key);
        if (item.op === "read") {
          const req = store.get(key);
          req.onsuccess = () => { results[index] = req.result; };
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
function localOperation(role, op, name, value) {
  if (role === "viewer" && (op !== "get" || typeof name !== "string" || !name.startsWith("altnet.sites.published."))) throw new Error("Недоступно");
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

export function selectedProfile() {
  return localOperation("panel", "get", "altnet.profile.v1") === "fast" ? "fast" : "anon";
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
const airOps = new Set(["airEndpoint","airEnable","airCreate","airAdd","airAccept","airDecline","airLeave","airMute","airPoll","airNoise","airTrackOpen","airTrackPush","airTrackPoll","airTrackStop","airCameraOn","airCameraOff","airVideoFrames","airPresented","airReadMissed","airEntryStatus","airEntryStart","airEntryStop","airLinkCreate","airLinkRedeem","airLinkRoute","airLinkApprove","airLinkCancel","airNetworkInvite","airNetworkJoin","airNetworkDecline","airSkipUpdate","airClose"]);
const anonymousOps = new Set(["anonCreate","anonJoin","anonApprove","anonMicOn","anonMicOff","anonPoll","anonLeave"]);
let air;
function closeAir(panel, inner) {
  if (!air || (panel && (air.panel !== panel || (inner !== undefined && air.inner !== inner)))) return;
  const prev=air;
  air=null;
  clearTimeout(prev.timer);
  if (prev.proc) void prev.proc.kill(1200).catch(()=>{});
}
async function airCommand(msg, op, raw) {
  const panel=msg.target, inner=msg.data.inner;
  const anonymous=anonymousOps.has(op);
  const profile=anonymous?"anon":"fast";
  if (!voiceReady(msg,profile) || (!anonymous && (!hasAccountRecord() || !airOps.has(op))) ||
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
    if (result.value && Object.hasOwn(result.value,"room")) current.active=!!result.value.room;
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
    if ((["anonCreate","anonJoin","anonApprove","anonMicOn","join","dial","listen","accept","airCreate","airAdd","airAccept","airUnmute","airTrackOpen","airCameraOn","airEntryStart","airEntryStop","airLinkCreate","airLinkRedeem","airLinkRoute","airLinkApprove","airLinkCancel","airNetworkInvite","airNetworkJoin","airNetworkDecline"].includes(op) || (op === "mute" && muted === false)) &&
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
  if (voiceAccess(msg)) panel.messageManager?.sendAsyncMessage("AltNet:VoiceReply", reply);
}
function detachVoice(msg) {
  if (panels.has(msg.target) && Number.isSafeInteger(msg.data?.inner)) {voice.release(msg.target, msg.data.inner); closeAir(msg.target,msg.data.inner);}
}
function pausePublication(enabled) {
  const dir = Services.dirsvc.get("Home", Ci.nsIFile).clone();
  for (const part of [".local","share","altnet","published-car"]) dir.append(part);
  if (!dir.isDirectory()) return;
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
async function replicaSettings(msg, changes) {
  if (owners.get(msg.target.ownerDocument.defaultView)!==msg.target) throw new Error();
  if (scope(msg)!=="panel" || Services.appinfo.OS!=="Linux" || selectedProfile()!=="fast" ||
      localOperation("panel","get","altnet.panic.v1")==="1" || !Array.isArray(changes) || changes.length!==1) throw new Error();
  const {op,key,value}=changes[0];
  if(!["status","configure","pin","unpin"].includes(op) || (op!=="status" &&
      (!msg.data.gesture || Services.focus.activeWindow!==msg.target.ownerDocument.defaultView))) throw new Error();
  const args=[op];
  if(op==="configure"){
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
    if(op==="pin") await proc.stdin.write(value);
    await proc.stdin.close();
    let result="",chunk;
    while((chunk=await proc.stdout.readString())){result+=chunk;if(result.length>24576)throw new Error();}
    if((await proc.wait()).exitCode!==0 || scope(msg)!=="panel" || selectedProfile()!=="fast") throw new Error();
    return [JSON.parse(result)];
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

let reads = 0;
async function fetchSite(msg, role, changes) {
  if (Services.appinfo.OS !== "Linux" || !["panel","viewer"].includes(role) ||
      !Array.isArray(changes) || changes.length !== 1 || reads >= 2) throw new Error("Маршрут недоступен");
  const { profile, cid, onion = "" } = changes[0];
  if (localOperation("panel","get","altnet.panic.v1") === "1" || profile !== selectedProfile() || !/^b[a-z2-7]{40,119}$/.test(cid) ||
      (profile === "anon" ? !/^[a-z2-7]{56}\.onion$/.test(onion) : onion !== "")) throw new Error("Некорректный маршрут");
  if (role === "viewer") {
    const uri = msg.target.browsingContext.currentWindowGlobal.documentURI.spec;
    const params = new URLSearchParams(uri.split("?")[1]);
    const address = params.get("address");
    if ((params.get("profile") ?? "anon") !== profile ||
        (profile === "anon" ? address !== `alt://onion/${onion}/${cid}` :
          !(address === `ipfs://${cid}` || address?.startsWith(`ipfs://${cid}/`) || address?.startsWith(`ipfs://${cid}#`)))) throw new Error("Адрес вкладки изменился");
  }
  const { Subprocess } = ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
  const script = PathUtils.join(Services.dirsvc.get("GreD", Ci.nsIFile).path, "altnet-linux", "site_transport.py");
  let proc, timer;
  reads++;
  try {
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
function accountOperation(changes) {
  if (!Array.isArray(changes) || changes.length !== 1 || changes[0]?.key !== "current") throw new Error();
  const {op, value} = changes[0];
  if (op !== "read" && op !== "put") throw new Error();
  const db = localDatabase();
  db.executeSimpleSQL("CREATE TABLE IF NOT EXISTS account_v1 (slot INTEGER PRIMARY KEY CHECK(slot=1), revision INTEGER NOT NULL, vault TEXT NOT NULL, book TEXT NOT NULL)");
  if (op === "read") {
    const read = db.createStatement("SELECT revision,vault,book FROM account_v1 WHERE slot=1");
    try {
      if (!read.executeStep()) return [null];
      const {revision,vault,book} = read.row;
      return [{revision,vault,book}];
    } finally { read.finalize(); }
  }
  const {expected,next} = value ?? {};
  const encrypted = item => typeof item === "string" && item.length <= 8*1024*1024 && /^[\w-]+\.[\w-]*\.[\w-]+\.[\w-]+\.[\w-]+$/.test(item);
  if (!Number.isSafeInteger(expected) || expected < 0 || !Number.isSafeInteger(next?.revision) || next.revision !== expected+1 ||
      !encrypted(next.vault) || !encrypted(next.book) || localOperation("panel","get","altnet.panic.v1") === "1") throw new Error();
  // Either write statement can affect exactly one row. No previous revision is overwritten on conflict.
  const write = db.createStatement(expected === 0
    ? "INSERT OR IGNORE INTO account_v1(slot,revision,vault,book) VALUES (1,:revision,:vault,:book)"
    : "UPDATE account_v1 SET revision=:revision,vault=:vault,book=:book WHERE slot=1 AND revision=:expected");
  try {
    if (expected !== 0) write.params.expected = expected;
    write.params.revision = next.revision; write.params.vault = next.vault; write.params.book = next.book;
    write.execute();
    return [db.affectedRows === 1];
  } finally { write.finalize(); }
}
function hasAccountRecord() {
  // Do not return false for an unavailable database, unsupported schema, or failed key access.
  const db = localDatabase();
  if (!db.tableExists("account_v1")) return false;
  const read = db.createStatement("SELECT revision FROM account_v1 WHERE slot=1");
  try { return read.executeStep(); } finally { read.finalize(); }
}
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
  mm.addMessageListener("AltNet:Account",receive);
  mm.loadFrameScript(frame,true);
  return () => {
    mm.removeMessageListener("AltNet:Account",receive);
    mm.removeDelayedFrameScript(frame);
  };
}
const listenRecords = async msg => {
  const inner = msg.data?.inner, id = msg.data?.id;
  if (!Number.isSafeInteger(id)) return;
  let reply = {inner,id,ok:false};
  try {
    const role = scope(msg);
    const { bucket, changes } = msg.data;
    if (role === "panel" && bucket === "altnet-account-v1") {
      reply = {inner,id,ok:true,value:accountOperation(changes)};
      if (changes[0]?.op === "put" && reply.value[0] === true) {voice.release(); closeAir();}
    } else if (role === "panel" && bucket === "bridge-settings") {
      reply = {inner,id,ok:true,value:await bridgeSettings(msg,changes)};
    } else if (role === "panel" && bucket === "replica-settings") {
      reply = {inner,id,ok:true,value:await replicaSettings(msg,changes)};
    } else if (role === "panel" && bucket === "site-publication") {
      reply = {inner,id,ok:true,value:await publication(msg,changes)};
    } else if (role && bucket === "site-transport") {
      reply = {inner,id,ok:true,value:await fetchSite(msg,role,changes)};
    } else {
    if (!role || !BUCKETS.has(bucket) || bucket === "localStorage" || !Array.isArray(changes)) throw new Error();
    if (role === "viewer" && (bucket === "altnet-sitebuilder-drafts" || changes.some(item => item?.op !== "read"))) throw new Error();
    const value = await workspaceRecordBatch(msg.target.ownerDocument.defaultView,bucket,changes);
    reply = {inner,id,ok:true,value};
    }
  } catch { /* закрытый документ или отклонённая транзакция */ }
  if (scope(msg)) msg.target.messageManager?.sendAsyncMessage("AltNet:RecordsReply",reply);
};

export function bindWorkspaceRecords(window, panel) {
  owners.set(window,panel);
  panels.add(panel);
  const closeVoice = () => {voice.release(panel); closeAir(panel);};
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
