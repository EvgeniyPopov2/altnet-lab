import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import vm from "node:vm";
import { createVoiceSession } from "../browser/tor-browser/native/VoiceSession.sys.mjs";

const active = {phase: "connected", self: "node1", peer: "node2", muted: false,
  localSpeaking: true, remoteSpeaking: false, localLevel: 0.45, remoteLevel: 0};

function harness(handler, settings = {}) {
  const requests = [];
  let launches = 0, kills = 0, pending;
  const owner = {};
  const proc = {
    stdin: {write(line) { pending = JSON.parse(line); requests.push(pending); }},
    stdout: {readString() { return handler(pending); }},
    async kill() { kills++; },
  };
  const session = createVoiceSession({
    async launch() { launches++; return proc; }, setTimeout, clearTimeout, ...settings,
  });
  const call = (op, muted, valid = true) => session.command(owner, 7, () => valid, op, muted);
  return {session, proc, owner, call, requests, get launches() {return launches;}, get kills() {return kills;}};
}
const reply = (request, state) => JSON.stringify({id: request.id, state}) + "\n";

test("only join starts a helper; state, controls and lease belong to the same document", async () => {
  const h = harness(request => reply(request, {...active, muted: !!request.muted}));
  assert.equal((await h.call("status")).phase, "idle");
  assert.equal(h.launches, 0);
  assert.throws(() => h.call("join", undefined, false));
  assert.deepEqual(await h.call("join"), active);
  assert.throws(() => h.session.command(h.owner, 6, () => true, "status"));
  assert.throws(() => h.session.command({}, 7, () => true, "status"));
  h.session.release(h.owner, 6);
  assert.equal((await h.call("mute", true)).muted, true);
  assert.throws(() => h.call("mute", "true"));
  assert.throws(() => h.call("other"));
  assert.deepEqual(h.requests, [{op: "join", id: 1}, {op: "mute", muted: true, id: 2}]);
  h.session.release(h.owner, 7);
  assert.equal(h.kills, 1);
});

test("unexpected responses and disconnects stop capture", async () => {
  const invalid = [
    request => reply(request, {...active, phase: "waiting"}),
    request => reply(request, {...active, localLevel: 1.5}),
    request => reply(request, {...active, error: "bad\nlabel"}),
    request => reply({id: request.id + 1}, active),
    request => reply(request, active) + "extra\n",
    () => "A".repeat(4100),
    () => "",
  ];
  for (const second of invalid) {
    const h = harness(request => request.op === "join" ? reply(request, active) : second(request));
    await h.call("join");
    assert.equal((await h.call("status")).phase, "error");
    assert.equal(h.kills, 1);
  }
});

test("room reports each pinned participant and releases invalid rosters", async () => {
  const first = {id:"1".repeat(64), name:"node2", level:.4, speaking:true};
  const second = {id:"2".repeat(64), name:"node3", level:.7, speaking:true};
  const joined = {...active, participants:[first, second]};
  const room = harness(req => reply(req, req.op === "join" ? joined : {...active, phase:"waiting", participants:[]}));
  assert.deepEqual((await room.call("join")).participants, [first, second]);
  assert.equal((await room.call("status")).phase, "waiting");
  room.session.release(room.owner, 7);
  for (const invalid of [[first, first], [{...first, level:-1}], [{...second, id:"unknown"}]]) {
    const h = harness(req => reply(req, {...active, participants:invalid}));
    assert.equal((await h.call("join")).phase, "error");
    assert.equal(h.kills, 1);
  }
});

test("a stalled response, inactive panel, or revocation during launch releases the helper", async () => {
  const blocked = harness(() => new Promise(() => {}), {timeout: 15});
  assert.equal((await blocked.call("join")).phase, "error");
  assert.equal(blocked.kills, 1);
  const quiet = harness(req => reply(req, active), {lease: 15});
  await quiet.call("join");
  await delay(35);
  assert.equal(quiet.kills, 1);
  let start;
  const late = harness(req => reply(req, active), {launch: () => new Promise(resolve => {start = resolve;})});
  const result = late.call("join");
  await Promise.resolve();
  late.session.release();
  start(late.proc);
  assert.equal((await result).phase, "error");
  assert.equal(late.kills, 1);
  assert.equal(late.requests.length, 0);
});

