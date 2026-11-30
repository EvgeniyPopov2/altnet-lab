/* One local audio device lease. The caller supplies the authenticated document and fixed executable. */
const idle = Object.freeze({
  phase: "idle", self: "", peer: "", muted: false, localLevel: 0, remoteLevel: 0,
  localSpeaking: false, remoteSpeaking: false,
});
const phases = new Set(["idle", "waiting", "proving", "checking", "incoming", "ringing", "connected", "error"]);
const cert = value => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
const proof = value => typeof value === "string" && value.length <= 3000 && /^[\w-]+\.[\w-]+\.[\w-]+$/.test(value);
function label(value, max) {
  return typeof value === "string" && value.length <= max && !/[\u0000-\u001f\u007f]/u.test(value);
}
function readState(data) {
  if (!data || !phases.has(data.phase) || !label(data.self, 64) || !label(data.peer, 64) ||
      ![data.localLevel, data.remoteLevel].every(n => Number.isFinite(n) && n >= 0 && n <= 1) ||
      ![data.muted, data.localSpeaking, data.remoteSpeaking].every(b => typeof b === "boolean") ||
      (data.error !== undefined && !label(data.error, 160))) throw new Error("Некорректное состояние эфира");
  const {phase, self, peer, muted, localLevel, remoteLevel, localSpeaking, remoteSpeaking, error} = data;
  let participants;
  if (data.participants !== undefined) {
    const entries = data.participants;
    if (!Array.isArray(entries) || entries.length > 7 ||
        !entries.every(p => p && cert(p.id) && label(p.name, 64) && p.name.trim() &&
          typeof p.speaking === "boolean" && Number.isFinite(p.level) && p.level >= 0 && p.level <= 1) ||
        new Set(entries.map(p => p.id)).size !== entries.length) throw new Error("Некорректный состав эфира");
    participants = entries.map(({id, name, level, speaking}) => ({id, name, level, speaking}));
  }
  const challenge = {};
  if (phase === "proving" || phase === "checking") {
    if (![data.nonce,data.peerNonce].every(n => typeof n === "string" && /^[\w-]{43}$/.test(n)) || data.nonce === data.peerNonce) throw new Error("Некорректный запрос подписи");
    Object.assign(challenge,{nonce:data.nonce,peerNonce:data.peerNonce});
    if (phase === "checking") {
      if (!proof(data.peerProof)) throw new Error("Некорректная подпись устройства");
      challenge.peerProof = data.peerProof;
    }
  }
  return {phase, self, peer, muted, localLevel, remoteLevel, localSpeaking, remoteSpeaking,
    ...challenge, ...(participants ? {participants} : {}), ...(error ? {error} : {})};
}
async function exchange(proc, request) {
  await proc.stdin.write(JSON.stringify(request) + "\n");
  let line = "";
  while (line.length < 4096) {
    const chunk = await proc.stdout.readString();
    if (!chunk) break;
    line += chunk;
    if (line.includes("\n")) {
      if (line.length > 4096 || line.indexOf("\n") !== line.length - 1) break;
      const result = JSON.parse(line);
      if (result.id !== request.id) break;
      return readState(result.state);
    }
  }
  throw new Error("Голосовой транспорт не ответил");
}

export function createVoiceSession({launch, setTimeout, clearTimeout, timeout = 5000, lease = 15000}) {
  let session = null;
  let sequence = 0;

  function stop(current) {
    if (!current || session !== current) return;
    session = null;
    clearTimeout(current.leaseTimer);
    if (current.proc) void current.proc.kill(1200).catch(() => {});
  }
  function release(panel, inner) {
    if (!panel || (session?.panel === panel && (inner === undefined || inner === session.inner))) stop(session);
  }
  function assertOwner(current) {
    if (session !== current || !current.valid()) throw new Error("Сеанс закрыт");
  }
  function renew(current) {
    clearTimeout(current.leaseTimer);
    current.leaseTimer = setTimeout(() => stop(current), lease);
  }
  async function run(current, op, muted, details) {
    let timer;
    try {
      const reply = (async () => {
        assertOwner(current);
        if (!current.proc) {
          const proc = await launch();
          if (session !== current) { await proc.kill(1200); throw new Error("Сеанс закрыт"); }
          current.proc = proc;
          assertOwner(current);
        }
        const request = { id: ++sequence, op };
        if (op === "mute") request.muted = muted;
        if (op === "dial" || op === "listen") Object.assign(request, {localCert:details.localCert,peerCert:details.peerCert});
        if (op === "prove") request.proof = details.proof;
        const state = await exchange(current.proc, request);
        assertOwner(current);
        return state;
      })();
      const result = await Promise.race([reply, new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error("Нет ответа от голосового транспорта")), timeout);
      })]);
      if (result.phase === "error" || result.phase === "idle" || op === "leave") stop(current);
      else if (current.connected && result.phase !== "connected" && !(op === "status" && result.participants && result.phase === "waiting")) {
        throw new Error("Связь с собеседником потеряна");
      } else {
        current.connected = result.phase === "connected";
        renew(current);
      }
      return result;
    } catch {
      stop(current);
      return {...idle, phase: "error", error: "Связь с голосовым транспортом прервана"};
    } finally {
      clearTimeout(timer);
      current.queued--;
    }
  }
  function command(panel, inner, valid, op, muted, details) {
    const start = ["join", "dial", "listen"].includes(op);
    if (!["status", "join", "leave", "mute", "dial", "listen", "prove", "verified", "accept"].includes(op) ||
        (["dial","listen"].includes(op) && !(cert(details?.localCert) && cert(details?.peerCert) && details.localCert !== details.peerCert)) ||
        (op === "prove" && !proof(details?.proof)) ||
        (op === "mute" ? typeof muted !== "boolean" : muted !== undefined)) throw new Error("Недоступно");
    if (!valid()) { release(panel, inner); throw new Error("Голосовой профиль недоступен"); }
    if (session && (session.panel !== panel || session.inner !== inner)) throw new Error("Эфир открыт в другом окне");
    if (session && start) throw new Error("Вызов уже открыт");
    if (!session && !start) return Promise.resolve(idle);
    if (!session) {
      session = {panel, inner, valid, proc: null, connected: false, queued: 0, tail: Promise.resolve()};
      renew(session);
    }
    const current = session;
    // No waiting behind a stalled subprocess to relinquish the microphone.
    if (op === "leave" && current.queued) { stop(current); return Promise.resolve(idle); }
    if (op === "join" && current.queued) throw new Error("Вход уже выполняется");
    if (current.queued >= 4) throw new Error("Голосовой транспорт занят");
    current.queued++;
    current.tail = current.tail.then(() => run(current, op, muted, details));
    return current.tail;
  }
  return Object.freeze({command, release, get active() {return !!session;}});
}
