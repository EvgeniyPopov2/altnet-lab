import type { PrivacyProfile } from "../policy/types";
import type { NativeSecuritySnapshot } from "./nativeSecurityState.experimental";

type Settings = Pick<NativeSecuritySnapshot, "profile" | "panic">;
type PanelBridge = {
  read(): Promise<unknown>;
  change(profile: PrivacyProfile, panic: boolean, revision: number): Promise<unknown>;
  changePassword(revision:number,accountRevision:number):Promise<unknown>;
  openProfile?(revision:number):Promise<unknown>;
  editAccount?(revision:number,accountRevision:number,action:string):Promise<unknown>;
  deviceSyncMode?():Promise<unknown>;
  mailbox?(revision:number,accountRevision:number,action:string):Promise<unknown>;
  mailChannel?(issuer:string,device:string,token:string):Promise<boolean>;
  mailStatus?():Promise<MailStatus|null>;
  torCopies?(change:{op:string;key:string;value?:unknown;archive?:ArrayBuffer}):Promise<unknown>;
  desktopAir?(op:string,value:string):Promise<Array<{op:string;value?:string;id?:number}>>;
  torWeb?(op:string,key:string,value?:unknown):Promise<unknown>;
  windowsMesh?: {
    (op:"meshStart"|"meshState"|"meshStop"):Promise<boolean>;
    (op:"meshCar",cid:string):Promise<ArrayBuffer>;
  };
  contactCar?(cid:string):Promise<ArrayBuffer>;
  lock(): Promise<boolean>;
};
export type MailStatus={phase:string;transport?:"obfs4"|"webtunnel"|"snowflake"|null;peers:MailPeer[]};
export type MailPeer={issuer:string;device:string;expires:number;state:string;
  letters?:string[];roomJobs?:{tag:string;hash:string;saved:boolean;outdated:boolean}[];
  own?:boolean;review?:number;lastSeen?:number;cards?:boolean;cardReady?:boolean;
  jobs:{kind:string;id:string;saved:boolean;outdated:boolean;reused?:boolean;
    recovery?:{descriptor:boolean;parallel:boolean;recovered:boolean};reason?:"route"|"secure"|"receipt"|"local"}[]};
declare global { interface Window { altNetSecurity?: PanelBridge; altNetDesktopRole?:"guest"|"host" } }