const frameSource = await readFile(new URL("../browser/tor-browser/native/WorkspaceRecordsFrame.js", import.meta.url), "utf8");
function frame({uri = "resource://altnet-workspace/index.html", linux = true, trusted = true, top = true} = {}) {
  const events = new Map(), replies = new Map(), sent = [];
  const page = {};
  const win = {wrappedJSObject: page, Promise, Error, clearTimeout, setTimeout,
    windowUtils: {isHandlingUserInput: false}, navigator: {userActivation: {isActive: false}},
    windowGlobalChild: {innerWindowId: 12}, addEventListener() {}};
  win.top = top ? win : {};
  const document = win.document = {defaultView: win, documentURI: uri, nodePrincipal: {originNoSuffix: "resource://altnet-workspace"}};
  vm.runInNewContext(frameSource, {
    Services: {appinfo: {OS: linux ? "Linux" : "WINNT"}}, content: win,
    Cu: {createObjectIn: () => ({}), waiveXrays: x => x, cloneInto: x => x, exportFunction(fn, target, options) {
      if (options) target[options.defineAs] = fn;
      return fn;
    }},
    addEventListener: (key, fn) => events.set(key, fn), addMessageListener: (key, fn) => replies.set(key, fn),
    sendSyncMessage: name => [name === "AltNet:VoiceAccess" && trusted],
    sendAsyncMessage: (name, data) => {sent.push({name, data}); if (name === "AltNet:Voice") {
      replies.get("AltNet:VoiceReply")({data: {inner: data.inner, id: data.id, ok: true, value: active}});
    }},
  });
  events.get("DOMWindowCreated")({target: document});
  return {page, win, sent};
}

test("viewer, copied resource tab, subframe and Windows page never receive an audio API", () => {
  for (const options of [{uri: "resource://altnet-workspace/index.html#altnet-view?x"},
    {uri: "https://example.invalid/"}, {trusted: false}, {top: false}, {linux: false}]) {
    assert.equal(frame(options).page.altNetVoice, undefined);
  }
});
test("join and re-enabling the microphone require a synchronous real activation", async () => {
  const {page, win, sent} = frame();
  assert.deepEqual(Object.keys(page.altNetVoice).sort(), ["accept","air","dial","identity","join","leave","listen","mute","prove","status","verified"]);
  for (const op of ["airCreate","airAdd","airAccept","airUnmute","airCameraOn","airEntryStart","airEntryStop","airNetworkInvite","airNetworkJoin","airNetworkDecline","airReputationSend"]) {
    await assert.rejects(page.altNetVoice.air(op,"{}"));
  }
  assert.throws(()=>page.altNetVoice.air("unknown","{}"));
  await assert.rejects(page.altNetVoice.accept());
  await assert.rejects(page.altNetVoice.dial("a".repeat(64),"b".repeat(64)));
  await assert.rejects(page.altNetVoice.join());
  win.navigator.userActivation.isActive = true;
  await assert.rejects(page.altNetVoice.mute(false));
  assert.equal(sent.length, 0);
  win.windowUtils.isHandlingUserInput = true;
  assert.deepEqual(await page.altNetVoice.join("unused"), active);
  assert.deepEqual(Object.keys(sent[0].data).sort(), ["gesture", "id", "inner", "muted", "op"]);
  for (const op of ["airEntryStart","airEntryStop","airCameraOn","airReputationSend"]) {
    await page.altNetVoice.air(op,"{}");
    assert.equal(sent.at(-1).data.op,op);
    assert.equal(sent.at(-1).data.gesture,true);
  }
});