type Status = "loading" | "ready" | "changing" | "locking" | "password" | "editing" | "opening" | "error";
let status: Status = "ready";
let last: NativeSecuritySnapshot | undefined;
let generation = 0;
let initialized = false;
let confirmedVault = false;
const listeners = new Set<() => void>();
export const policyStatus = () => status;
export const torSessionOpen = () => confirmedVault && status==="ready" && last?.profile==="anon" && last.sessionLocked===false;
export function watchPolicy(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}
function setStatus(value: Status) {
  status = value;
  for (const fn of listeners) {
    try { fn(); } catch { /* Сбой наблюдателя не отменяет блокировку. */ }
  }
}
export function nativePanel() {
  return initialized || (typeof window !== "undefined" && window.location?.protocol === "resource:" &&
    window.location.hostname === "altnet-workspace" && !/^#altnet-(?:view|open)\?/.test(window.location.hash));
}
function bridge() {
  if (!nativePanel() || !window.altNetSecurity) throw Error("Нет связи с приложением");
  return window.altNetSecurity;
}
export async function deviceSyncMode():Promise<"confirm"|"ordinary"> {
  if(!nativePanel())return "ordinary";
  const mode=await bridge().deviceSyncMode?.();
  if(mode!=="ordinary" && mode!=="confirm")throw Error("Проверка хранилища недоступна. Обновите приложение.");
  return mode;
}
function snapshot(value: unknown): NativeSecuritySnapshot {
  if (!value || typeof value !== "object") throw Error("Параметры безопасности недоступны");
  const fields = Object.getOwnPropertyDescriptors(value);
  if (Object.keys(fields).sort().join(",") !== "panic,profile,revision,sessionLocked" ||
      Object.values(fields).some(field => !("value" in field))) throw Error("Неверный формат состояния");
  const {profile, panic, revision, sessionLocked} = value as NativeSecuritySnapshot;
  if (!Number.isSafeInteger(revision) || revision < 1 ||
      !["anon","fast"].includes(profile) || typeof panic !== "boolean" ||
      typeof sessionLocked !== "boolean" || (!sessionLocked && (profile !== "anon" || panic)))
    throw Error("Параметры безопасности недоступны");
  return Object.freeze({profile,panic,revision,sessionLocked});
}
function fail() {
  if (status === "error") return;
  ++generation;
  setStatus("error");
  try { void bridge().lock().catch(() => {}); } catch { /* Окно остаётся закрытым. */ }
  window.dispatchEvent(new CustomEvent("altnet:security-error"));
}
function publish(row: NativeSecuritySnapshot) {
  const previous = last;
  if (previous && (row.revision < previous.revision ||
      (row.revision === previous.revision && (row.profile !== previous.profile || row.panic !== previous.panic))))
    throw Error("Устаревшее состояние");
  last = row;
  if(row.sessionLocked)confirmedVault=false;
  setStatus("ready");
  if (previous?.profile !== row.profile)
    window.dispatchEvent(new CustomEvent("altnet:profile", {detail:{profile:row.profile}}));
  if (previous?.panic !== row.panic)
    window.dispatchEvent(new CustomEvent("altnet:panic", {detail:{enabled:row.panic}}));
}
async function refresh() {
  if (status !== "ready" && status !== "loading") return;
  const issued=++generation;
  try {
    const row=snapshot(await bridge().read());
    if(issued===generation)publish(row);
  } catch { if(issued===generation)fail(); }
}
export function initializePolicy() {
  if (initialized || !nativePanel()) return;
  initialized = true;
  window.addEventListener("altnet:security-changed", refresh);
  setStatus("loading");
  void refresh();
}
export function panelSettings(): Settings {
  if (status === "error" || !last) throw Error("Проверка безопасности не завершена");
  return last;
}
export async function changePolicy(patch: Partial<Settings>): Promise<boolean> {
  if (status !== "ready") return false;
  const issued = ++generation;
  try {
    const old = last;
    if (!old) throw Error("Нет состояния");
    const profile = patch.profile ?? old.profile, panic = patch.panic ?? old.panic;
    if (profile === old.profile && panic === old.panic) return true;
    setStatus("changing");
    // Вызов должен произойти в исходном обработчике нажатия до первого await.
    const next = snapshot(await bridge().change(profile,panic,old.revision));
    if (issued !== generation || !next.sessionLocked || next.revision !== old.revision + 1 ||
        next.profile !== profile || next.panic !== panic) throw Error("Переход не подтверждён");
    const actual = snapshot(await bridge().read());
    if (actual.revision !== next.revision || actual.profile !== profile || actual.panic !== panic ||
        !actual.sessionLocked || issued !== generation) throw Error("Параметры изменились");
    publish(actual);
    return true;
  } catch { if (issued === generation) fail(); return false; }
}
// Пароль из штатной формы видит только обработчик входа. Мост принимает
// ревизию политики и возвращает номер проверенной записи либо статус.
export async function requestAccountUnlock():Promise<number|null> {
  const prior=last;
  if (!prior || prior.panic || status!=="ready" || !nativePanel()) throw Error("Профиль закрыт.");
  if (prior.profile==="fast") return null;
  const issued=++generation;
  let answer:unknown;
  try {
    const api=bridge();
    if (!api.openProfile) throw Error();
    // Вызвать до первого await и переключения состояния формы.
    const pending=api.openProfile(prior.revision);
    setStatus("opening");
    answer=await pending;
    if(issued!==generation)throw Error();
    const state=snapshot(await api.read());
    const opened=typeof answer==="number" && Number.isSafeInteger(answer) && answer>0;
    if (issued!==generation || state.revision!==prior.revision || state.profile!=="anon" || state.panic ||
        state.sessionLocked===opened || (!opened && answer!=="ordinary" && answer!=="denied")) throw Error();
    confirmedVault=opened;
    publish(state);
  } catch {
    if(issued===generation)fail();
    throw Error("Не удалось подтвердить вход. Откройте панель заново.");
  }
  if(answer==="denied")throw Error("Не удалось открыть хранилище Tor. Проверьте пароль и повторите вход.");
  return typeof answer==="number"?answer:null;
}

export async function requestPasswordChange(accountRevision:number):Promise<boolean> {
  const previous=last;
  if (!previous || previous.panic || status!=="ready" || !nativePanel() ||
      !Number.isSafeInteger(accountRevision) || accountRevision<1) throw Error("Учётная запись закрыта.");
  const issued=++generation;
  setStatus("password");
  let answer: unknown;
  try {
    answer=await bridge().changePassword(previous.revision,accountRevision);
    if (issued!==generation) throw Error();
    const state=snapshot(await bridge().read());
    if (issued!==generation || !state.sessionLocked || state.revision!==previous.revision ||
        typeof answer!=="string" || !["changed","cancelled","unavailable","invalid","mismatch"].includes(answer)) throw Error();
    publish(state);
  } catch {
    if (issued===generation) fail();
    throw Error("Не удалось подтвердить смену пароля. Откройте панель заново.");
  }
  if (answer==="unavailable") throw Error("Не удалось открыть учётную запись. Проверьте текущий пароль.");
  if (answer==="invalid") throw Error("Новый пароль должен отличаться от текущего и содержать от 12 до 256 символов.");
  if (answer==="mismatch") throw Error("Новые пароли не совпали. Пароль не изменён.");
  return answer==="changed";
}

export async function requestAccountEdit(accountRevision:number, action:Record<string,string|null>,mail=false) {
  const prior=last;
  if (!prior || prior.panic || status!=="ready" || !nativePanel() ||
      !Number.isSafeInteger(accountRevision) || accountRevision<1 || action.profile!==prior.profile)
    throw Error("Проверьте выбранный профиль и повторите действие.");
  const issued=++generation;
  setStatus("editing");
  let answer:unknown;
  try {
    const api=bridge();
    const send=mail?api.mailbox:api.editAccount;
    if (!send || (mail && prior.profile!=="anon")) throw Error();
    answer=await send.call(api,prior.revision,accountRevision,JSON.stringify(action));
    if (issued!==generation) throw Error();
    const state=snapshot(await api.read());
    const code=mail && (action.op==="offer"||action.op==="renew") && typeof answer==="string" && answer.length<=65536 &&
      /^alt-anon-mailbox-intro-v2\.[\w.-]+$/.test(answer);
    const rosterOnly=action.op==="deviceReceive" && answer==="rosterOnly";
    const resumed=answer==="changed"||answer==="unchanged"||rosterOnly||code||
      (action.op==="approve" && typeof answer==="string" && answer.startsWith("alt-approved-v2."));
    if (issued!==generation || state.revision!==prior.revision || state.panic ||
        (!state.sessionLocked && ((prior.sessionLocked&&!mail) || (answer!=="ordinary" && !resumed))) || typeof answer!=="string" ||
        (mail && (answer==="ordinary" || (resumed && state.sessionLocked))) ||
        (!code && !rosterOnly && !["ordinary","unchanged","unavailable","cancelled","invalid"].includes(answer) &&
          (action.op==="approve" ? !/^alt-approved-v2\.[\w.-]+$/.test(answer) : answer!=="changed"))) throw Error();
    if(mail && resumed)confirmedVault=true;
    publish(state);
  } catch {
    if (issued===generation) fail();
    throw Error("Не удалось подтвердить запись. Откройте панель заново.");
  }
  if (answer==="unavailable") throw Error("Проверьте текущий пароль.");
  if (answer==="cancelled") throw Error("Изменения отменены.");
  if (answer==="invalid") throw Error("Правка отклонена. Проверьте данные и актуальность карточки.");
  return answer;
}

export async function lockPrivateSession(): Promise<boolean> {
  if (!nativePanel()) return true;
  // Смена профиля уже закрывает соединения. Ошибка также отзывает сеанс.
  if (status !== "ready" && status !== "password" && status !== "editing" && status !== "opening") return false;
  const issued = ++generation;
  setStatus("locking");
  try {
    if (await bridge().lock() !== true || issued !== generation) throw Error("Нет подтверждения блокировки");
    const actual = snapshot(await bridge().read());
    if (!actual.sessionLocked || issued !== generation) throw Error("Сеанс остался открыт");
    publish(actual);
    return true;
  } catch { if (issued === generation) fail(); return false; }
}