test("the parent requires the bound panel, current principal, document, profile, and activation", async () => {
  const src = await readFile(new URL("../browser/tor-browser/native/WorkspaceRecords.sys.mjs", import.meta.url), "utf8");
  const listeners = new Map(), replies = [], commands = [], stops = [];
  const doc = {innerWindowId: 8, documentPrincipal: {isSystemPrincipal: false, originNoSuffix: "resource://altnet-workspace"},
    documentURI: {spec: "resource://altnet-workspace/index.html#section/servers/altdev/voice"}};
  const bc = { currentWindowGlobal: doc }; bc.top = bc;
  const win = {gBrowser: {}, addEventListener() {}, removeEventListener() {},
    MutationObserver: class {observe() {} disconnect() {}}};
  const panel = {ownerDocument: {defaultView: win}, browsingContext: bc, parentElement: {hidden: false}, isConnected: true,
    addEventListener() {}, removeEventListener() {}, messageManager: {sendAsyncMessage: (_, reply) => replies.push(reply),
      addMessageListener(){},removeMessageListener(){},loadFrameScript(){},removeDelayedFrameScript(){}}};
  const env = {
    Services: {appinfo: {OS: "Linux"}, focus: {activeWindow: win}, mm: {
      addMessageListener: (name, fn) => listeners.set(name, fn), removeMessageListener: name => listeners.delete(name),
      loadFrameScript() {}, removeDelayedFrameScript() {},
    }},
    setTimeout, clearTimeout, profile: "fast", panic: "0", win, panel,
    createVoiceSession: () => ({
      command: (_panel, _inner, valid, op) => { if (!valid()) throw new Error(); commands.push(op); return active; },
      release: (...args) => stops.push(args),
    }),
  };
  const context = vm.createContext(env);
  vm.runInContext(src.replace(/^import .+;$/gm, "").replace(/^export /gm, ""), context);
  vm.runInContext('readPolicy = () => null; selectedProfile = () => profile; localOperation = () => panic; hasAccountRecord = () => Boolean(globalThis.hasAccount); bindWorkspaceRecords(win, panel);', context);
  const allowed = listeners.get("AltNet:VoiceAccess");
  const call = listeners.get("AltNet:Voice");
  const msg = {target: panel, data: {inner: 8, op: "join", id: 1, gesture: true}};
  assert.ok(allowed(msg));
  assert.equal(allowed({...msg, data: {...msg.data, inner: 4}}), false);
  doc.documentURI.spec = "resource://altnet-workspace/index.html#altnet-view?x";
  assert.equal(allowed(msg), false);
  doc.documentURI.spec = "resource://altnet-workspace/index.html";
  doc.documentPrincipal.isSystemPrincipal = true;
  assert.equal(allowed(msg), false);
  doc.documentPrincipal.isSystemPrincipal = false;
  await call(msg);
  assert.deepEqual(commands, ["join"]);
  env.profile = "anon"; await call(msg); env.profile = "fast";
  env.panic = "1"; await call(msg); env.panic = "0";
  panel.parentElement.hidden = true; await call(msg); panel.parentElement.hidden = false;
  await call({...msg, data: {...msg.data, gesture: false}});
  env.Services.focus.activeWindow = null; await call(msg);
  assert.deepEqual(replies.map(reply => reply.ok), [true,false,false,false,false,false]);
  env.Services.focus.activeWindow = win;
  env.hasAccount = true;
  await call({...msg,data:{...msg.data,op:"airReputationSend",gesture:false,details:{json:"{}"}}});
  assert.equal(replies.at(-1).ok,false);
  env.Services.focus.activeWindow = null;
  await call({...msg,data:{...msg.data,op:"airReputationSend",gesture:true,details:{json:"{}"}}});
  assert.equal(replies.at(-1).ok,false);
  env.Services.focus.activeWindow = win;
  await call(msg);
  assert.equal(replies.at(-1).ok,false);
  await call({...msg,data:{...msg.data,op:"dial"}});
  assert.equal(replies.at(-1).ok,true);
  // Старая операция localStorage не должна менять профиль в обход владельца.
  const removed=listeners.get("AltNet:Local")({...msg, data: {inner: 8, op: "remove", key: "altnet.profile.v1"}});
  assert.equal(removed.ok,false);
  assert.deepEqual(stops, []);
});
