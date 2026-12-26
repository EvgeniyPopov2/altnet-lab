import {editDeviceJournal,enableJournal} from "./deviceJournal";
import {QuickLock,type Method} from "./quickLock";
import {active,applyEdit,checkedStore,emptyRooms,hasRoom,hosted,mergeLetter,samePeer,snapshotFor,
  activate,boardFrom,enqueueText,forgetUnsent,readyPacket,receiveBatch,streamFor,type Board,type Batch,
  type Edit,type Packet,type Peer,type Store,type Mirror} from "../communities/rooms";
import {portalWrite,type ServerRequest} from "../communities/server";
import {changeKeeper,hello,keeperFor,makeMirror,mirrorReady,receiveMirror,sentMirror} from "../communities/keepers";
import {captureChannels,linkedFile} from "./deviceContent";
import {linkedReader,type Descriptor} from "./attachmentCrypto";
import {directory,readAnnouncement,readMemberships,type Membership} from "../communities/directory";
import {storyArchive,type ArchiveChange} from "./storyArchive";
import {editMotion} from "./motionShelf";
import {editShelf,emptyShelf,readShelf,type Shelf,type Change as MovieChange} from "../sites/movieShelf";
import { airRequest, type AirEndpoint, type AirMember, type AirInvite } from "../rtc/contactAir";
import * as cryptoAccount from "./account";
import {accept as acceptSpace,fullPage,space,viewSpace,type Space,type SpaceStore} from "./deviceSpace";
import type {FinishHelp,Helper,RecoveryMode} from "./recoveryParts";
type RecoveryEntry={owner:string;mode:RecoveryMode;plan:string;created:number;callsign:string;packet:string};
import type {Challenge,Introduction,MailPeer} from "./mailIntroduction";
import {showcase,type Showcase} from "./profileShowcase";
import {card as plainCard,history as cardHistory} from "./accountRoster";
import { digest,readUnverified,unpack } from "./accountCrypto";
import { accountStore, type AccountStore, type StoredAccount } from "./accountStore";
import { getPanicMode, onPanicModeChange } from "../security/panic";
import { lockPrivateSession, nativePanel, requestAccountEdit, requestAccountUnlock, requestPasswordChange, torSessionOpen } from "../security/panelPolicy";
import { getPrivacyProfile } from "../settings/profile";
import { reputationId, validateReputation, type ReputationBook, type ReputationKind, type ReputationMark } from "./reputation";
import { canonicalReputationStatement,inspectReputationStatement,sameReputationDocument } from "./reputationStatement";
import { summarizeReputation, summarizeRatings, type ReputationSummary } from "./reputationSummary";
import { validateReputationInbox, validReputationDelivery, type ReputationInbox } from "./reputationInbox";
import {validateReputationEvents,reputationGraphBundle,inspectReputationGraph,GRAPH_PREFIX,type ReputationEvents} from "./reputationGraph";
import {evaluateReputationV2,inspectReputationV2Event,inspectReputationV2HistoricalEvent} from "./reputationV2";
import {validateDeviceSyncJournal,type DeviceSyncJournal} from "./deviceSyncJournal";

export type KeeperGroups={strict:boolean;refresh?:boolean;devices:Record<string,{network:number;machine:number;metered?:boolean}>};

import type {Control} from "../communities/governance";
import {ticket,linkPrefix,serverPrefix,canConnect,type MemberRole,type Ticket} from "../communities/management";
import {collectRelay,redeem,audiencePulse} from "../communities/rooms";
import {enrollGroup,joined,watchRoom} from "../communities/groups";
import type {RoomKey,Settings} from "../communities/alerts";
import type {Move} from "../communities/forum";
import {collectBallot} from "../communities/council";
import {receiveBoard,type GroupAction} from "../communities/succession";
import type {CatalogueBatch,Index,NetworkView} from "../communities/catalogue";
export type DiscoveryAction=import("../communities/videoEditions").VideoAction|import("../communities/discussion").CommentAction|{op:"talk";value:boolean}|{op:"mute";author:string;hide:boolean}|{op:"unlink";peer:string}|{op:"publish";alias:string;cids:string[];renew?:boolean;waveIssued?:number}|{op:"wave";alias:string;issued:number;wave?:import("../communities/waveList").WaveList;renew?:boolean}|{op:"prepare";peer:string;end:boolean}|{op:"sync"};
export type DiscoveryResult={view:NetworkView;send?:()=>Promise<void>};
type RoomCommand=
  | GroupAction
  | {op:"issueLink";review?:true;tag:string;peer:Peer;role:MemberRole;minutes:number}
  | {op:"useLink";peer:Peer;link:string}
  | {op:"joinGroup";tag:string;peer:Peer;epoch:number;accept:boolean}
  | {op:"watch";key:RoomKey;seen?:number;settings?:Settings}
  | {op:"audience";tag:string;peer:Peer;session:number;presence:import("../communities/audience").Presence}
  | {op:"edit";tag:string;edit:Edit}
  | {op:"incoming";id:string;device:string;token:string}
  | {op:"enable";peer:Peer;packet:Board|Batch|Mirror}
  | {op:"restore";tag:string;peer:Peer;root:Peer}
  | {op:"forgetUnsent";tag:string;peer:Peer;id:number}
  | {op:"say";tag:string;peer:Peer;channel:number;text:string;topic?:number;move?:Move;control?:Control;srv?:ServerRequest}
  | {op:"sync";tag:string;peer:Peer;host:boolean;root?:Peer}
  | {op:"prepare";tag:string;peer:Peer;quit?:true;root?:Peer;end?:boolean;connect?:boolean;reply?:{channel:number;text:string;remove:number}};
export type RoomDispatch={peer:Peer;quit?:boolean;keeper?:boolean;end?:boolean;hash:string;send:()=>Promise<void>};
type RoomResult={state:Store;file?:string;code?:string;selected?:string;prepared?:RoomDispatch;link?:string;ticket?:Ticket};
class RoomRejected extends Error {constructor(){super("Нет подтверждения контакта или подписи сообщения.");}}
export type Profile = "anon" | "fast";
type Session = cryptoAccount.AccountSession;
type Invite = Awaited<ReturnType<typeof cryptoAccount.inspectInvitation>>;
export type DeviceView = {id: string; label: string; key: string; revoked: boolean; peerCert?: string};
export type ContactPreview = {id:string; displayName:string; callsign:string; fingerprint:string; revision:number; devices:DeviceView[];mailName?:string;showcase?:Showcase};
export type ProfileView = ContactPreview & {paired?:string[];canRestoreMail?:boolean; deviceId:string; primary:boolean; contacts:ContactPreview[]};
export type AccountSnapshot = {status:"loading"|"absent"|"locked"|"unlocked"|"error"; profiles?:Record<Profile, ProfileView>; reputation?: ReputationBook; sharedReputation?:Record<Profile,{kind:ReputationKind;id:string}[]>; receivedReputationCount?:Record<Profile,number>; receivedReputation?:Record<Profile,{id:string;sender:string;history:boolean}[]>; reputationDeliveryError?:string; accountRevision?:number; airRevision?:number; error?:string};
export type Registration = {name:string; callsign:string; fastName:string; fastCallsign:string; deviceName:string; password:string};
export type Recovery = {latestCards?:cryptoAccount.RecoveryOptions["latestCards"];backup:string; recoveryCode:string; password:string; deviceName:string};
type BookEntry = {token:string; removed:boolean; trustedSince?:number};
type Book = Record<Profile, BookEntry[]> & { reputation?: ReputationBook; receivedReputation?:ReputationInbox; ownReputationV2?:ReputationEvents; deviceSync?:DeviceSyncJournal };
type Loaded = {session: Session; row: StoredAccount; book: Book; cards: Record<Profile, Invite[]>; sharedReputation:Record<Profile,{kind:ReputationKind;id:string}[]>};
type VoiceExpected = {nonce:string; peerNonce:string; localCert:string; peerCert:string; contactId:string};
const names: Profile[] = ["fast","anon"];
const pin = /^[a-f0-9]{64}$/;
const empty = (): Book => ({fast:[],anon:[]});
const closed = "Сначала откройте учётную запись.";

// Изменение доступа к контакту должно закрывать и уже поднятый транспорт.
function entryTrust(live:Loaded,id:string) {
  return live.book.reputation?.fast.find(m=>m.kind==="person" && m.id===id)?.mark ?? "verified";
}

function fastPartners(live:Loaded) {
  const blocked=new Set(live.book.reputation?.fast.filter(m=>m.kind==="person"&&m.mark==="blocked").map(m=>m.id));
  return live.cards.fast.filter((c,i)=>!live.book.fast[i].removed && !blocked.has(c.id));
}

function view(persona: Session["personas"][Profile]): ContactPreview {
  return {
    id: persona.id, displayName: persona.name, callsign: persona.callsign, fingerprint: persona.fingerprint, revision: persona.revision,
    ...(persona.mailName?{mailName:persona.mailName}:{}),
    ...(persona.showcase?{showcase:persona.showcase}:{}),
    devices: persona.devices.map(device => ({id:device.id, label:device.name, key:device.key, revoked:device.revoked,
      ...(device.certSha256 ? {peerCert:device.certSha256} : {})})),
  };
}
export async function readBook(session: Session, row: StoredAccount) {
  const book: Book = JSON.parse(await cryptoAccount.openAccountData(session, row.book));
  const cards: Record<Profile, Invite[]> = {fast:[], anon:[]};
  if (!book || Object.keys(book).some(k=>!["anon","fast","reputation","receivedReputation","ownReputationV2","deviceSync"].includes(k)) || !Object.hasOwn(book,"anon") || !Object.hasOwn(book,"fast")) throw new Error("Повреждена адресная книга.");
  if(row.reputation!==undefined) {
    if(book.reputation!==undefined || book.receivedReputation!==undefined || book.ownReputationV2!==undefined || book.deviceSync!==undefined) throw new Error("Повреждена разделённая книга.");
    const marks:unknown=JSON.parse(await cryptoAccount.openReputationData(session,row.reputation));
    if(!marks || typeof marks!=="object" || Array.isArray(marks) ||
      Object.keys(marks).some(k=>!["reputation","receivedReputation","ownReputationV2","deviceSync"].includes(k)))
      throw new Error("Повреждена книга оценок.");
    Object.assign(book,marks);
  }
  if (book.reputation !== undefined) book.reputation = validateReputation(book.reputation);
  if (book.ownReputationV2 !== undefined) book.ownReputationV2 = await validateReputationEvents(book.ownReputationV2);
  if (book.deviceSync !== undefined) book.deviceSync = validateDeviceSyncJournal(book.deviceSync);
  if (book.receivedReputation !== undefined) book.receivedReputation = await validateReputationInbox(book.receivedReputation);
  for (const profile of names) {
    if (!Array.isArray(book[profile]) || book[profile].length > 256) throw new Error("Повреждена адресная книга.");
    const seen = new Set<string>();
    for (const entry of book[profile]) {
      if (!entry || typeof entry.token !== "string" || typeof entry.removed !== "boolean") throw new Error("Повреждена запись контакта.");
      const card = await cryptoAccount.inspectInvitation(entry.token, profile);
      if (card.id === session.personas[profile].id || seen.has(card.id)) throw new Error("Конфликт в адресной книге.");
      seen.add(card.id);
      cards[profile].push(card);
    }
  }
  const sharedReputation:Loaded["sharedReputation"]={anon:[],fast:[]};
  for(const p of names) {
    const seen=new Set<string>(),card=cryptoAccount.invitation(session,p);
    for(const token of book.ownReputationV2?.[p] ?? []) {
      const {event}=await inspectReputationV2HistoricalEvent(token,p,card);
      if(event.issuer!==session.personas[p].id) throw Error("История оценки другого автора.");
      const key=event.kind+":"+event.id;
      if(!seen.has(key)){seen.add(key);sharedReputation[p].push({kind:event.kind,id:event.id});}
    }
  }
  return {session,row,book,cards,sharedReputation};
}
async function nativeCertificate() {
  if (typeof window === "undefined" || window.location.protocol !== "resource:" || window.location.hostname !== "altnet-workspace") return;
  const bridge = window.altNetVoice as {identity?: () => Promise<{localCert:string}>} | undefined;
  if (!bridge?.identity) return;
  let result;
  try { result = await bridge.identity(); } catch { return; }
  if (!result?.localCert) return;
  if (!pin.test(result.localCert)) throw new Error("Некорректный сертификат устройства.");
  return result.localCert;
}
function checkProfile(profile: Profile) { if (!names.includes(profile)) throw new Error("Неизвестный профиль."); }

export class AccountService {
  private store: AccountStore;
  private live?: Loaded;
  private opening?:AbortSignal;
  private snapshot: AccountSnapshot = Object.freeze({status:"loading"});
  private listeners = new Set<() => void>();
  private generation = new AbortController();
  private started = false;
  private panicNotified = false;
  private channel?: BroadcastChannel;
  private reading?: Promise<void>;
  private writes:Promise<void>=Promise.resolve();
  private airRevision = 0;
  private airIdentity?:string;
  private receivingReputation = false;
  private preparedReputation?:{live:Loaded; contact:string; token:string; signal:AbortSignal};
  private readonly readCertificate:typeof nativeCertificate;
  private readonly syncProfile:()=>Profile;
  private readonly spaceStore?:SpaceStore;
  constructor(store = accountStore(), readCertificate = nativeCertificate,syncProfile:()=>Profile=getPrivacyProfile,spaceStore?:SpaceStore) {
    this.spaceStore=spaceStore;
    this.store = store;
    this.readCertificate = readCertificate;
    this.syncProfile = syncProfile;
  }
  getSnapshot = () => this.snapshot;
  uploadSignal() {
    this.requireLive();
    return this.begin();
  }
  subscribe = (listener: () => void) => { this.listeners.add(listener); return () => { this.listeners.delete(listener); }; };
  private publish(snapshot: AccountSnapshot) {
    this.snapshot = Object.freeze(snapshot);
    for (const listener of this.listeners) listener();
  }
  private guard(signal: AbortSignal) {
    signal.throwIfAborted();
    if (this.panicNotified || getPanicMode()) throw new Error("Отключите режим «Паника», чтобы открыть учётную запись.");
  }
  private begin() { const signal = this.generation.signal; this.guard(signal); return signal; }
  private requireLive() { if (!this.live) throw new Error(closed); return this.live; }
  private async fresh(live: Loaded, signal: AbortSignal) {
    this.guard(signal);
    const row = await this.store.read();
    this.guard(signal);
    if(live!==this.live) throw Error("Карточки обновились. Повторите действие.");
    if (row?.revision !== live.row.revision || row.vault !== live.row.vault || row.book !== live.row.book || row.reputation !== live.row.reputation) {
      this.lock();
      throw new Error("Учётная запись изменилась. Откройте её заново.");
    }
  }
  private entered=0;
  lastUnlock(){return this.entered;}
  private setLive(live: Loaded) {
    if(!this.live)this.entered=Date.now();
    if (this.live && this.live.session !== live.session) cryptoAccount.lockAccount(this.live.session);
    this.live = live;
    const profiles = {} as Record<Profile,ProfileView>;
    for (const p of names) profiles[p] = {...view(live.session.personas[p]), paired:cryptoAccount.pairedDevices(live.session,p), ...(cryptoAccount.canRestoreMail(live.session,p)?{canRestoreMail:true}:{}), deviceId:live.session.deviceIds[p], primary:cryptoAccount.isPrimaryAccount(live.session),
      contacts:live.cards[p].filter((_, i) => !live.book[p][i].removed).map(view)};
    const reputation = validateReputation(live.book.reputation ?? {anon:[],fast:[]});
    const airIdentity=JSON.stringify([live.session.deviceIds.fast, cryptoAccount.invitation(live.session,"fast"), live.book.fast, fastPartners(live).map(c=>[c.id,entryTrust(live,c.id)])]);
    if (airIdentity!==this.airIdentity) { this.airIdentity=airIdentity; this.airRevision++; }
    const inbox=live.book.receivedReputation ?? {anon:[],fast:[]};
    this.publish({status:"unlocked",profiles,reputation,sharedReputation:live.sharedReputation,accountRevision:live.row.revision,airRevision:this.airRevision,
      reputationDeliveryError:this.snapshot.reputationDeliveryError,
      receivedReputationCount:{anon:inbox.anon.length,fast:inbox.fast.length},
      receivedReputation:{anon:inbox.anon.map(({id,sender,token})=>({id,sender,history:token.startsWith("alt://reputation/v2/")})),
        fast:inbox.fast.map(({id,sender,token})=>({id,sender,history:token.startsWith("alt://reputation/v2/")}))}});
  }
  private watch() {
    if (this.started || typeof window === "undefined") return;
    this.started = true;
    const panic = (enabled:boolean) => { this.panicNotified=enabled; if (enabled) this.lock(); };
    onPanicModeChange(panic);
    window.addEventListener("pagehide", this.lock);
    window.addEventListener("altnet:security-error", this.lock);
    window.addEventListener("altnet:ratings-changed", () => {
      if(nativePanel() && this.live && torSessionOpen())void this.refreshRatings();
    });
    window.addEventListener("altnet:account-changed", () => {
      if (nativePanel()) {this.lock(); void this.initialize();}
    });
    try {
      this.channel = new BroadcastChannel("altnet-account-revision-v1");
      this.channel.onmessage = () => { this.lock(); void this.initialize(); };
    } catch { /* Fresh reads and CAS still validate every sensitive operation. */ }
  }
  initialize = () => {
    this.watch();
    if (!this.reading) {
      const signal = this.generation.signal;
      const work = this.store.read().then(row => {
        if (signal.aborted) return;
        if (this.live && this.live.row.revision === row?.revision) return;
        if (this.live) cryptoAccount.lockAccount(this.live.session);
        this.live = undefined;
        this.publish({status: row ? "locked" : "absent"});
      }).catch(() => {
        if (!signal.aborted) { this.lock(); this.publish({status:"error",error:"Не удалось прочитать хранилище учётной записи."}); }
      }).finally(() => { if (this.reading === work) this.reading = undefined; });
      this.reading = work;
    }
    return this.reading;
  };
  private readonly quick=new QuickLock();
  quickStatus=()=>this.quick.status();
  disableQuick=()=>this.quick.clear();
  async configureQuick(password:string,pin?:string){
    const live=this.requireLive(),signal=this.begin();
    if(nativePanel()&&this.syncProfile()!=="fast")throw Error("Для хранилища Tor нужен полный пароль.");
    await this.quick.configure(live.row.vault,password,pin,signal,()=>this.fresh(live,signal));
  }
  lockScreen=()=>{
    this.requireLive();
    if(nativePanel()&&this.syncProfile()!=="fast")throw Error("Для хранилища Tor нужен полный пароль.");
    this.quick.suspend();
    this.closeAccount();
  };
  lock = () => {
    this.quick.clear();
    this.closeAccount();
  };
  private closeAccount() {
    this.anonymousNews=[];
    this.anonymousViews=[];
    this.generation.abort();
    this.preparedReputation=undefined;
    this.generation = new AbortController();
    this.reading = undefined;
    const unlocked = !!this.live;
    if (this.live) cryptoAccount.lockAccount(this.live.session);
    this.live = undefined;
    if (unlocked || this.opening) void lockPrivateSession();
    this.opening=undefined;
    this.airIdentity=undefined;
    this.airRevision++;
    if (unlocked) this.publish({status:"locked"});
  };
  private async emptyOnly(signal: AbortSignal) {
    this.watch();
    if (await this.store.read() || this.live) throw new Error("На этом устройстве уже есть учётная запись.");
    this.guard(signal);
  }
  private save(session:Session, vault:string, book:Book, base:Loaded|0, signal:AbortSignal) {
    const work=this.writes.then(()=>this.commit(session,vault,book,base,signal));
    this.writes=work.catch(()=>{});
    return work;
  }
  private async commit(session:Session, vault:string, book:Book, base:Loaded|0, signal:AbortSignal) {
    this.guard(signal);
    const current=this.live;
    if(base && base!==current) {
      if(!current || (vault!==base.row.vault && current.row.vault!==base.row.vault)) throw Error("Учётная запись изменилась. Повторите действие.");
      if(vault===base.row.vault) {session=current.session;vault=current.row.vault;}
      const merged={...current.book};
      for(const profile of names) {
        if(book[profile]===base.book[profile])continue;
        const latest=[...current.book[profile]];
        for(const [i,entry] of book[profile].entries()) {
          const old=base.book[profile][i];
          if(entry===old) continue;
          if(!old) {latest.push(entry);continue;}
          if(!latest[i] || latest[i].token!==old.token || latest[i].removed!==old.removed) throw Error("Карточка контакта изменилась. Повторите действие.");
          latest[i]=entry;
        }
        merged[profile]=latest;
      }
      if (book.reputation !== base.book.reputation) {
        const before = base.book.reputation ?? {anon:[],fast:[]};
        const proposed = book.reputation ?? {anon:[],fast:[]};
        const latest = current.book.reputation ?? {anon:[],fast:[]};
        const result = {...latest};
        for (const profile of names) {
          if (JSON.stringify(proposed[profile]) === JSON.stringify(before[profile])) continue;
          if (JSON.stringify(latest[profile]) !== JSON.stringify(before[profile])) throw Error("Личные отметки изменились. Повторите действие.");
          result[profile] = proposed[profile];
        }
        merged.reputation = result;
      }
      if (book.receivedReputation !== base.book.receivedReputation) {
        const before = base.book.receivedReputation ?? {anon:[],fast:[]};
        const proposed = book.receivedReputation ?? {anon:[],fast:[]};
        const latest = current.book.receivedReputation ?? {anon:[],fast:[]};
        const result = {...latest};
        for (const profile of names) {
          if (JSON.stringify(proposed[profile]) === JSON.stringify(before[profile])) continue;
          if (JSON.stringify(latest[profile]) !== JSON.stringify(before[profile])) throw Error("Полученные оценки изменились. Повторите действие.");
          result[profile] = proposed[profile];
        }
        merged.receivedReputation = result;
      }
      if (book.ownReputationV2 !== base.book.ownReputationV2) {
        const before=base.book.ownReputationV2 ?? {anon:[],fast:[]};
        const proposed=book.ownReputationV2 ?? {anon:[],fast:[]};
        const latest=current.book.ownReputationV2 ?? {anon:[],fast:[]};
        const result={...latest};
        for(const profile of names) {
          if(JSON.stringify(proposed[profile])===JSON.stringify(before[profile]))continue;
          if(JSON.stringify(latest[profile])!==JSON.stringify(before[profile])) throw Error("История оценок изменилась. Повторите действие.");
          result[profile]=proposed[profile];
        }
        merged.ownReputationV2=result;
      }
      if (book.deviceSync !== base.book.deviceSync) {
        const before=base.book.deviceSync ?? {anon:[],fast:[]}, proposed=book.deviceSync ?? {anon:[],fast:[]};
        const latest=current.book.deviceSync ?? {anon:[],fast:[]}, result={...latest};
        for(const profile of names) {
          if(JSON.stringify(proposed[profile])===JSON.stringify(before[profile]))continue;
          if(JSON.stringify(latest[profile])!==JSON.stringify(before[profile])) throw Error("История устройств изменилась. Повторите действие.");
          result[profile]=proposed[profile];
        }
        merged.deviceSync=result;
      }
      book=merged;
    }
    const expected=base ? current!.row.revision : 0;
    // Keep the contact ciphertext byte-for-byte unchanged for reputation-only
    // updates. Native code compares the actual old/new encrypted fields; no
    // page-provided claim can bypass contact-change call teardown.
    const contacts={anon:book.anon,fast:book.fast};
    const marks={...(book.reputation===undefined?{}:{reputation:book.reputation}),
      ...(book.receivedReputation===undefined?{}:{receivedReputation:book.receivedReputation}),
      ...(book.ownReputationV2===undefined?{}:{ownReputationV2:book.ownReputationV2}),
      ...(book.deviceSync===undefined?{}:{deviceSync:book.deviceSync})};
    const reusable=!!current && session===current.session && current.row.reputation!==undefined;
    const sameContacts=reusable && JSON.stringify(contacts)===JSON.stringify({anon:current!.book.anon,fast:current!.book.fast});
    const sameMarks=reusable && JSON.stringify(marks)===JSON.stringify({
      ...(current!.book.reputation===undefined?{}:{reputation:current!.book.reputation}),
      ...(current!.book.receivedReputation===undefined?{}:{receivedReputation:current!.book.receivedReputation}),
      ...(current!.book.ownReputationV2===undefined?{}:{ownReputationV2:current!.book.ownReputationV2}),
      ...(current!.book.deviceSync===undefined?{}:{deviceSync:current!.book.deviceSync})});
    const next:StoredAccount = {revision:expected+1,vault,
      book:sameContacts ? current!.row.book : await cryptoAccount.sealAccountData(session,JSON.stringify(contacts)),
      reputation:sameMarks ? current!.row.reputation! : await cryptoAccount.sealReputationData(session,JSON.stringify(marks))};
    const live = await readBook(session, next);
    this.guard(signal);
    try { await this.store.write(expected, next, signal); }
    catch (error) {
      if (!signal.aborted) { this.lock(); await this.initialize(); }
      throw error;
    }
    this.channel?.postMessage("changed");
    if (signal.aborted) { await this.initialize(); throw new Error("Учётная запись заблокирована."); }
    this.guard(signal);
    this.setLive(live);
  }
  async register(input: Registration) {
    const signal = this.begin(); await this.emptyOnly(signal);
    const {name,callsign,fastName,fastCallsign,password,deviceName} = input;
    const made = await cryptoAccount.createAccount({name,callsign,fastName,fastCallsign,password,deviceName,fastCertSha256:await nativeCertificate()});
    await this.save(made.session,made.vault,empty(),0,signal);
    return {backup:made.backup,recoveryCode:made.recoveryCode};
  }
  async unlock(password:string,method?:Method) {
    const signal = this.begin(); this.watch();
    if(this.opening)throw Error("Вход уже выполняется.");
    this.opening=signal;
    let session:Session|undefined, revision:number|null=null;
    try {
      if(this.live)throw Error("Сеанс уже открыт.");
      if(method&&nativePanel()&&this.syncProfile()!=="fast")throw Error("Введите пароль хранилища Tor.");
      const key=method?await this.quick.release(method,password,signal):undefined;
      this.guard(signal);
      revision=nativePanel()?await requestAccountUnlock():null;
      this.guard(signal);
      const row = await this.store.read();
      this.guard(signal);
      if (!row) throw new Error("Учётная запись ещё не создана.");
      if(revision!==null && row.revision!==revision)throw Error("Учётная запись изменилась во время входа.");
      session = key?await cryptoAccount.unlockWithKey(row.vault,key):await cryptoAccount.unlockAccount(row.vault,password);
      const live = await readBook(session,row);
      this.guard(signal);
      const current = await this.store.read();
      this.guard(signal);
      if (current?.revision !== row.revision || current.vault !== row.vault || current.book !== row.book ||
          current.reputation !== row.reputation || (revision!==null && !torSessionOpen()))
        throw new Error("Хранилище изменилось во время открытия.");
      if(!method)this.quick.clear();
      this.setLive(live);
    } catch(error) {
      if(session)cryptoAccount.lockAccount(session);
      if(revision!==null && !signal.aborted)await lockPrivateSession();
      throw error;
    } finally {if(this.opening===signal)this.opening=undefined;}
  }
  async recover(input: Recovery) {
    const signal = this.begin(); await this.emptyOnly(signal);
    const {backup,recoveryCode,password,deviceName} = input;
    const made = await cryptoAccount.recoverAccount({backup,recoveryCode,password,deviceName,latestCards:input.latestCards,fastCertSha256:await nativeCertificate()});
    const book:Book=made.transferredBook===undefined ? empty() : JSON.parse(made.transferredBook);
    await this.save(made.session,made.vault,book,0,signal);
    return {backup:made.backup,recoveryCode:made.recoveryCode};
  }
  private recoveryAccess(profile:Profile){
    checkProfile(profile);
    const signal=this.begin(),live=this.requireLive();
    const check=()=>{
      this.guard(signal);
      if(this.live!==live||this.syncProfile()!==profile)throw Error(closed);
    };
    check();
    const id=live.session.personas[profile].id;
    const target=(owner:string)=>{
      check();
      if(owner===id)return cryptoAccount.invitation(live.session,profile);
      const entry=live.cards[profile].find((c,i)=>c.id===owner&&!live.book[profile][i].removed);
      if(!entry||!live.book.reputation?.[profile].some(r=>r.kind==="person"&&r.id===owner&&r.mark==="trusted"))
        throw Error("Нужна проверенная карточка с личной отметкой «Доверяю» в этом профиле.");
      return entry.token;
    };
    const recheck=async()=>{await this.fresh(live,signal);check();};
    const authorize=async(password:string)=>{
      const confirmed=await cryptoAccount.unlockAccount(live.row.vault,password);
      cryptoAccount.lockAccount(confirmed);
      await recheck();
    };
    return {signal,live,target,id,authorize,recheck};
  }

  async prepareRecovery(profile:Profile,mode:RecoveryMode,helpers:Helper[],code:string,phrase:string,password:string,includeBook=true){
    const {live,target,authorize,recheck}=this.recoveryAccess(profile);
    if(phrase===password||phrase===code)throw Error("Придумайте отдельную фразу восстановления.");
    if(helpers.length!==(mode==="own"?1:3))throw Error("Проверьте число помощников.");
    await authorize(password);
    const targets=await Promise.all(helpers.map(async({id,device})=>{
      const card=await cryptoAccount.inspectInvitation(target(id),profile);
      const row=card.devices.find(d=>d.id===device&&!d.revoked);
      if(!row||card.id!==id)throw Error("Устройство не подтверждено или отозвано.");
      return {id,device,key:row.key};
    }));
    const packets=await cryptoAccount.provisionRecovery(live.session,profile,mode,targets,code,phrase,
      includeBook?JSON.stringify(live.book):undefined);
    await recheck();
    return packets;
  }

  private async recoveryShelf(profile:Profile){
    const access=this.recoveryAccess(profile),{live,id,signal}=access;
    const archive=await this.mailArchive(profile,id,live.session.deviceIds[profile],signal,"recovery-parts");
    const rows:RecoveryEntry[]=JSON.parse(archive.data??"[]");
    if(!Array.isArray(rows)||rows.length>16||rows.some(e=>!e||typeof e.packet!=="string"||typeof e.owner!=="string"||
      typeof e.callsign!=="string"||typeof e.plan!=="string"||!Number.isSafeInteger(e.created)||
      !["own","contacts"].includes(e.mode)))throw Error("Проверьте хранилище восстановления.");
    await access.recheck();
    return {...access,archive,rows};
  }
  async recoveryList(profile:Profile){
    const {rows}=await this.recoveryShelf(profile);
    return rows.map(({owner,callsign,mode,created,plan})=>({owner,callsign,mode,created,plan}));
  }
  async storeRecoveryPart(profile:Profile,packet:string,replacePlan?:string){
    const {live,target,recheck,rows,archive}=await this.recoveryShelf(profile);
    const {owner,mode,plan,created,callsign}=await cryptoAccount.useRecoveryPart(live.session,profile,packet,target);
    const old=rows.find(r=>r.owner===owner);
    if(old&&(old.plan!==replacePlan||old.created>=created))throw Error("Для этого владельца уже есть комплект. Выберите его для замены более свежим.");
    if(!old&&rows.length>=16)throw Error("Для следующего комплекта освободите место.");
    const saved=[{owner,mode,plan,created,callsign,packet},...rows.filter(r=>r.owner!==owner)];
    await recheck();
    await archive.save(JSON.stringify(saved));
    return {owner,mode,plan,created,callsign};
  }
  async forgetRecoveryPart(profile:Profile,plan:string,password:string){
    const {rows,archive,authorize}=await this.recoveryShelf(profile);
    await authorize(password);
    await archive.save(JSON.stringify(rows.filter(r=>r.plan!==plan)));
  }
  async approveRecovery(profile:Profile,plan:string,request:string,observed:string,password:string){
    const {live,target,authorize,recheck,rows,archive}=await this.recoveryShelf(profile);
    const row=rows.find(r=>r.plan===plan);
    if(!row)throw Error("Сохранённая часть не найдена.");
    await authorize(password);
    const item=await cryptoAccount.useRecoveryPart(live.session,profile,row.packet,target,{request,observed});
    if(!item.response||item.plan!==row.plan||item.owner!==row.owner)throw Error(closed);
    await recheck();
    archive.check();
    if(!(await this.recoveryList(profile)).some(r=>r.owner===item.owner&&r.plan===item.plan))throw Error(closed);
    archive.check();
    return item.response;
  }
  async requestRecovery(profile:Profile,mode:RecoveryMode,password:string){
    const signal=this.begin();
    await this.emptyOnly(signal);
    const {requestHelp}=await import("./recoveryParts");
    const result=await requestHelp(profile,mode,password);
    await this.emptyOnly(signal);
    return result;
  }
  async finishRecovery(input:FinishHelp & Pick<Recovery,"deviceName"|"latestCards">){
    const signal=this.begin();
    await this.emptyOnly(signal);
    const made=await cryptoAccount.recoverWithHelp({...input,fastCertSha256:await nativeCertificate()});
    const book:Book=made.transferredBook===undefined?empty():JSON.parse(made.transferredBook);
    await this.save(made.session,made.vault,book,0,signal);
    return {backup:made.backup,recoveryCode:made.recoveryCode};
  }
  async exportBackup(code:string) {
    const signal=this.begin(), live=this.requireLive();
    const backup=await cryptoAccount.exportBackup(live.session,code,JSON.stringify(live.book));
    await this.fresh(live,signal); return backup;
  }
  private async mutate(make:(session:Session)=>Promise<{session:Session;vault:string}>) {
    const signal=this.begin(), live=this.requireLive();
    const next = await make(live.session);
    await this.save(next.session,next.vault,live.book,live,signal);
  }
  // Передаём действие в исходном обработчике нажатия. Владелец хранилища
  // сам строит новую запись. После успешного ответа перечитываем именно её.
  private async refreshRatings(){
    const live=this.live,signal=this.generation.signal;
    if(!live)return;
    try{
      for(let attempt=0;attempt<4;attempt++){
        const row=await this.store.read();
        if(this.live!==live || signal.aborted || row?.revision===live.row.revision)return;
          if(!row || row.revision<live.row.revision || !torSessionOpen())throw Error();
          let reopened:Session|undefined;
          try {
            if(row.vault!==live.row.vault)reopened=await cryptoAccount.reopenEditedAccount(live.session,row.vault);
            const loaded=await readBook(reopened??live.session,row);
            const latest=await this.store.read();
            if(this.live!==live || signal.aborted || !torSessionOpen())return;
            if(latest?.revision!==row.revision)continue;
            if(latest.vault!==row.vault || latest.book!==row.book || latest.reputation!==row.reputation)throw Error();
            this.preparedReputation=undefined;
            this.setLive(loaded);
            reopened=undefined;
            return;
          }finally{if(reopened)cryptoAccount.lockAccount(reopened);}
      }
      throw Error();
    }catch{if(this.live===live && !signal.aborted)this.lock();}
  }
  async mailbox(action:Record<string,string|null>){
    if(!nativePanel() || !window.altNetSecurity?.mailbox || getPrivacyProfile()!=="anon")throw Error("Откройте анонимный профиль в сборке AltNet с поддержкой обмена через Tor.");
    return this.edit("anon",action,true);
  }
  private async edit(profile:Profile, action:Record<string,string|null>,mail=false) {
    const signal=this.begin(), live=this.requireLive();
    const result=await requestAccountEdit(live.row.revision,{...action,profile},mail);
    this.guard(signal);
    if(result==="ordinary") return false;
    if(result==="unchanged"||result.startsWith("alt-anon-mailbox-intro-v2.")) {await this.fresh(live,signal);return result;}
    let updated:Session|undefined;
    try {
      const row=await this.store.read();
      this.guard(signal);
      if (!row || row.revision!==live.row.revision+1 || this.live!==live) throw Error();
      if (row.vault!==live.row.vault) updated=await cryptoAccount.reopenEditedAccount(live.session,row.vault);
      const loaded=await readBook(updated??live.session,row);
      const current=await this.store.read();
      this.guard(signal);
      if (this.live!==live || current?.revision!==row.revision || current.vault!==row.vault ||
          current.book!==row.book || current.reputation!==row.reputation) throw Error();
      this.preparedReputation=undefined;
      this.setLive(loaded);
      return result;
    } catch {
      if(updated) cryptoAccount.lockAccount(updated);
      if (!signal.aborted) this.lock();
      throw Error("Данные изменились во время проверки. Откройте учётную запись заново.");
    }
  }
  async setMailName(profile:Profile,name:string){
    checkProfile(profile);
    const me=this.getSnapshot().profiles?.[profile];
    let confirmed=false;
    if(name&&me&&typeof window!=="undefined"){
      const archive=await this.mailArchive(profile,me.id,me.deviceId,this.begin());
      const {registry,pins,network}=JSON.parse(archive.data??"{}");
      if(pins?.some((p:{name:string})=>p.name===name))throw Error("Это имя закреплено за другим ключом.");
      const {loadNetwork}=await import("../mail/networkNames");
      const global=await loadNetwork(profile,network);
      if(global||registry!==undefined){
        const {inspectRegistry,registryGuard}=await import("../mail/nameRegistry");
        registryGuard(global??await inspectRegistry(registry,profile),name,me.id);
        if(global?.period){
          const {confirmMailWriter}=await import("../mail/networkNames");
          await confirmMailWriter(profile,global,name,me.id,archive.check,this);
        }
        confirmed=true;
      }
      archive.check();
    }
    if(name&&!confirmed&&me?.contacts.some(p=>p.mailName===name))
      throw Error("Такое имя уже занято в вашей адресной книге.");
    if(nativePanel() && await this.edit(profile,{op:"mailName",name}))return;
    await this.mutate(session=>cryptoAccount.setMailName(session,profile,name));
  }
  async rename(profile:Profile, change:{name:string;callsign:string;showcase?:Showcase|null}) {
    checkProfile(profile);
    const view=change.showcase==null?change.showcase:showcase(change.showcase);
    if(nativePanel() && await this.edit(profile,{op:"rename",name:change.name,callsign:change.callsign,
      ...(view===undefined?{}:{showcase:JSON.stringify(view)})}))return;
    await this.mutate(session=>cryptoAccount.renameAccount(session,{name:change.name,callsign:change.callsign,profile,showcase:view}));
  }
  async setReputation(profile: Profile, kind: ReputationKind, rawId: string, mark: ReputationMark | null, label = "") {
    checkProfile(profile);
    if (kind !== "person" && kind !== "content") throw new Error("Некорректный вид отметки.");
    if (mark !== null && mark !== "trusted" && mark !== "caution" && mark !== "blocked") throw new Error("Некорректная отметка.");
    const id = reputationId(kind, rawId);
    if(nativePanel() && await this.edit(profile,{op:"mark",kind,id,mark,label:label.trim()}))return;
    const signal=this.begin();
    const work=this.writes.then(async()=>{
      const live=this.requireLive();this.guard(signal);
      if (kind === "person" && id === live.session.personas[profile].id) throw new Error("Нельзя оценить собственный профиль.");
      const current = live.book.reputation ?? {anon:[],fast:[]};
      const entries = current[profile].filter(row => row.kind !== kind || row.id !== id);
      if (mark !== null) entries.push({kind,id,mark,label:label.trim()});
      const reputation = validateReputation({...current,[profile]:entries});
      let ownReputationV2=live.book.ownReputationV2;
      const graph=await this.ownGraph(live,profile,kind,id);
      if(graph.events.length) {
        if(graph.state.state!=="active" && graph.state.state!=="revoked") throw Error("История оценки содержит конфликт. Разрешите его перед изменением.");
        const event=await cryptoAccount.signReputationV2(live.session,profile,{kind,id},mark,graph.state.heads);
        const old=ownReputationV2 ?? {anon:[],fast:[]};
        ownReputationV2=await validateReputationEvents({...old,[profile]:[...old[profile],event]});
      }
      await this.commit(live.session,live.row.vault,{...live.book,reputation,...(ownReputationV2?{ownReputationV2}:{})},live,signal);
    });
    this.writes=work.catch(()=>{});return work;
  }
  private async ownGraph(live:Loaded,profile:Profile,kind:ReputationKind,id:string) {
    const card=cryptoAccount.invitation(live.session,profile), events:string[]=[];
    for(const token of live.book.ownReputationV2?.[profile] ?? []) {
      const checked=await inspectReputationV2HistoricalEvent(token,profile,card);
      if(checked.event.issuer!==live.session.personas[profile].id) throw Error("История оценки другого автора.");
      if(checked.event.kind===kind && checked.event.id===id) {
        await inspectReputationV2Event(token,profile,card);
        events.push(token);
      }
    }
    return {events,state:await evaluateReputationV2(profile,card,{kind,id},events)};
  }
  async exportReputation(profile:Profile,kind:ReputationKind,rawId:string) {
    checkProfile(profile);
    const signal=this.begin(),live=this.requireLive(),id=reputationId(kind,rawId);
    const entry=live.book.reputation?.[profile].find(row=>row.kind===kind && row.id===id);
    if (!entry) throw Error("Сначала сохраните личную отметку.");
    if((await this.ownGraph(live,profile,kind,id)).events.length)
      throw Error("Для этой оценки уже используется новая история. Старый ручной формат не может передать её изменение или отзыв; отправьте историю через быстрый профиль.");
    const token=await cryptoAccount.signReputationStatement(live.session,profile,entry);
    await this.fresh(live,signal);
    return token;
  }
  async exportReputationGraph(profile:Profile,kind:ReputationKind,rawId:string) {
    checkProfile(profile);
    const signal=this.begin(),live=this.requireLive(),id=reputationId(kind,rawId);
    const graph=await this.ownGraph(live,profile,kind,id);
    if(!graph.events.length || graph.state.state==="incomplete" || graph.state.state==="conflict") throw Error("История отметки недоступна.");
    const token=reputationGraphBundle(graph.events);await this.fresh(live,signal);return token;
  }
  async inspectSharedReputation(profile:Profile,token:string) {
    checkProfile(profile);
    const signal=this.begin(),live=this.requireLive();
    if(token.startsWith(GRAPH_PREFIX)) {
      const pack=unpack(GRAPH_PREFIX,token) as {events?:unknown};
      if(!pack || !Array.isArray(pack.events) || typeof pack.events[0]!=="string") throw Error("Некорректная история оценки.");
      const wrapper=unpack("alt://reputation/v2/",pack.events[0]) as {signature?:unknown};
      if(!wrapper || typeof wrapper.signature!=="string") throw Error("Некорректная подпись.");
      const candidate=readUnverified(wrapper.signature) as {issuer?:unknown};
      const index=live.cards[profile].findIndex((card,i)=>card.id===candidate.issuer && !live.book[profile][i].removed);
      if(index<0) throw Error("Автор отметки не является проверенным контактом этого профиля.");
      const checked=await inspectReputationGraph(token,profile,live.book[profile][index].token);
      await this.fresh(live,signal);
      return {issuer:checked.issuer,profile,kind:checked.subject.kind,id:checked.subject.id,mark:checked.result.mark,state:checked.result.state,
        checkedRevision:live.cards[profile][index].revision,authority:"verified-contact-card" as const};
    }
    const statement=await inspectReputationStatement(token,profile);
    const index=live.cards[profile].findIndex((card,i)=>card.id===statement.issuer && !live.book[profile][i].removed);
    if(index<0) throw Error("Автор отметки не является проверенным контактом этого профиля.");
    const checked=await inspectReputationStatement(token,profile,live.book[profile][index].token);
    await this.fresh(live,signal);
    return checked;
  }
  async prepareFastReputation(contact:string,kind:ReputationKind,rawId:string,withdraw=false) {
    const signal=this.begin();let live=this.requireLive();
    if(getPrivacyProfile()!=="fast") throw Error("Выберите быстрый профиль.");
    if(!cryptoAccount.isPrimaryAccount(live.session)) throw Error("Отправка оценок с подключённого устройства недоступна до синхронизации истории. Используйте основное устройство.");
    if(!live.cards.fast.some((card,i)=>card.id===contact && !live.book.fast[i].removed))
      throw Error("Получатель отсутствует в проверенных контактах.");
    const id=reputationId(kind,rawId);
    const entry=live.book.reputation?.fast.find(row=>row.kind===kind && row.id===id);
    if(!entry && !withdraw) throw Error("Сначала сохраните личную отметку.");
    let graph=await this.ownGraph(live,"fast",kind,id);
    if(graph.state.state==="conflict" || graph.state.state==="incomplete") throw Error("История оценки содержит конфликт.");
    if(!entry && !graph.events.length) throw Error("У этой отметки нет отправленной истории.");
    const target=withdraw ? null : entry!.mark;
    if(!graph.events.length || graph.state.mark!==target) {
      const event=await cryptoAccount.signReputationV2(live.session,"fast",{kind,id},target,graph.state.heads);
      const old=live.book.ownReputationV2 ?? {anon:[],fast:[]};
      const ownReputationV2=await validateReputationEvents({...old,fast:[...old.fast,event]});
      await this.save(live.session,live.row.vault,{...live.book,ownReputationV2},live,signal);
      live=this.requireLive();graph=await this.ownGraph(live,"fast",kind,id);
    }
    if((graph.state.state!=="active" && graph.state.state!=="revoked") || graph.state.mark!==target) throw Error("История оценки содержит конфликт.");
    if(!withdraw && live.book.reputation?.fast.find(row=>row.kind===kind && row.id===id)?.mark!==target)
      throw Error("Личная отметка изменилась. Подготовьте отправку заново.");
    const token=reputationGraphBundle(graph.events);
    await this.fresh(live,signal);
    if(token.length>60000) throw Error("Карточка слишком велика для этого способа доставки.");
    this.preparedReputation={live,contact,token,signal};
  }
  sendPreparedFastReputation() {
    // Must run in the user's click handler: the native bridge verifies activation.
    const prepared=this.preparedReputation;
    this.preparedReputation=undefined;
    if(!prepared || this.live!==prepared.live || prepared.signal.aborted || getPrivacyProfile()!=="fast")
      throw Error("Данные изменились. Подготовьте отметку заново.");
    this.guard(prepared.signal);
    return airRequest<{id:string}>("airReputationSend",{contact:prepared.contact,token:prepared.token});
  }
  async fastReputationDeliveryStatus(contact:string,id:string) {
    if(!pin.test(contact) || !pin.test(id)) throw Error("Некорректный запрос статуса.");
    const signal=this.begin(),live=this.requireLive();
    if(getPrivacyProfile()!=="fast" || !live.cards.fast.some((card,i)=>card.id===contact && !live.book.fast[i].removed))
      throw Error("Контакт недоступен в этом профиле.");
    const result=await airRequest<unknown>("airReputationStatus",{contact,id});
    await this.fresh(live,signal);
    if(!Array.isArray(result) || result.length>256 || result.some(row=>!row || typeof row!=="object" ||
      !pin.test(row.device) || !["pending","accepted","rejected","unknown"].includes(row.state)))
      throw Error("Некорректный ответ о доставке.");
    return result as {device:string;state:"pending"|"accepted"|"rejected"|"unknown"}[];
  }
  async mailControl(profile:Profile,root:string,name:string,id:string,nonce:string,code?:string){
    const activate=code!==undefined;
    const live=this.requireLive(),signal=this.begin();
    checkProfile(profile);
    if(this.syncProfile()!==profile)throw Error(closed);
    const mine=live.session.personas[profile].id===id;
    const token=mine?cryptoAccount.invitation(live.session,profile):
      live.cards[profile].find((c,i)=>c.id===id&&c.mailName===name&&!live.book[profile][i].removed)?.token;
    if(!token||activate&&!mine)throw Error("Проверьте карточку владельца.");
    const {roster}=await cardHistory(token,profile);
    const request=activate?await cryptoAccount.activateMail(live.session,profile,root,name,nonce,code):
      {owner:id,nonce,chain:[] as string[],authorization:null};
    await this.fresh(live,signal);
    if(this.syncProfile()!==profile)throw Error(closed);
    return {request,writer:roster.writer,restored:mine&&cryptoAccount.canRestoreMail(live.session,profile)};
  }
  async claimNetworkName(profile:Profile,root:string,name:string,automatic=false){
    const live=this.requireLive(),signal=this.begin();
    checkProfile(profile);
    if(this.syncProfile()!==profile)throw Error(closed);
    const token=await cryptoAccount.claimNetworkName(live.session,profile,root,name,automatic);
    await this.fresh(live,signal);
    if(this.syncProfile()!==profile)throw Error(closed);
    return token;
  }
  async endorseName(vote:import("./nameVote").NameVote){
    const live=this.requireLive(),signal=this.begin();
    checkProfile(vote.profile);
    if(this.syncProfile()!==vote.profile)throw Error(closed);
    const token=await cryptoAccount.endorseName(live.session,vote);
    await this.fresh(live,signal);
    if(this.syncProfile()!==vote.profile)throw Error(closed);
    return token;
  }
  async signMailIntroduction(kind:Introduction["kind"],query:Challenge){
    const live=this.requireLive(),signal=this.begin();
    checkProfile(query.profile);
    if(this.syncProfile()!==query.profile)throw Error(closed);
    const proof=await cryptoAccount.signMailIntroduction(live.session,kind,query);
    await this.fresh(live,signal);
    if(this.syncProfile()!==query.profile)throw Error(closed);
    return proof;
  }
  async verifyMailSource(profile:Profile,peer:MailPeer,head:string){
    const live=this.requireLive(),signal=this.begin();
    const known=live.cards[profile].find((c,i)=>!live.book[profile][i].removed&&c.id===peer.id);
    if(this.syncProfile()!==profile||!known||!active(known,peer))throw Error(closed);
    const {chain}=await cardHistory(known.token,profile);
    if(await digest(chain[chain.length-1])!==head)throw Error("Обновите карточку контакта.");
    await this.fresh(live,signal);
  }
  // Имя проверяется по карточкам открытого профиля, без DNS и поиска по позывному.
  mailOwners(profile:Profile,owner:string,device:string,name:string){
    checkProfile(profile);
    const live=this.requireLive(),self=live.session.personas[profile];
    if(this.syncProfile()!==profile||self.id!==owner||live.session.deviceIds[profile]!==device)throw Error(closed);
    const peers=live.cards[profile].filter((card,i)=>!live.book[profile][i].removed && card.mailName===name);
    return [...peers,...(self.mailName===name?[self]:[])].map(({id,name,revision})=>({id,name,revision}));
  }
  fileContact(profile:Profile,issuer:string,device:string) {
    checkProfile(profile);
    const signal=this.begin(),session=this.requireLive().session;
    const owner=session.personas[profile].id;
    const current=()=>{
      this.guard(signal);
      const live=this.requireLive();
      const peer=live.cards[profile].find((c,i)=>!live.book[profile][i].removed && c.id===issuer);
      if(live.session!==session || this.syncProfile()!==profile || !peer || !active(peer,{id:issuer,device}) ||
         live.book.reputation?.[profile].some(m=>m.kind==="person"&&m.id===issuer&&m.mark==="blocked"))
        throw Error("Контакт или устройство недоступно.");
      return peer;
    };
    const peer=current();
    const check=()=>{
      const latest=current();
      if(latest.devices.find(d=>d.id===device)?.key!==peer.devices.find(d=>d.id===device)?.key)throw Error(closed);
    };
    return {owner,check,signal,box:cryptoAccount.fileExchange(session,profile,peer,device,check)};
  }
  // Письма и черновики не входят в синхронизацию карточек и не доступны службе хранения.
  async mailArchive(profile:Profile,owner:string,device:string,signal:AbortSignal,kind:"profile-mail"|"external-mail"|"recovery-parts"|"discovery"="profile-mail") {
    if(kind==="external-mail"&&profile!=="fast")throw Error(closed);
    checkProfile(profile);
    const epoch=this.begin(),session=this.requireLive().session;
    const check=()=>{
      signal.throwIfAborted();
      this.guard(epoch);
      if(this.requireLive().session!==session||session.personas[profile].id!==owner||
        session.deviceIds[profile]!==device||this.syncProfile()!==profile)throw Error(closed);
    };
    check();
    const key="altnet."+kind+".v1."+await digest(profile+"|"+owner+"|"+device);
    check();
    let raw=window.localStorage.getItem(key);
    const data=raw===null?null:await cryptoAccount.communityData(session,profile,"read",raw,kind);
    check();
    return {data,check,...(kind==="discovery"?{unchanged:()=>window.localStorage.getItem(key)===raw}:{}),save:async(text:string)=>{
      check();
      const encrypted=await cryptoAccount.communityData(session,profile,"write",text,kind);
      const commit=()=>{
        check();
        if(window.localStorage.getItem(key)!==raw)throw Error("Архив изменился. Откройте почту заново.");
        window.localStorage.setItem(key,encrypted);
        raw=encrypted;
      };
      // Одно задание может одновременно проснуться в двух окнах одного профиля.
      if(globalThis.navigator?.locks)await navigator.locks.request(key,{signal},commit);
      else commit();
    }};
  }
  // Локальные группы не включаются в карточки, синхронизацию или поручения.
  async keeperGroups(profile:Profile,owner:string,update?:KeeperGroups) {
    checkProfile(profile);
    const signal=this.begin(),session=this.requireLive().session;
    const guard=()=>{
      this.guard(signal);
      if(this.requireLive().session!==session||session.personas[profile].id!==owner||
          this.syncProfile()!==profile)throw Error(closed);
    };
    guard();
    const key="altnet.keeper-groups.v1."+await digest(profile+"|"+owner+"|"+session.deviceIds[profile]);
    guard();
    const raw=window.localStorage.getItem(key);
    const groups:KeeperGroups=update??(raw===null?{strict:false,devices:{}}:
      JSON.parse(await cryptoAccount.communityData(session,profile,"read",raw,"keeper-groups")));
    guard();
    if(!groups||typeof groups.strict!=="boolean"||!groups.devices||typeof groups.devices!=="object"||
       Array.isArray(groups.devices)||Object.keys(groups.devices).length>512)throw Error("Некорректные группы хранения.");
    const devices:KeeperGroups["devices"]={};
    for(const [device,row] of Object.entries(groups.devices)){
      if(!/^[a-f0-9]{64}$/.test(device)||!row||![row.network,row.machine].every(
        n=>Number.isSafeInteger(n)&&n>=0&&n<=64))throw Error("Некорректная группа.");
      if(row.metered!==undefined&&typeof row.metered!=="boolean")throw Error("Некорректная отметка тарифа.");
      if(row.network||row.machine||row.metered)devices[device]={network:row.network,machine:row.machine,
        ...(row.metered?{metered:true}:{})};
    }
    if(groups.refresh!==undefined&&typeof groups.refresh!=="boolean")throw Error("Некорректный режим опроса.");
    const result:KeeperGroups={strict:groups.strict,devices,...(groups.refresh===false?{refresh:false}:{})};
    if(update){
      const encrypted=await cryptoAccount.communityData(session,profile,"write",JSON.stringify(result),"keeper-groups");
      guard();
      if(window.localStorage.getItem(key)!==raw)throw Error("Настройки изменились в другом окне.");
      window.localStorage.setItem(key,encrypted);
    }
    return result;
  }

  private directoryWrites:Promise<void>=Promise.resolve();
  discovery(profile:Profile,owner:string,command?:DiscoveryAction){
    return this.updateDiscovery(profile,owner,command);
  }
  private directoryTurn=0;
  private updateDiscovery(profile:Profile,owner:string,command?:DiscoveryAction|{op:"receive";peer:string;packet:CatalogueBatch}){
    checkProfile(profile);
    const signal=this.begin(),live=this.requireLive(),device=live.session.deviceIds[profile];
    const me=live.session.personas[profile];
    const run=async():Promise<DiscoveryResult>=>{
      const api=await import("../communities/catalogue");
      const archive=await this.mailArchive(profile,owner,device,signal,"discovery");
      const check=()=>{
        archive.check();
        if(live!==this.live||me.id!==owner)throw Error(closed);
      };
      check();
      const state:Index=archive.data===null?api.emptyIndex():JSON.parse(archive.data);
      const marks=live.book.reputation?.[profile]??[];
      const keyOf=(id:string,d:string)=>id+":"+d;
      const lookup=(slot:string)=>{
        const [id,d]=slot.split(":");
        const p=live.cards[profile].find((c,i)=>!live.book[profile][i].removed&&c.id===id);
        if(!p||!active(p,{id,device:d})||marks.some(m=>m.id===id&&m.mark!=="trusted"))return;
        return {p,d};
      };
      api.purge(state);
      for(const l of [...state.links])if(!lookup(l.peer))api.connectIndex(state,l.peer,true);
      const items=me.showcase?.items??[];
      await api.maintain(state,profile,!!this.snapshot.profiles?.[profile]?.primary,items,marks);
      if(command?.op==="talk"||command?.op==="comment"||command?.op==="mute"){
        const discussion=await import("../communities/discussion");
        if(command.op==="talk")discussion.setDiscussion(state,command.value);
        if(command.op==="mute")discussion.moderate(state,command.author,command.hide);
        if(command.op==="comment")await discussion.writeNote(state,profile,command,marks);
      }
      const tagFor=async(peer:string)=>"c"+(await digest("AltNet directory v1|"+profile+"|"+[keyOf(owner,device),peer].sort().join("|"))).slice(0,15);
      const save=async()=>{
        const value=JSON.stringify(state);
        if(value===archive.data||!archive.data&&!state.links.length&&!state.mine&&!state.talk&&!state.films?.length)return;
        await archive.save(value);
        window.dispatchEvent(new Event("altnet:directory"));
      };
      if(command?.op==="unlink")api.connectIndex(state,command.peer,true);
      if(command?.op==="video"||command?.op==="branding"){
        if(!this.snapshot.profiles?.[profile]?.primary)throw Error("Откройте основное устройство.");
        const {publishVideo}=await import("../communities/videoEditions");
        await publishVideo(state,profile,command,marks);
      }
      if(command?.op==="wave"){
        const current=(await api.networkView(state,marks)).own;
        if(!this.snapshot.profiles?.[profile]?.primary||command.issued!==(current?.issued??0)||
          !command.wave&&!current?.wave||current?.items.length&&current.alias!==command.alias||
          command.wave?.tracks.some(([cid])=>marks.some(m=>m.id===cid&&m.mark!=="trusted")))throw Error();
        await api.announce(state,profile,command.alias,current?.items??[],Date.now(),command.wave);
        if(command.renew&&(command.wave||current?.items.length))state.renewUntil=Date.now()+30*86400000;
        else delete state.renewUntil;
      }
      if(command?.op==="publish"){
        const share=items.filter(i=>command.cids.includes(i.cid));
        if(!this.snapshot.profiles?.[profile]?.primary||share.length!==command.cids.length||
          share.some(a=>marks.some(m=>m.id===a.cid&&m.mark!=="trusted")))throw Error("Проверьте выбранные публикации.");
        const current=(await api.networkView(state,marks)).own;
        if((current?.wave?current.issued:undefined)!==command.waveIssued)throw Error();
        await api.announce(state,profile,command.alias,share,Date.now(),share.length?current?.wave:undefined);
        if(command.renew===true&&share.length)state.renewUntil=Date.now()+30*86400000;
        else delete state.renewUntil;
      }
      if(command?.op==="receive"){
        if(!lookup(command.peer)||command.packet.tag!==await tagFor(command.peer))throw new RoomRejected();
        await api.receiveIndex(state,profile,command.peer,command.packet).catch(()=>{throw new RoomRejected();});
      }
      check();
      await save();
      const view=await api.networkView(state,marks);
      check();
      const manual=command?.op==="prepare";
      if(!manual&&command?.op!=="sync")return {view};
      const due=manual?[]:state.links.filter(l=>l.last<Date.now()-30000&&api.ready(state,l.peer,marks));
      const peer=manual?command.peer:due.length?due[this.directoryTurn++%due.length].peer:undefined;
      if(!peer)return {view};
      const dest=lookup(peer);
      if(!dest)throw new RoomRejected();
      const {p,d}=dest,end=manual&&command.end;
      const tag=await tagFor(peer);
      if(manual&&!end){
        api.connectIndex(state,peer,false);
        const link=state.links.find(l=>l.peer===peer)!;
        link.sent=[];link.last=0;
      }
      const link=state.links.find(l=>l.peer===peer);
      if(!link)throw new RoomRejected();
      if(!manual&&profile==="fast"&&link.hash){
        const delivery=await this.fastReputationDeliveryStatus(p.id,link.hash);
        if(delivery.some(r=>r.device===d&&r.state==="pending"))return {view};
      }
      const {packet,accept}=api.prepareBatch(state,peer,tag,marks,end,Date.now(),manual);
      const token=await cryptoAccount.roomExchange(live.session,profile,p,d,true,packet,true);
      if(typeof token!=="string")throw new RoomRejected();
      const hash=await digest(token),stream=await digest([owner,p.id,d,tag,"discovery"].join("|"));
      const send=async()=>{
        check();
        if(!archive.unchanged?.()||Date.now()-packet.seq>60000)throw Error("Подготовьте обмен заново.");
        if(profile==="fast"){
          const result=await airRequest<{id:string}>(manual?"airReputationSend":"airChannelSync",
            {contact:p.id,device:d,token,stream,epoch:end?0:1});
          if(result?.id!==hash)throw Error("Нет подтверждения очереди.");
        }else if(manual){
          await this.mailbox({op:"queue",issuer:p.id,device:d,kind:"community",id:tag,packet:token,chat:end?"directoryStop":"directory"});
        }else if(!torSessionOpen()||!window.altNetSecurity?.mailChannel||
          await window.altNetSecurity.mailChannel(p.id,d,token)!==true)throw Error("Ожидание Tor.");
        archive.check();
        if(end)api.connectIndex(state,peer,true);
        else {accept();link.hash=hash;}
        await save();
      };
      check();
      if(manual){
        // Keep the approval bound to the exact prepared archive, session and peer.
        // Do not let an incoming catalogue write race the final local commit.
        let used=false;
        return {view,send:()=>{
          if(used)return Promise.reject(Error("Подготовьте обмен заново."));
          used=true;
          const queued=this.directoryWrites.then(send);
          this.directoryWrites=queued.then(()=>{},()=>{});
          return queued;
        }};
      }
      await send();
      return {view:await api.networkView(state,marks)};
    };
    const result=this.directoryWrites.then(run);
    this.directoryWrites=result.then(()=>{},()=>{});
    return result;
  }
  private roomWrites:Promise<void>=Promise.resolve();
  rooms(profile:Profile,owner:string,command?:RoomCommand) {
    checkProfile(profile);
    const signal=this.begin(),live=this.requireLive();
    const guard=()=>{
      this.guard(signal);
      const person=this.snapshot.profiles?.[profile];
      if(this.live!==live||person?.id!==owner||this.syncProfile()!==profile)throw Error(closed);
      return person;
    };
    const contact=(peer:Peer)=>{
      const person=live.cards[profile].find((c,i)=>!live.book[profile][i].removed&&c.id===peer.id);
      if(!person||!active(person,peer)||live.book.reputation?.[profile].some(m=>m.id===peer.id&&m.mark==="blocked"))
        throw new RoomRejected();
      return person;
    };
    const run=async():Promise<RoomResult>=>{
      const person=guard(),session=live.session;
      const key="altnet.channels.v1."+await digest(profile+"|"+owner+"|"+person.deviceId);
      guard();
      const raw=window.localStorage.getItem(key);
      const old=raw===null?emptyRooms():checkedStore(JSON.parse(await cryptoAccount.communityData(session,profile,"read",raw,"channels")));
      guard();
      let state=old;
      const available=(peer:Peer,tag:string)=>{
        const c=contact(peer),b=boardFrom(old,tag,peer);
        return b?.group?b.role!=="removed"&&joined(old,peer,tag,b.epoch):hasRoom(c,tag);
      };
      const ownRoom=(tag:string)=>!!hosted(old,tag).group||hasRoom(person,tag);
      // Владелец повторно проверяет доступность адресата при решении администратора.
      const eligible=()=>({...person,contacts:person.contacts.filter(c=>
        !live.book.reputation?.[profile].some(m=>m.id===c.id&&m.mark==="blocked"))});
      let envelope:{token:string;peer:Peer;tag:string;packet:Packet}|undefined;
      let link:string|undefined,pass:Ticket|undefined;
      let transfer:RoomResult|undefined;
      if(command?.op==="archive"||command?.op==="council"||command?.op==="motion"||command?.op==="voteCouncil"||command?.op==="elect"||
        command?.op==="saveGroup"||command?.op==="recoverGroup"||command?.op==="handoff"||
        command?.op==="takeGroup"||command?.op==="exportGroup"){
        const result=await cryptoAccount.groupCommand(session,profile,eligible(),old,command,contact);
        guard();state=result.state;
        if(result.ballot&&result.recipient){
          const peer=result.recipient,packet=result.ballot;
          const token=await cryptoAccount.roomExchange(session,profile,contact(peer),peer.device,true,packet);
          if(typeof token!=="string")throw new RoomRejected();
          envelope={peer,packet,token,tag:packet.tag};
        }else transfer=result;
      }else if(command?.op==="issueLink"){
        const {tag,peer,minutes,role}=command;
        const other=contact(peer);
        state=applyEdit(old,person,tag,{op:"issue",peer,minutes,role,review:command.review,nonce:crypto.randomUUID()});
        const h=hosted(state,tag);
        const t=ticket(h,h.passes!.find(x=>samePeer(x,peer))!,person.showcase?.items.map(readAnnouncement).find(a=>a?.tag===tag)?.name);
        const token=await cryptoAccount.roomExchange(session,profile,other,peer.device,true,t);
        if(typeof token!=="string")throw new RoomRejected();
        link=(t.server?serverPrefix:linkPrefix)+token.slice("alt://community/v1/".length);
        guard();
      }else if(command?.op==="useLink"){
        const {peer,link}=command,other=contact(peer);
        const prefix=link.startsWith(serverPrefix)?serverPrefix:linkPrefix;
        if(!link.startsWith(prefix)||link.length>4700)throw new RoomRejected();
        const claim="alt://community/v1/"+link.slice(prefix.length);
        const t=await cryptoAccount.roomExchange(session,profile,other,peer.device,false,claim).catch(()=>{throw new RoomRejected();});
        if(typeof t==="string"||t.kind!=="ticket"||t.expires<=Date.now())throw new RoomRejected();
        if(!!t.server!==(prefix===serverPrefix)||t.server&&!hasRoom(other,t.tag))throw new RoomRejected();
        const board=boardFrom(old,t.tag,peer);
        if(board&&board.role!=="removed")throw Error("У вас уже есть приглашение или доступ.");
        pass=t;state={...old,sent:Math.max(old.sent+1,Date.now())};
        const packet:Batch={kind:"chat",tag:t.tag,seq:state.sent,epoch:t.seq,entries:[],claim};
        const token=await cryptoAccount.roomExchange(session,profile,other,peer.device,true,packet);
        if(typeof token!=="string")throw new RoomRejected();
        envelope={peer,packet,token,tag:t.tag};
        guard();
      }else if(command?.op==="watch"){
        state=watchRoom(old,command.key,command.seen,command.settings);
      }else if(command?.op==="joinGroup"){
        contact(command.peer);
        state=enrollGroup(old,command.peer,command.tag,command.epoch,command.accept);
      }else if(command?.op==="edit"){
        if(command.edit.op==="issue")throw new RoomRejected();
        if(command.edit.op==="screen"&&command.edit.broadcast&&profile!=="fast")throw new RoomRejected();
        if((command.edit.op==="grant"&&command.edit.role!=="removed")||command.edit.op==="review")contact(command.edit.peer);
        state=applyEdit(old,command.edit.op==="decide"?eligible():person,command.tag,command.edit);
      }else if(command?.op==="incoming"){
        const {id,device,token}=command;
        const peer={id,device},other=contact(peer);
        const packet=await cryptoAccount.roomExchange(session,profile,other,device,false,token,true).catch(()=>{throw new RoomRejected();});
        if(typeof packet==="string")throw new RoomRejected();
        guard();
        if(packet.kind==="discovery"){
          await this.updateDiscovery(profile,owner,{op:"receive",peer:id+":"+device,packet});
          guard();
          state=old;
        }else if(packet.kind==="ticket")throw new RoomRejected();
        else if(packet.kind==="chat"&&packet.claim){
          const t=await cryptoAccount.roomExchange(session,profile,other,device,true,packet.claim).catch(()=>{throw new RoomRejected();});
          if(typeof t==="string"||t.kind!=="ticket")throw new RoomRejected();
          state=redeem(old,person,peer,packet,t);
        }else if(packet.kind==="chat"&&packet.relay){
          state=await collectRelay(old,eligible(),peer,packet,(source,value)=>
            cryptoAccount.roomExchange(session,profile,contact(source),source.device,false,value)).catch(()=>{throw new RoomRejected();});
        }else if(packet.kind==="mirror"){
          if(!available(packet.root,packet.tag))throw new RoomRejected();
          state=await receiveMirror(old,peer,packet,value=>cryptoAccount.communityData(session,profile,"read",value,"channel-history"));
        }else if(packet.kind==="ballot")state=await collectBallot(old,eligible(),profile,peer,packet);
        else if(packet.kind==="board")state=await receiveBoard(old,profile,eligible(),peer,packet);
        else state=packet.kind==="chat"?receiveBatch(old,eligible(),peer,packet):mergeLetter(old,{...peer,packet});
      }else if(command?.op==="enable"){
        contact(command.peer);
        if(command.packet.kind==="mirror"){
          if(!available(command.packet.root,command.packet.tag))throw new RoomRejected();
          state=sentMirror(old,command.peer,command.packet);
        }else state=activate(old,command.peer,command.packet);
      }else if(command?.op==="restore"){
        const k=keeperFor(old,command.tag,command.root,command.peer);
        if(!k)throw new RoomRejected();
        contact(command.root);contact(command.peer);
        state=changeKeeper(old,k,true);
      }else if(command?.op==="audience"){
        if(!available(command.peer,command.tag))throw new RoomRejected();
        state=audiencePulse(old,command.tag,command.peer,command.session,command.presence);
      }else if(command?.op==="forgetUnsent"){
        state=forgetUnsent(old,command.tag,command.peer,command.id);
      }else if(command?.op==="say"){
        const {tag,peer,channel,text}=command;
        if(!available(peer,tag))throw Error("Сервер недоступен.");
        state=enqueueText(old,tag,peer,channel,text,command.topic,command.move,command.control,command.srv);
      }else if(command?.op==="sync"){
        const {tag,peer,host}=command,other=contact(peer);
        const s=streamFor(old,tag,peer,host);
        let packet:Board|Batch|Mirror|undefined;
        if(command.root){
          const k=keeperFor(old,tag,command.root,peer);
          if(!k||!mirrorReady(old,k)||!available(command.root,tag))throw new RoomRejected();
          packet=await makeMirror(old,k,value=>cryptoAccount.communityData(session,profile,"write",value,"channel-history"),
            async batch=>{
              const inner=await cryptoAccount.roomExchange(session,profile,contact(k.root),k.root.device,true,batch);
              if(typeof inner!=="string")throw new RoomRejected();
              return inner;
            });
        }else packet=s&&readyPacket(old,s);
        if(packet){
          if(packet.kind!=="mirror"&&(host?(!person.primary||!ownRoom(tag)):!available(peer,tag)))throw new RoomRejected();
          const token=await cryptoAccount.roomExchange(session,profile,other,peer.device,true,packet);
          if(typeof token!=="string")throw new RoomRejected();
          const hash=await digest(token),stream=await digest([owner,peer.id,peer.device,tag,packet.kind].join("|"));
          guard();
          if(window.localStorage.getItem(key)!==raw)throw Error("Лента изменилась.");
          if(profile==="fast"){
            const result=await airRequest<{id:string}>("airChannelSync",{contact:peer.id,device:peer.device,token,stream,epoch:packet.epoch});
            if(result?.id!==hash)throw Error("Ожидание доставки.");
          }else{
            if(!torSessionOpen()||!window.altNetSecurity?.mailChannel||
              await window.altNetSecurity.mailChannel(peer.id,peer.device,token)!==true)throw Error("Ожидание Tor.");
          }
          guard();
          state=packet.kind==="mirror"?sentMirror(old,peer,packet):activate(old,peer,packet);
        }
      }else if(command?.op==="prepare"){
        const {tag,peer,reply}=command,other=contact(peer);
        let packet:Packet;
        if(command.root){
          if(!available(command.root,tag))throw new RoomRejected();
          packet=hello(old,tag,command.root,peer,command.end);
        }else if(command.quit){
          const board=boardFrom(old,tag,peer);
          if(!board?.group||board.chat===undefined||!available(peer,tag))throw new RoomRejected();
          state={...old,sent:Math.max(old.sent+1,board.chat+1,Date.now())};
          packet={kind:"chat",tag,epoch:board.epoch,seq:state.sent,entries:[],quit:true};
        }else if(command.connect){
          const board=boardFrom(old,tag,peer);
          if(!available(peer,tag)||board?.chat===undefined||(!board.cinema?.audience&&!canConnect(board)))throw new RoomRejected();
          const s=streamFor(old,tag,peer,false);
          state={...old,sent:Math.max(old.sent+1,Date.now())};
          packet={kind:"chat",tag,epoch:board.epoch,seq:state.sent,entries:s?.pending.slice(0,8)??[]};
        }else if(!reply){
          if(!person.primary||!ownRoom(tag))throw Error("Объявление недоступно.");
          packet=snapshotFor(hosted(old,tag),peer);
        }else{
          const board=old.inbox.find(l=>samePeer(l,peer)&&l.packet.tag===tag&&l.packet.kind==="board")?.packet;
          if(!hasRoom(other,tag)||board?.kind!=="board"||!["writer","moderator"].includes(board.role)||
            !board.channels.some(c=>c.id===reply.channel)||reply.remove&&
            (board.role!=="moderator"||!board.posts.some(p=>p.id===reply.remove&&p.channel===reply.channel)))throw Error("Нет доступа к каналу.");
          state={...old,sent:Math.max(old.sent+1,Date.now())};
          if(board.portal&&(reply.remove||!portalWrite(board,reply.channel)))throw new RoomRejected();
          packet={kind:"proposal",tag,...(board.portal?{rev:board.portal.rev}:{}),seq:state.sent,epoch:board.epoch,channel:reply.channel,text:reply.text.trim(),remove:reply.remove};
        }
        const token=await cryptoAccount.roomExchange(session,profile,other,peer.device,true,packet);
        if(typeof token!=="string")throw Error();
        envelope={token,peer:{id:peer.id,device:peer.device},tag,packet};
      }
      const updated=state===old?raw:await cryptoAccount.communityData(session,profile,"write",JSON.stringify(state),"channels");
      guard();
      if(window.localStorage.getItem(key)!==raw)throw Error("Лента изменилась в другом окне.");
      if(updated!==null&&state!==old){
        window.localStorage.setItem(key,updated);
        window.dispatchEvent(new Event("altnet:rooms"));
      }
      const visible={...state,inbox:state.inbox.filter(l=>{
        try{contact(l);return true;}catch{return false;}
      })};
      if(updated!==null&&(!command||state!==old)){
        await this.deviceSpace(profile,(s,by)=>{
          guard();
          captureChannels(s,by,visible,owner,(id,tag)=>{
            const p=id===owner?(person.primary?person:undefined):person.contacts.find(c=>c.id===id);
            const group=id===owner?hosted(visible,tag).group:undefined;
            if(group)return group.name;
            const source=visible.inbox.find(l=>l.id===id&&l.packet.tag===tag&&l.packet.kind==="board");
            if(source?.packet.kind==="board"&&source.packet.group)return joined(visible,source,tag,source.packet.epoch)?source.packet.group.name:undefined;
            return p?.showcase?.items.map(readAnnouncement).find(a=>a?.tag===tag)?.name;
          });
        }).catch(()=>window.dispatchEvent(new Event("altnet:copy-paused")));
        guard();
      }
      if(!envelope)return {...transfer,state:visible,link};
      const {token,peer,tag,packet}=envelope;
      const quit=packet.kind==="chat"&&!!packet.quit;
      const automatic=packet.kind==="mirror"||packet.kind==="chat"&&!quit&&!packet.claim||packet.kind==="board"&&!packet.offer&&packet.chat!==undefined;
      const hash=await digest(token),stream=await digest([owner,peer.id,peer.device,tag,packet.kind].join("|"));
      guard();
      return {state:visible,ticket:pass,prepared:{hash,peer,quit,keeper:packet.kind==="mirror",end:packet.kind==="mirror"&&packet.end,send:async()=>{
        guard();
        if(pass&&pass.expires<=Date.now())throw Error("Срок ссылки истёк.");
        if(window.localStorage.getItem(key)!==updated)throw Error("Доступ изменился. Подготовьте версию заново.");
        // Вызов из обработчика нажатия до первого await. Нативная панель
        // проверяет жест, а в анонимном профиле дополнительно запрашивает пароль.
        if(profile==="fast"){
          const result=await airRequest<{id:string}>("airReputationSend",{contact:peer.id,device:peer.device,token,
            ...(packet.kind!=="proposal"?{stream,epoch:automatic&&!(packet.kind==="mirror"&&packet.end)?packet.epoch:0}:{})});
          if(result?.id!==hash)throw Error("Доставка недоступна.");
        }else await this.mailbox({op:"queue",issuer:peer.id,device:peer.device,kind:"community",id:tag,packet:token,
          ...(automatic?{chat:packet.kind==="mirror"?(packet.end?"stop":"mirror"):"on"}:{})});
        guard();
        if(quit)await this.rooms(profile,owner,{op:"joinGroup",peer,tag,epoch:packet.epoch,accept:false});
        else if(automatic)await this.rooms(profile,owner,{op:"enable",peer,packet});
      }}};
    };
    const work=this.roomWrites.then(run);
    this.roomWrites=work.then(()=>{},()=>{});
    return work;
  }
  private membershipWrites:Promise<void>=Promise.resolve();
  memberships(profile:Profile,owner:string,change?:Membership) {
    checkProfile(profile);
    const signal=this.begin();
    const update=async()=>{
      const current=()=>{
        this.guard(signal);
        const live=this.requireLive();
        if(live.session.personas[profile].id!==owner || this.syncProfile()!==profile)throw Error(closed);
        if(change?.join){
          const snapshot=this.getSnapshot(),person=snapshot.profiles?.[profile];
          if(!person || !directory(person,[],snapshot.reputation?.[profile]??[]).some(c=>!c.mine&&c.id===change.id))
            throw Error("Объявление недоступно.");
        }
        return live.session;
      };
      const device=current().deviceIds[profile];
      const key="altnet.communities.v1."+await digest(profile+"|"+owner+"|"+device);
      const session=current(),raw=window.localStorage.getItem(key);
      const saved=raw===null?[]:readMemberships(JSON.parse(await cryptoAccount.communityData(session,profile,"read",raw)));
      current();
      if(!change)return saved;
      const next=saved.filter(id=>id!==change.id);
      if(change.join)next.push(change.id);
      const data=await cryptoAccount.communityData(current(),profile,"write",JSON.stringify(readMemberships(next)));
      current();
      if(window.localStorage.getItem(key)!==raw)throw Error("Список уже изменён.");
      window.localStorage.setItem(key,data);
      return next;
    };
    const work=this.membershipWrites.then(update);
    this.membershipWrites=work.then(()=>{},()=>{});
    return work;
  }
  private anonymousNews:Shelf["news"]=[];
  private anonymousViews:Shelf["history"]=[];
  async sharedArtwork(profile:Profile,by:string,id:string){
    const signal=this.begin();
    const replica=await this.replica(this.requireLive(),profile,signal);
    const file=await replica.library.open(by,id);
    replica.check();
    return file;
  }
  // Передача другим устройствам требует отдельного разрешения на обоих концах.
  async sharedStory(profile:Profile,by:string,id:string){
    checkProfile(profile);
    const signal=this.begin();
    const replica=await this.replica(this.requireLive(),profile,signal);
    const draft=await replica.album.open(by,id);
    const latest=await this.deviceSpace(profile);
    if(!latest.remoteStories.some(x=>x.by===by&&x.id===id&&x.ready))throw Error(closed);
    return draft;
  }
  async storyArchive(profile:Profile,change?:ArchiveChange,music=false){
    checkProfile(profile);
    const signal=this.begin(),session=this.requireLive().session;
    const check=()=>{
      this.guard(signal);
      if(this.requireLive().session!==session||this.syncProfile()!==profile)throw Error(closed);
    };
    const work=this.shelfWrites.then(()=>{check();return storyArchive(session,profile,this.spaceStore??window.localStorage,check,change,music);});
    this.shelfWrites=work.then(()=>{},()=>{});
    const view=await work;
    if(!music&&change&&change.op!=="read"&&typeof window!=="undefined")window.dispatchEvent(new Event("altnet-archive"));
    return view;
  }
  async motionShelf(profile:Profile,change?:import("./motionShelf").MotionChange){
    checkProfile(profile);
    const signal=this.begin();
    const update=async()=>{
      const session=this.requireLive().session;
      const check=()=>{
        this.guard(signal);
        if(this.requireLive().session!==session||this.syncProfile()!==profile)throw Error(closed);
      };
      check();
      const rows=await editMotion(session,profile,this.spaceStore??window.localStorage,check,change);
      if(change){
        const replica=await this.replica(this.requireLive(),profile,signal);
        if(replica.s.library)await this.deviceSpace(profile,s=>{check();s.libraryRev=++s.clock;});
      }
      return rows;
    };
    const work=this.shelfWrites.then(update);
    this.shelfWrites=work.then(()=>{},()=>{});
    return work;
  }
  private shelfWrites:Promise<void>=Promise.resolve();
  async offlineMusic(profile:Profile,owner:string,section:"music"|"video"="music"){
    checkProfile(profile);
    const signal=this.begin();
    const current=()=>{
      this.guard(signal);
      const live=this.requireLive();
      if(live.session.personas[profile].id!==owner||this.syncProfile()!==profile)throw Error(closed);
      return live.session;
    };
    const scope=await digest((section==="music"?"altwave-v1|":"altcinema-v1|")+profile+"|"+owner+"|"+current().deviceIds[profile]);
    current();
    return {scope,profile,section,signal,check:()=>{current();},async cipher(mode:"read"|"write",text:string){
      const result=await cryptoAccount.offlineMusicData(current(),scope,mode,text);
      current();
      return result;
    }};
  }
  setJournalSync(owner:string,enabled:boolean){
    return this.updateMovies("fast",owner,undefined,enabled);
  }
  movieShelf(profile:Profile,owner:string,change?:MovieChange) {
    return this.updateMovies(profile,owner,change);
  }
  private updateMovies(profile:Profile,owner:string,change?:MovieChange,sync?:boolean) {
    checkProfile(profile);
    const signal=this.begin();
    const update=async()=>{
      const current=()=>{
        this.guard(signal);
        const live=this.requireLive();
        if(live.session.personas[profile].id!==owner || this.syncProfile()!==profile)throw Error(closed);
        return live.session;
      };
      const device=current().deviceIds[profile];
      const key="altnet.movies.v1."+await digest(profile+"|"+owner+"|"+device);
      const session=current();
      const raw=window.localStorage.getItem(key);
      const shelf=raw===null?emptyShelf():readShelf(JSON.parse(await cryptoAccount.movieShelfData(session,profile,"read",raw)));
      current();
      const anon=profile==="anon";
      if(anon){
        shelf.history=this.anonymousViews.map(c=>({...c}));
        const news=this.anonymousNews?.filter(n=>shelf.following.includes(n.author));
        if(news?.length)shelf.news=news.map(n=>({...n}));
      }
      if(!anon&&(!change||change.op==="collection"||change.op==="collect"||change.op==="opinion")){
        const edit=change;
        const replica=await this.deviceSpace(profile,(sync!==undefined||edit)?(s,by)=>{
          const live=current();
          if(by!==device)throw Error(closed);
          if(sync!==undefined){
            if(sync)enableJournal(s,shelf);
            else delete s.journalSync;
          }else if(edit&&s.filmRows){
            editDeviceJournal(s,by,edit,id=>live.personas.fast.devices.some(d=>d.id===id&&!d.revoked));
          }
        }:undefined);
        current();
        if(replica.personalJournal)return {...shelf,...replica.personalJournal};
      }
      if(!change)return shelf;
      const next=editShelf(shelf,change);
      if(anon && (change.op==="arrival"||change.op==="readNews")){
        this.anonymousNews=next.news;return next;
      }
      if(anon && (change.op==="watch" || change.op==="forget")){
        this.anonymousViews=next.history.map(c=>({...c}));
        return next;
      }
      const data=await cryptoAccount.movieShelfData(current(),profile,"write",JSON.stringify(anon?{...next,history:[],news:undefined}:next));
      current();
      if(window.localStorage.getItem(key)!==raw)throw Error("Список уже изменён.");
      window.localStorage.setItem(key,data);
      if(anon)this.anonymousNews=next.news;
      return next;
    };
    const work=this.shelfWrites.then(update);
    this.shelfWrites=work.then(()=>{},()=>{});
    return work;
  }
  async publicationRatings(profile:Profile,owner:string) {
    checkProfile(profile);
    const signal=this.begin(),live=this.requireLive();
    if(this.syncProfile()!==profile||live.session.personas[profile].id!==owner)throw Error(closed);
    const records=live.book.receivedReputation?.[profile]??[];
    const contacts=live.cards[profile].flatMap((card,i)=>live.book[profile][i].removed?[]:[{id:card.id,card:live.book[profile][i].token}]);
    const accepted=new Set(records.filter(r=>r.token.startsWith("alt://reputation/v2/")).map(r=>r.id));
    const ratings=await summarizeRatings(profile,owner,contacts,records.map(r=>r.token),"content",signal,accepted);
    await this.fresh(live,signal);
    if(this.syncProfile()!==profile)throw Error(closed);
    return ratings;
  }
  async getReputationSummary(profile:Profile,kind:ReputationKind,id:string):Promise<ReputationSummary> {
    checkProfile(profile);
    const signal=this.begin(),live=this.requireLive();
    const contacts=live.cards[profile].flatMap((card,i)=>live.book[profile][i].removed ? [] :
      [{id:card.id,card:live.book[profile][i].token}]);
    const records=live.book.receivedReputation?.[profile] ?? [];
    const documents=records.map(row=>row.token);
    const acceptedV2=new Set(records.filter(row=>row.token.startsWith("alt://reputation/v2/")).map(row=>row.id));
    const result=await summarizeReputation(profile,live.session.personas[profile].id,contacts,documents,{kind,id},signal,acceptedV2);
    await this.fresh(live,signal);
    return result;
  }
  async removeReceivedReputation(profile:Profile,id:string) {
    checkProfile(profile);
    if(!pin.test(id)) throw Error("Некорректный идентификатор оценки.");
    const signal=this.begin(),live=this.requireLive();
    const inbox=live.book.receivedReputation ?? {anon:[],fast:[]};
    if(!inbox[profile].some(row=>row.id===id)) throw Error("Оценка не найдена.");
    if(inbox[profile].find(row=>row.id===id)?.token.startsWith("alt://reputation/v2/"))
      throw Error("Историю подписанных оценок нельзя удалить: она защищает от повторной доставки старых отметок.");
    if(nativePanel() && await this.edit(profile,{op:"removeRating",id}))return;
    const next={...inbox,[profile]:inbox[profile].filter(row=>row.id!==id)};
    await this.save(live.session,live.row.vault,{...live.book,receivedReputation:next},live,signal);
  }
  private reputationError(message?:string) {
    if(this.snapshot.status==="unlocked" && this.snapshot.reputationDeliveryError!==message)
      this.publish({...this.snapshot,reputationDeliveryError:message});
  }
  async receiveFastReputation() {
    if(this.receivingReputation) return;
    const signal=this.begin(),live=this.requireLive();
    if(getPrivacyProfile()!=="fast") return;
    this.receivingReputation=true;
    try {
      const item=await airRequest<unknown>("airReputationNext",{});
      this.guard(signal);
      if(this.live!==live || getPrivacyProfile()!=="fast") return;
      if(item===null) { this.reputationError(); return; }
      if(validReputationDelivery(item,true)&&item.token.startsWith("alt://community/v1/")){
        const receipt={id:item.id,sender:item.sender,device:item.device};
        let rejected=false;
        try{
          if(await digest(item.token)!==item.id)throw new RoomRejected();
          await this.rooms("fast",live.session.personas.fast.id,{op:"incoming",id:item.sender,device:item.device,token:item.token});
        }catch(e){if(!(e instanceof RoomRejected))throw e;rejected=true;}
        await this.fresh(live,signal);
        if(getPrivacyProfile()!=="fast")return;
        await airRequest(rejected?"airReputationDiscard":"airReputationAck",receipt);
        return rejected?"rejected" as const:"accepted" as const;
      }
      if(!validReputationDelivery(item)) throw Error("Некорректная запись сетевой репутации.");
      const receipt={id:item.id,sender:item.sender,device:item.device};
      let docs:string[]=[];
      const reject=async()=> {
        await this.fresh(live,signal);
        if(getPrivacyProfile()==="fast") await airRequest("airReputationDiscard",receipt);
      };
      try {
        const index=live.cards.fast.findIndex((card,i)=>card.id===item.sender && !live.book.fast[i].removed);
        if(index<0 || !live.cards.fast[index].devices.some(device=>device.id===item.device && !device.revoked) ||
            await digest(item.token)!==item.id) throw Error("Отправитель или устройство не подтверждены.");
        const checked=item.token.startsWith(GRAPH_PREFIX)
          ? await inspectReputationGraph(item.token,"fast",live.book.fast[index].token)
          : await inspectReputationStatement(item.token,"fast",live.book.fast[index].token);
        if(checked.issuer!==item.sender) throw Error("Автор подписи не совпадает с отправителем.");
        docs="events" in checked ? checked.events : [canonicalReputationStatement(item.token)];
      } catch {
        this.guard(signal);
        await reject();
        return "rejected" as const;
      }
      await this.fresh(live,signal);
      if(getPrivacyProfile()!=="fast") return;
      const inbox=live.book.receivedReputation ?? {anon:[],fast:[]};
      const additions=await Promise.all(docs.map(async token=>({id:await digest(token),sender:item.sender,token})));
      const contains=(rows:typeof inbox.fast,row:typeof additions[number])=>rows.some(existing=>existing.sender===row.sender && sameReputationDocument(existing.token,row.token));
      if(additions.some(row=>!contains(inbox.fast,row))) {
        // Quota and storage errors are retryable. Leave the authenticated
        // message pending instead of acknowledging or rejecting it.
        const next=await validateReputationInbox({...inbox,fast:[...inbox.fast,...additions.filter(row=>!contains(inbox.fast,row))]});
        await this.save(live.session,live.row.vault,{...live.book,receivedReputation:next},live,signal);
      }
      this.guard(signal);
      const current=this.requireLive();
      if(getPrivacyProfile()!=="fast" || current.session.personas.fast.id!==live.session.personas.fast.id ||
          !additions.every(item=>contains(current.book.receivedReputation?.fast??[],item))) return;
      await this.fresh(current,signal);
      // The book commit can merge a concurrent contact update. Do not ACK a
      // statement authenticated only against the snapshot from before that
      // update; leave it queued for revalidation on the next poll instead.
      const currentIndex=current.cards.fast.findIndex((card,i)=>card.id===item.sender && !current.book.fast[i].removed);
      if(currentIndex<0 || !current.cards.fast[currentIndex].devices.some(device=>device.id===item.device && !device.revoked)) return;
      try {
        const checked=item.token.startsWith(GRAPH_PREFIX)
          ? await inspectReputationGraph(item.token,"fast",current.book.fast[currentIndex].token)
          : await inspectReputationStatement(item.token,"fast",current.book.fast[currentIndex].token);
        if(checked.issuer!==item.sender) return;
      } catch { return; }
      await this.fresh(current,signal);
      if(getPrivacyProfile()!=="fast") return;
      await airRequest("airReputationAck",receipt);
      this.reputationError();
      return "accepted" as const;
    } catch (error) {
      if(!signal.aborted && this.live && getPrivacyProfile()==="fast")
        this.reputationError("Не удалось сохранить полученную оценку. Проверьте место и полученные оценки.");
      throw error;
    } finally { this.receivingReputation=false; }
  }
  async changeNativePassword() {
    const signal=this.begin(),live=this.requireLive();
    const changed=await requestPasswordChange(live.row.revision);
    if (changed && !signal.aborted) this.lock();
    return changed;
  }
  async changePassword(currentPassword:string, newPassword:string) {
    if (nativePanel()) throw Error("Для изменения пароля используйте системное окно AltNet.");
    const signal=this.begin(), live=this.requireLive();
    this.quick.clear();
    const next=await cryptoAccount.changeAccountPassword(live.session,live.row.vault,currentPassword,newPassword);
    this.guard(signal);
    await this.save(next.session,next.vault,live.book,live,signal);
  }
  async revokePair(profile:Profile,deviceId:string){
    checkProfile(profile);
    if(nativePanel()&&await this.edit(profile,{op:"revokePair",id:deviceId}))return;
    await this.mutate(session=>cryptoAccount.revokePair(session,profile,deviceId));
  }
  async revokeDevice(profile:Profile, deviceId:string) {
    checkProfile(profile);
    if(nativePanel() && await this.edit(profile,{op:"revoke",id:deviceId}))return;
    await this.mutate(session=>cryptoAccount.revokeDevice(session,profile,deviceId));
  }
  async bindFastCertificate() {
    if(nativePanel() && await this.edit("fast",{op:"bind"}))return;
    const cert=await this.readCertificate();
    if (!cert) throw new Error("Сертификат локального устройства недоступен.");
    await this.mutate(session=>cryptoAccount.bindFastCertificate(session,cert));
  }
  async createEnrollment(input:{deviceName:string;password:string}) {
    const signal=this.begin(); await this.emptyOnly(signal);
    const {deviceName,password}=input;
    const result=await cryptoAccount.createEnrollment({deviceName,password,fastCertSha256:await nativeCertificate()});
    this.guard(signal); return result;
  }
  async inspectEnrollment(request:string,code?:string) {
    const signal=this.begin(); this.requireLive();
    const result=await cryptoAccount.inspectEnrollment(request,code);
    this.guard(signal); return result;
  }
  async approveEnrollment(request:string,pairingCode:string) {
    if(nativePanel()) {
      const result=await this.edit(getPrivacyProfile(),{op:"approve",request,pairingCode});
      if(result)return result;
    }
    const signal=this.begin();
    const work=this.writes.then(async()=>{
      const live=this.requireLive();
      await this.fresh(live,signal);
      const next=await cryptoAccount.approveEnrollment(live.session,request,pairingCode,JSON.stringify(live.book));
      await this.commit(next.session,next.vault,live.book,live,signal);
      return next.response;
    });
    this.writes=work.then(()=>{},()=>{});
    return work;
  }
  async finishEnrollment(pending:string,password:string,response:string,expectedFastFingerprint:string) {
    const signal=this.begin(); await this.emptyOnly(signal);
    const next=await cryptoAccount.finishEnrollment(pending,password,response,expectedFastFingerprint);
    const book:Book=next.transferredBook===undefined ? empty() : JSON.parse(next.transferredBook);
    await this.save(next.session,next.vault,book,0,signal);
  }
  async airBook(includeOwnDevices=false) {
    if (getPrivacyProfile()!=="fast") throw Error("Выберите быстрый профиль.");
    const signal=this.begin(), live=this.requireLive();
    const endpoint=await airRequest<AirEndpoint>("airEndpoint",{device:live.session.deviceIds.fast});
    const own=await cryptoAccount.airCard(live.session,endpoint);
    const allowed=fastPartners(live);
    const contacts=allowed.filter(c=>c.air);
    const me:AirMember={...endpoint,id:live.session.personas.fast.id,name:live.session.personas.fast.callsign};
    const sync=await cryptoAccount.fastSyncKeys(live.session,allowed);
    const ownPeers:{id:string;device:string;key:string;since:number}[]=[];
    if(includeOwnDevices) for(const device of live.session.personas.fast.devices) {
      if(device.revoked || device.id===live.session.deviceIds.fast)continue;
      const key=await cryptoAccount.ownDeviceTransportKey(live.session,"fast",device.id);
      try {
        const encoded=btoa(String.fromCharCode(...key)).replace(/\+/g,"-").replace(/\//g,"_").replace(/=+$/,"");
        ownPeers.push({id:live.session.personas.fast.id,device:device.id,key:encoded,since:0});
      } finally {key.fill(0);}
    }
    await this.fresh(live,signal);
    const trustedSince=Object.fromEntries(live.cards.fast.map((c,i)=>[c.id,live.book.fast[i].trustedSince??0]));
    const versions=await Promise.all(contacts.map(async c=>({device:c.air!.device,hash:await digest(c.token)})));
    // Только CID из уже проверенных подписанных карточек быстрого профиля.
    const sites=Object.fromEntries([live.session.personas.fast,...allowed]
      .filter(c=>c.showcase?.items.length).map(c=>[c.id,c.showcase!.items.map(item=>item.cid)]));
    return {me,own,sync:{...sync,sites,peers:[...sync.peers.map(p=>({...p,since:trustedSince[p.id]??0,entryTrust:entryTrust(live,p.id)})),...ownPeers]},versions,contacts:contacts.map(c=>({member:{...c.air!,id:c.id,name:c.callsign},card:c.token}))};
  }
  async applyFastUpdate(sender:string,device:string,token:string,inRoom:boolean) {
    const signal=this.begin(), live=this.requireLive();
    if(getPrivacyProfile()!=="fast") throw Error("Выберите быстрый профиль.");
    const i=live.cards.fast.findIndex(c=>c.id===sender);
    if(i<0 || live.book.fast[i].removed) throw Error("Отправитель отсутствует в проверенных контактах.");
    const prior=live.cards.fast[i];
    const next=await cryptoAccount.updateInvitation(prior.token,token,"fast");
    if(!next.air || next.air.device!==device || !prior.devices.some(d=>!d.revoked && d.id===device))
      throw Error("Устройство отправителя не подтверждено.");
    // A contact can have several current devices. Keep the selected route for equal revisions.
    if(token===prior.token || (prior.air && prior.revision===next.revision && prior.air.device!==device)) return;
    // Defer additions and cosmetic changes while a call owns the native session.
    // A revoked device or changed active route must still invalidate the session immediately.
    const removedDevice=prior.devices.some(d=>!d.revoked && !next.devices.some(v=>v.id===d.id && !v.revoked && v.certSha256===d.certSha256));
    const changedRoute=prior.air && (next.air.certificate!==prior.air.certificate || next.air.address!==prior.air.address);
    if(inRoom && !removedDevice && !changedRoute) return "defer";
    if(this.live!==live || signal.aborted || getPrivacyProfile()!=="fast") return;
    const list=[...live.book.fast];list[i]={...list[i],token,removed:false};
    await this.save(live.session,live.row.vault,{...live.book,fast:list},live,signal);
  }
  async checkAirInvite(invite:AirInvite) {
    const signal=this.begin(), live=this.requireLive();
    if(getPrivacyProfile()!=="fast" || invite.cards.length<2 || invite.cards.length>8) throw Error("Некорректный состав эфира.");
    const members:AirMember[]=[];
    for (const token of invite.cards) {
      const card=await cryptoAccount.inspectInvitation(token,"fast");
      if (!card.air) throw Error("Участник не подтвердил голосовой адрес.");
      const i=live.cards.fast.findIndex(c=>c.id===card.id);
      if (card.id===live.session.personas.fast.id) {
        await cryptoAccount.updateInvitation(cryptoAccount.invitation(live.session,"fast"),token,"fast");
        if (card.air.device!==live.session.deviceIds.fast) throw Error("Приглашено другое устройство.");
      } else if (i>=0) {
        if(live.book.fast[i].removed) throw Error("Участник удалён из ваших контактов.");
        await cryptoAccount.updateInvitation(live.cards.fast[i].token,token,"fast");
      } else if(card.id===invite.sender) throw Error("Приглашение от неизвестного контакта.");
      members.push({...card.air,id:card.id,name:card.callsign});
    }
    if (!members.some(m=>m.id===invite.sender) || !members.some(m=>m.id===live.session.personas.fast.id)
        || new Set(members.map(m=>m.id)).size!==members.length) throw Error("Некорректный состав эфира.");
    await this.fresh(live,signal);
    return members;
  }
  async exportCard(profile:Profile,plain=false) {
    checkProfile(profile);
    const signal=this.begin(), live=this.requireLive();
    await this.fresh(live,signal);
    if(plain){
      const {chain}=await cardHistory(cryptoAccount.invitation(live.session,profile),profile);
      await this.fresh(live,signal);
      return plainCard(chain);
    }
    if (profile==="fast" && typeof window!=="undefined" && window.altNetVoice?.air && getPrivacyProfile()==="fast") {
      let route:AirEndpoint;
      try {route=await airRequest<AirEndpoint>("airEndpoint",{device:live.session.deviceIds.fast});}
      catch {await this.fresh(live,signal);return cryptoAccount.invitation(live.session,profile);}
      const token=await cryptoAccount.airCard(live.session,route);
      await this.fresh(live,signal);
      return token;
    }
    return cryptoAccount.invitation(live.session,profile);
  }
  async inspectLink(candidate:import("../rtc/contactAir").LinkCandidate) {
    const live=this.requireLive(), signal=this.begin();
    if(getPrivacyProfile()!=="fast") throw Error("Выберите быстрый профиль.");
    const card=await cryptoAccount.inspectInvitation(candidate.card,"fast");
    const cert=card.air?.certificate;
    if(!cert || card.air?.address!==candidate.address || (candidate.owner && card.id!==candidate.owner)
      || card.id===live.session.personas.fast.id) throw Error("Подпись профиля не соответствует соединению.");
    const hash=await crypto.subtle.digest("SHA-256",Uint8Array.from(atob(cert),c=>c.charCodeAt(0)));
    if(Array.from(new Uint8Array(hash),b=>b.toString(16).padStart(2,"0")).join("")!==candidate.pin)
      throw Error("Сертификат устройства не соответствует приглашению.");
    const index=live.cards.fast.findIndex(c=>c.id===card.id);
    if(index>=0 && live.book.fast[index].removed) throw Error("Контакт ранее удалён. Нужна отдельная сверка.");
    if(index>=0) await cryptoAccount.updateInvitation(live.cards.fast[index].token,candidate.card,"fast");
    await this.fresh(live,signal);
    return view(card);
  }
  async acceptLink(candidate:import("../rtc/contactAir").LinkCandidate) {
    const contact=await this.inspectLink(candidate);
    return this.accept("fast",candidate.card,contact.fingerprint);
  }
  async inspectContact(profile:Profile,token:string) {
    checkProfile(profile);
    const signal=this.begin(); this.requireLive();
    const card=await cryptoAccount.inspectInvitation(token,profile);
    this.guard(signal); return view(card);
  }
  private async accept(profile:Profile,token:string,typed?:string) {
    checkProfile(profile);
    const signal=this.begin(), live=this.requireLive();
    const card=typed === undefined ? await cryptoAccount.inspectInvitation(token,profile) :
      await cryptoAccount.confirmInvitation(token,typed,profile);
    if (card.id === live.session.personas[profile].id) throw new Error("Это ваша собственная карточка.");
    const i=live.cards[profile].findIndex(c=>c.id===card.id), list=[...live.book[profile]];
    if (i >= 0) {
      if (list[i].removed && typed === undefined) throw new Error("Подтвердите отпечаток контакта заново.");
      await cryptoAccount.updateInvitation(list[i].token,token,profile);
      if (!list[i].removed && list[i].token === token) { await this.fresh(live,signal); return; }
      list[i]={...list[i],token,removed:false,...(list[i].removed?{trustedSince:Math.floor(Date.now()/1000)}:{})};
    } else {
      if (typed === undefined) throw new Error("Сначала сверьте отпечаток контакта.");
      if (list.length >= 256) throw new Error("Адресная книга заполнена.");
      list.push({token,removed:false,trustedSince:Math.floor(Date.now()/1000)});
    }
    await this.save(live.session,live.row.vault,{...live.book,[profile]:list},live,signal);
  }
  async trustContact(profile:Profile,token:string,fingerprint:string) {
    if (!fingerprint) throw new Error("Введите сверенный отпечаток.");
    if(nativePanel() && await this.edit(profile,{op:"trust",token,fingerprint}))return;
    return this.accept(profile,token,fingerprint);
  }
  async updateContact(profile:Profile,token:string) {
    if(nativePanel() && await this.edit(profile,{op:"update",token}))return;
    return this.accept(profile,token);
  }
  async removeContact(profile:Profile,id:string) {
    checkProfile(profile);
    const signal=this.begin(), live=this.requireLive(), i=live.cards[profile].findIndex(c=>c.id===id);
    if (i < 0 || live.book[profile][i].removed) throw new Error("Контакт не найден.");
    if(nativePanel() && await this.edit(profile,{op:"remove",id}))return;
    const list=[...live.book[profile]]; list[i]={...list[i],removed:true};
    await this.save(live.session,live.row.vault,{...live.book,[profile]:list},live,signal);
  }
  private async voiceMatch(localCert:string,peerCert:string,contactId?:string) {
    if (getPrivacyProfile() !== "fast") throw new Error("Голосовая сессия требует быстрого профиля.");
    if (!pin.test(localCert) || !pin.test(peerCert) || localCert===peerCert) throw new Error("Не удалось подтвердить сертификаты эфира.");
    const signal=this.begin(), live=this.requireLive();
    const persona=live.session.personas.fast;
    const own=persona.devices.filter(d=>!d.revoked && d.certSha256===localCert);
    const contacts=live.cards.fast.flatMap((card,i)=>live.book.fast[i].removed ? [] :
      card.devices.filter(d=>!d.revoked && d.certSha256).map(device=>({card,device})));
    const peers=contacts.filter(({device})=>device.certSha256===peerCert);
    if (own.length!==1 || own[0].id!==live.session.deviceIds.fast || peers.length!==1 ||
        contacts.some(({device})=>device.certSha256===localCert) || persona.devices.some(d=>!d.revoked && d.certSha256===peerCert) ||
        (contactId !== undefined && peers[0].card.id!==contactId)) throw new Error("Устройство отсутствует в подтверждённом списке или совпадение неоднозначно.");
    await this.fresh(live,signal);
    if (getPrivacyProfile() !== "fast") throw new Error("Профиль изменился.");
    return {live,signal,persona,own:own[0],peer:peers[0]};
  }
  async verifyVoicePeer(localCert:string,peerCert:string) {
    const {live,persona,own,peer}=await this.voiceMatch(localCert,peerCert);
    return {self:{id:persona.id,displayName:persona.name,deviceId:own.id},peer:{id:peer.card.id,displayName:peer.card.name,deviceId:peer.device.id},
      selfDeviceList:cryptoAccount.invitation(live.session,"fast"),peerDeviceList:peer.card.token};
  }
  async signVoiceProof(expected:VoiceExpected) {
    const {live,signal,own,peer}=await this.voiceMatch(expected.localCert,expected.peerCert,expected.contactId);
    const proof=await cryptoAccount.signDeviceVoiceProof(live.session,{iss:own.id,aud:peer.device.id,nonce:expected.peerNonce,ownNonce:expected.nonce,cert:expected.localCert,peerCert:expected.peerCert});
    await this.fresh(live,signal);
    if (getPrivacyProfile() !== "fast") throw new Error("Профиль изменился.");
    return proof;
  }
  async verifyVoiceProof(proof:string,expected:VoiceExpected) {
    const {live,signal,own,peer}=await this.voiceMatch(expected.localCert,expected.peerCert,expected.contactId);
    await cryptoAccount.verifyDeviceVoiceProof(peer.device,proof,{iss:peer.device.id,aud:own.id,nonce:expected.nonce,ownNonce:expected.peerNonce,cert:expected.peerCert,peerCert:expected.localCert});
    await this.fresh(live,signal);
    if (getPrivacyProfile() !== "fast") throw new Error("Профиль изменился.");
  }

  /** Только для фонового сеанса. Работаем с копией ключей и временной книгой. */
  static async stageTorDevice(session:Session,row:StoredAccount,device:string,token:string|null,known:string|null,signal:AbortSignal,storage?:SpaceStore) {
    signal.throwIfAborted();
    let staged=row;
    const service=new AccountService({
      async read(){signal.throwIfAborted();return staged;},
      async write(expected,next){signal.throwIfAborted();if(expected!==staged.revision)throw Error(closed);staged=next;},
    },nativeCertificate,()=>"anon",storage);
    const copy=await cryptoAccount.reopenEditedAccount(session,row.vault);
    try {
      service.setLive(await readBook(copy,row));
      if(token) {
        try {await service.receiveOwnDevicePacket("anon",device,token,true);}
        catch(error) {
          signal.throwIfAborted();
          // receiveOwnDevicePacket can persist a verified roster by itself on
          // an invalid history. Never acknowledge or relay rejected changes.
          if(staged.vault===row.vault || staged.revision!==row.revision+1)throw error;
          return {row:{...row,revision:row.revision+1,vault:staged.vault},
            rejected:true,packet:null,version:null,review:1};
        }
      }
      signal.throwIfAborted();
      const current=await service.ownDeviceSyncVersion("anon");
      const outgoing=current===known?null:await service.prepareOwnDevicePacketForQueue("anon",device,true);
      const status=await service.getOwnDeviceSyncStatus("anon");
      signal.throwIfAborted();
      const unchanged=staged.vault===row.vault && staged.book===row.book && staged.reputation===row.reputation;
      return {row:unchanged?row:{...staged,revision:row.revision+1},rejected:false,packet:outgoing?.packet??null,
        version:outgoing?.version??current,review:status.conflicts.length+status.incomplete.length};
    } finally {service.lock();cryptoAccount.lockAccount(copy);}
  }

  private async ownSyncLocal(live:Loaded,profile:Profile,signal:AbortSignal,allowConflicts=false,renewLocal=false) {
    const {reconcileLocalDeviceSync}=await import("./deviceSyncState");
    const local:import("./deviceSyncState").LocalSyncEntry[]=[];
    for(let i=0;i<live.book[profile].length;i++) {
      const saved=live.book[profile][i],card=live.cards[profile][i];
      local.push({kind:"contact",target:card.id,value:saved.removed?null:{token:saved.token,trustedSince:saved.trustedSince??0}});
    }
    for(const entry of live.book.reputation?.[profile]??[])
      local.push({kind:entry.kind,target:entry.id,value:{mark:entry.mark,label:entry.label}});
    for(const entry of live.book.receivedReputation?.[profile]??[])
      local.push({kind:"received",target:entry.id,value:{sender:entry.sender,token:entry.token}});
    const ownCard=cryptoAccount.invitation(live.session,profile);
    const stored=live.book.deviceSync?.[profile]??[];
    const sign=(event:import("./deviceSync").DeviceSyncEvent)=>cryptoAccount.signOwnDeviceSyncEvent(live.session,profile,event);
    const renewed=(profile==="fast" || renewLocal) && stored.length && live.session.personas[profile].devices.some(d=>d.revoked)
      ? await (await import("./deviceSync")).renewStoredDeviceEvents(profile,ownCard,live.session.deviceIds[profile],stored,sign,signal)
      : null;
    const result=await reconcileLocalDeviceSync(profile,ownCard,live.session.deviceIds[profile],local,
      renewed??stored,sign,signal,allowConflicts);
    return {...result,changed:!!renewed || result.changed};
  }

  /** Только из исходного нажатия. Владелец хранилища проверяет жест, пароль и пакет. */
  async confirmStoredDeviceEdit(profile:Profile,action:Record<string,string>) {
    if(!nativePanel() || !["devicePrepare","deviceReceive","deviceResolve"].includes(action.op))throw Error("Хранилище недоступно.");
    const result=await this.edit(profile,action);
    if(!result)throw Error("Режим хранилища изменился. Откройте профиль заново.");
    if(result==="rosterOnly")throw Error("Список устройств обновлён. История не принята. Проверьте полученный пакет.");
    return result;
  }

  private spaceWrites:Promise<void>=Promise.resolve();
  private async replica(live:Loaded,profile:Profile,signal:AbortSignal){
    const guard=()=>{
      this.guard(signal);
      if(this.live!==live||this.syncProfile()!==profile)throw Error(closed);
    };
    const storage=this.spaceStore??(typeof window!=="undefined"?window.localStorage:undefined);
    return space(live.session,profile,storage,guard);
  }
  async linkedRead(profile:Profile,by:string,id:string,issuer:string,device:string,scope:string){
    const live=this.requireLive(),signal=this.begin(),session=live.session;
    const {check}=this.fileContact(profile,issuer,device);
    const guard=()=>{
      check();
      if(this.requireLive().session!==session||!session.personas[profile].devices.some(d=>d.id===by&&!d.revoked))throw Error(closed);
    };
    let copy=await this.replica(live,profile,signal);
    const f=linkedFile(copy.s,by,id);
    if(f.contact!==issuer||f.device!==device||f.scope!==scope)throw Error(closed);
    await cryptoAccount.checkRead(session,profile,f);
    const meta:Descriptor={id,cid:f.cid,size:f.size,kind:f.kind,expires:f.expires,
      delivery:{scope,caption:f.caption,note:false}};
    const decrypt=await linkedReader(meta,f.contentKey,guard);
    async function refresh(this:AccountService){
      guard();
      if(meta.expires<=Date.now())throw Error(closed);
      // A receipt can change the sealed replica while a video is playing.
      try{copy.check();}catch{
        const next=await this.replica(this.requireLive(),profile,signal);
        if(JSON.stringify(linkedFile(next.s,by,id))!==JSON.stringify(f))throw Error(closed);
        next.check();copy=next;
      }
      guard();
    }
    await refresh.call(this);
    return {meta,decrypt,sent:f.sent,holders:f.holders,grant:f.grant,refresh:refresh.bind(this)};
  }
  async deviceAttachment(profile:Profile,by:string,id:string,index?:number){
    const live=this.requireLive(),signal=this.begin();
    const linked=()=>live.session.personas[profile].devices.some(d=>d.id===by&&!d.revoked&&by!==live.session.deviceIds[profile]);
    if(!linked())throw Error(closed);
    const copy=await this.replica(live,profile,signal);
    const file=await copy.files.download(by,id,index);
    await this.fresh(live,signal);
    // An unrelated acknowledgement may have arrived during scanning. Revalidate this file and consent.
    const current=await this.replica(live,profile,signal);
    const k=by+":"+id,f=current.s.files?.[k];
    current.check();
    if(!current.s.enabled||!current.s.media||!f||f.expires<=Date.now()||
       JSON.stringify(f)!==JSON.stringify(copy.s.files?.[k])||
       f.scope==="mail"&&JSON.stringify(current.s.records["mail:"+id]?.value)!==JSON.stringify(copy.s.records["mail:"+id]?.value))throw Error(closed);
    return file;
  }
  async deviceSpace(profile:Profile,edit?:(s:Space,device:string)=>void){
    const signal=this.begin(),initial=this.requireLive(),device=initial.session.deviceIds[profile];
    const work=this.spaceWrites.then(async()=>{
      for(let tries=0;;tries++){
        const live=this.requireLive();
        if(live.session.deviceIds[profile]!==device)throw Error(closed);
        const replica=await this.replica(live,profile,signal);
        if(edit){
          edit(replica.s,device);
          try{await replica.save();}
          catch(error){
            if(tries<2&&error instanceof Error&&error.message.startsWith("История устройств изменилась"))continue;
            throw error;
          }
        }
        return viewSpace(replica.s,device,by=>live.session.personas[profile].devices.some(d=>d.id===by&&!d.revoked));
      }
    });
    this.spaceWrites=work.then(()=>{},()=>{});
    return work;
  }

  async prepareOwnDevicePacket(profile:Profile,recipient:string,renewLocal=false) {
    return (await this.prepareOwnDevicePacketForQueue(profile,recipient,renewLocal)).packet;
  }

  /** Версия вычисляется по той же зафиксированной книге, из которой создан пакет. */
  async prepareOwnDevicePacketForQueue(profile:Profile,recipient:string,renewLocal=false) {
    checkProfile(profile); const signal=this.begin();
    const work=this.writes.then(async()=>{
      let live=this.requireLive();
      if(this.syncProfile()!==profile)throw Error("Откройте нужный профиль перед синхронизацией.");
      await this.fresh(live,signal);
      // Передавать можно и неразрешённый граф: второе устройство должно
      // узнать все ветви. Незарегистрированное локальное изменение по-прежнему
      // блокируется reconcileLocalDeviceSync до явного выбора пользователя.
      if(!live.session.personas[profile].devices.some(d=>!d.revoked && d.id===recipient && d.id!==live.session.deviceIds[profile]))
        throw Error("Получатель отозван или не подключён.");
      const reconciled=await this.ownSyncLocal(live,profile,signal,true,renewLocal);
      if(reconciled.changed) {
        const journal=live.book.deviceSync??{anon:[],fast:[]};
        await this.commit(live.session,live.row.vault,{...live.book,deviceSync:{...journal,[profile]:reconciled.documents}},live,signal);
        live=this.requireLive();
      }
      const key=await cryptoAccount.ownDeviceSyncKey(live.session,profile,recipient);
      try {
        const {sealDeviceSyncPacket}=await import("./deviceSyncPacket");
        const replica=await this.replica(live,profile,signal);
        const card=cryptoAccount.invitation(live.session,profile);
        const own=live.book.ownReputationV2?.[profile]??[];
        const bytes=new TextEncoder().encode(JSON.stringify([card,reconciled.documents,own])).length;
        const packet=await sealDeviceSyncPacket(profile,card,live.session.deviceIds[profile],
          recipient,reconciled.documents,key,claims=>cryptoAccount.signOwnDeviceSyncPacket(live.session,profile,claims),
          own,replica.exists?await fullPage(replica,recipient,Math.min(112000,157000-bytes)):undefined);
        const version=await this.ownVersionFor(live,profile);
        replica.check();
        await this.fresh(live,signal);
        if(this.syncProfile()!==profile)throw Error("Профиль изменился.");
        return {packet,version};
      } finally {key.fill(0);}
    });
    this.writes=work.then(()=>{},()=>{});return work;
  }

  /** Принять пакет вручную. История и однозначные изменения фиксируются одной транзакцией. */
  async receiveOwnDevicePacket(profile:Profile,sender:string,packet:string,renewLocal=false) {
    checkProfile(profile); const signal=this.begin();
    const work=this.writes.then(async()=>{
      const live=this.requireLive();
      if(this.syncProfile()!==profile)throw Error("Откройте нужный профиль перед синхронизацией.");
      await this.fresh(live,signal);
      const key=await cryptoAccount.ownDeviceSyncKey(live.session,profile,sender);
      let received:Awaited<ReturnType<typeof import("./deviceSyncPacket").openDeviceSyncPacket>>;
      try {
        const {openDeviceSyncPacket,inspectDeviceSyncEnvelope}=await import("./deviceSyncPacket");
        const oldCard=cryptoAccount.invitation(live.session,profile);
        const header=await inspectDeviceSyncEnvelope(packet,profile,oldCard,live.session.deviceIds[profile],key);
        if(header.sender!==sender)throw Error("Пакет относится к другому устройству.");
        try {received=await openDeviceSyncPacket(packet,profile,oldCard,live.session.deviceIds[profile],key);}
        catch(error) {
          if(!header.updatedCard)throw error;
          // A valid signed roster is authoritative independently of the
          // attached causal history. Preserve all old data and never ACK the
          // rejected data packet, but do not continue trusting revoked peers.
          const advanced=await cryptoAccount.advanceOwnCard(live.session,profile,header.updatedCard);
          if(advanced.vault) {
            await this.fresh(live,signal);
            if(this.syncProfile()!==profile)throw Error("Профиль изменился.");
            await this.commit(advanced.session,advanced.vault,live.book,live,signal);
          }
          throw Error("Карточка устройств обновлена. История изменений требует отдельной проверки; пакет не подтверждён.");
        }
      } finally {key.fill(0);}
      if(received.sender!==sender)throw Error("Пакет относится к другому устройству.");
      const addition="space" in received?received.space:undefined;
      if(addition!==undefined){
        const copy=await this.replica(live,profile,signal);
        acceptSpace(copy.s,sender,addition,profile);
      }
      const ownerCard=received.updatedCard ?? cryptoAccount.invitation(live.session,profile);
      const advanced=received.updatedCard ? await cryptoAccount.advanceOwnCard(live.session,profile,received.updatedCard) : null;
      try {
      // Reconcile only the local book under the verified, advanced roster.
      // Incoming documents have already passed strict current-device checks.
      const current=await this.ownSyncLocal(advanced?{...live,session:advanced.session}:live,profile,signal,true,renewLocal);
      const journal=live.book.deviceSync??{anon:[],fast:[]};
      const documents=validateDeviceSyncJournal({...journal,[profile]:[...new Set([...current.documents,...received.documents])].sort()})[profile];
      const {evaluateDeviceSync,inspectDeviceSyncEvent}=await import("./deviceSync");
      const entries=await evaluateDeviceSync(profile,ownerCard,documents,signal);
      const v2Receipts=new Set<string>();
      for(const token of documents) {
        const {event}=await inspectDeviceSyncEvent(token,profile,ownerCard);
        if(event.kind==="received" && event.value && "sender" in event.value && event.value.token.startsWith("alt://reputation/v2/"))
          v2Receipts.add(event.target);
      }
      const contacts=[...live.book[profile]],cards=[...live.cards[profile]];
      const reputation=live.book.reputation??{anon:[],fast:[]},marks=[...reputation[profile]];
      const inbox=live.book.receivedReputation??{anon:[],fast:[]},receivedMarks=[...inbox[profile]];
      for(const entry of entries) {
        if(entry.state==="conflict" || entry.state==="incomplete")continue;
        if(entry.kind==="contact") {
          const index=cards.findIndex(c=>c.id===entry.target);
          if(entry.state==="deleted") {if(index>=0)contacts[index]={...contacts[index],removed:true};continue;}
          if(!entry.value || !("trustedSince" in entry.value))throw Error("Некорректная запись контакта.");
          const checked=await cryptoAccount.inspectInvitation(entry.value.token,profile);
          if(checked.id!==entry.target || checked.id===live.session.personas[profile].id)throw Error("Карточка контакта не соответствует записи.");
          if(index>=0) {
            await cryptoAccount.updateInvitation(contacts[index].token,entry.value.token,profile);
            contacts[index]={token:entry.value.token,removed:false,trustedSince:entry.value.trustedSince};cards[index]=checked;
          } else {
            if(contacts.length>=256)throw Error("Адресная книга заполнена.");
            contacts.push({token:entry.value.token,removed:false,trustedSince:entry.value.trustedSince});cards.push(checked);
          }
        } else if(entry.kind==="received") {
          const index=receivedMarks.findIndex(m=>m.id===entry.target);
          if(entry.state==="deleted") {
            if(v2Receipts.has(entry.target) || (index>=0 && receivedMarks[index].token.startsWith("alt://reputation/v2/")))
              throw Error("Историю полученной оценки нельзя удалить: она защищает от повтора.");
            if(index>=0)receivedMarks.splice(index,1);continue;
          }
          if(!entry.value || !("sender" in entry.value))throw Error("Некорректная полученная оценка.");
          const next={id:entry.target,sender:entry.value.sender,token:entry.value.token};
          if(index>=0) {
            if(receivedMarks[index].sender!==next.sender || receivedMarks[index].token!==next.token)throw Error("Полученная оценка не совпадает с сохранённой.");
          } else {
            const contact=cards.findIndex((c,i)=>c.id===next.sender && !contacts[i].removed);
            if(contact<0)throw Error("Автор полученной оценки не является действующим проверенным контактом.");
            if(next.token.startsWith("alt://reputation/v1/")) {
              const checked=await inspectReputationStatement(next.token,profile,contacts[contact].token);
              if(checked.issuer!==next.sender)throw Error("Автор оценки не совпадает с контактом.");
            } else {
              const checked=await inspectReputationV2Event(next.token,profile,contacts[contact].token);
              if(checked.event.issuer!==next.sender)throw Error("Автор оценки не совпадает с контактом.");
            }
            receivedMarks.push(next);
          }
        } else {
          const index=marks.findIndex(m=>m.kind===entry.kind && m.id===entry.target);
          if(entry.state==="deleted") {if(index>=0)marks.splice(index,1);continue;}
          if(!entry.value || !("mark" in entry.value))throw Error("Некорректная отметка.");
          const next={kind:entry.kind,id:entry.target,mark:entry.value.mark,label:entry.value.label};
          if(index>=0)marks[index]=next;else marks.push(next);
        }
      }
      const nextMarks=validateReputation({...reputation,[profile]:marks});
      const nextInbox=await validateReputationInbox({...inbox,[profile]:receivedMarks});
      const own=live.book.ownReputationV2??{anon:[],fast:[]};
      const ownHistory=await validateReputationEvents({...own,[profile]:[...new Set([...own[profile],...received.ownHistory])].sort()});
      // Check the union, not only each sender's snapshot: forks must remain
      // visible and no partial history may be mistaken for an older head.
      const groups=new Map<string,{kind:ReputationKind;id:string;events:string[]}>();
      for(const token of ownHistory[profile]) {
        const {event}=await inspectReputationV2HistoricalEvent(token,profile,ownerCard);
        if(event.issuer!==live.session.personas[profile].id)throw Error("История оценки другого автора.");
        const k=event.kind+":"+event.id;
        if(!groups.has(k))groups.set(k,{kind:event.kind,id:event.id,events:[]});
        groups.get(k)!.events.push(token);
      }
      for(const group of groups.values()) {
        const result=await evaluateReputationV2(profile,ownerCard,group,group.events,signal);
        if(result.state==="incomplete" || result.state==="empty")throw Error("Неполная история оценок.");
      }
      await this.fresh(live,signal);
      if(this.syncProfile()!==profile)throw Error("Профиль изменился.");
      await this.commit(advanced?.session ?? live.session,advanced?.vault ?? live.row.vault,{...live.book,[profile]:contacts,reputation:nextMarks,receivedReputation:nextInbox,
        ownReputationV2:ownHistory,deviceSync:{...journal,[profile]:documents}},live,signal);
      if(addition!==undefined)await this.deviceSpace(profile,s=>acceptSpace(s,sender,addition,profile));
      return {sender:received.sender,conflicts:entries.filter(e=>e.state==="conflict"),incomplete:entries.filter(e=>e.state==="incomplete")};
      } catch(error) {
        if(!advanced?.vault)throw error;
        // The signed card can be saved independently of an inapplicable
        // history. Retain every existing record and never ACK the data packet.
        try {
          await this.fresh(live,signal);
          if(this.syncProfile()!==profile)throw Error("Профиль изменился.");
          await this.commit(advanced.session,advanced.vault,live.book,live,signal);
        } catch {throw error;}
        throw Error("Карточка устройств обновлена. История изменений требует отдельной проверки; пакет не подтверждён.");
      }
    });
    this.writes=work.then(()=>{},()=>{});return work;
  }

  /** Только карточка; подтверждение не означает синхронизации прочих данных. */
  async prepareOwnRosterPacket(profile:Profile,recipient:string) {
    checkProfile(profile);const signal=this.begin(),live=this.requireLive();
    if(this.syncProfile()!==profile)throw Error("Откройте нужный профиль перед обновлением карточки.");
    const key=await cryptoAccount.ownDeviceSyncKey(live.session,profile,recipient);
    try {
      const {sealOwnRoster}=await import("./deviceRosterPacket");
      const packet=await sealOwnRoster(profile,cryptoAccount.invitation(live.session,profile),live.session.deviceIds[profile],recipient,key,
        claims=>cryptoAccount.signOwnDeviceRoster(live.session,profile,claims));
      await this.fresh(live,signal);if(this.syncProfile()!==profile)throw Error("Профиль изменился.");return packet;
    } finally {key.fill(0);}
  }
  async receiveOwnRosterPacket(profile:Profile,sender:string,packet:string) {
    checkProfile(profile);const signal=this.begin();
    const work=this.writes.then(async()=>{
      const live=this.requireLive();if(this.syncProfile()!==profile)throw Error("Откройте нужный профиль перед обновлением карточки.");
      await this.fresh(live,signal);
      const key=await cryptoAccount.ownDeviceSyncKey(live.session,profile,sender);
      try {
        const {openOwnRoster}=await import("./deviceRosterPacket");
        const checked=await openOwnRoster(packet,profile,cryptoAccount.invitation(live.session,profile),live.session.deviceIds[profile],key);
        if(checked.sender!==sender)throw Error("Пакет относится к другому устройству.");
        if(checked.changed) {
          const advanced=await cryptoAccount.advanceOwnCard(live.session,profile,checked.card);
          await this.fresh(live,signal);if(this.syncProfile()!==profile)throw Error("Профиль изменился.");
          if(!advanced.vault)throw Error("Карточка не обновилась.");
          await this.commit(advanced.session,advanced.vault,live.book,live,signal);
        }
        return {changed:checked.changed};
      } finally {key.fill(0);}
    });
    this.writes=work.then(()=>{},()=>{});return work;
  }

  /** Явно выбрать текущий локальный вариант вместо конфликтующих ветвей. */
  async resolveOwnDeviceConflict(profile:Profile,kind:import("./deviceSync").DeviceSyncKind,target:string) {
    checkProfile(profile); const signal=this.begin();
    const work=this.writes.then(async()=>{
      const live=this.requireLive();
      if(this.syncProfile()!==profile)throw Error("Откройте нужный профиль перед синхронизацией.");
      await this.fresh(live,signal);
      const journal=live.book.deviceSync??{anon:[],fast:[]},card=cryptoAccount.invitation(live.session,profile);
      const {evaluateDeviceSync,makeDeviceSyncEvent}=await import("./deviceSync");
      const entries=await evaluateDeviceSync(profile,card,journal[profile],signal);
      const entry=entries.find(e=>e.kind===kind && e.target===target);
      if(!entry || entry.state!=="conflict")throw Error("Конфликт этой записи не найден.");
      let value:import("./deviceSync").DeviceSyncValue=null;
      if(kind==="contact") {
        const index=live.cards[profile].findIndex(c=>c.id===target);
        if(index>=0 && !live.book[profile][index].removed) {
          const saved=live.book[profile][index];value={token:saved.token,trustedSince:saved.trustedSince??0};
        }
      } else if(kind==="received") {
        const saved=live.book.receivedReputation?.[profile].find(m=>m.id===target);
        if(saved)value={sender:saved.sender,token:saved.token};
      } else {
        const saved=live.book.reputation?.[profile].find(m=>m.kind===kind && m.id===target);
        if(saved)value={mark:saved.mark,label:saved.label};
      }
      const token=await makeDeviceSyncEvent(card,live.session.deviceIds[profile],{kind,target},value,entry.heads,
        event=>cryptoAccount.signOwnDeviceSyncEvent(live.session,profile,event));
      const documents=validateDeviceSyncJournal({...journal,[profile]:[...journal[profile],token]})[profile];
      const checked=await evaluateDeviceSync(profile,card,documents,signal);
      if(checked.find(e=>e.kind===kind && e.target===target)?.state==="conflict")throw Error("Не удалось разрешить конфликт.");
      await this.fresh(live,signal);
      if(this.syncProfile()!==profile)throw Error("Профиль изменился.");
      await this.commit(live.session,live.row.vault,{...live.book,deviceSync:{...journal,[profile]:documents}},live,signal);
    });
    this.writes=work.then(()=>{},()=>{});return work;
  }

  /** Состояние незавершённых ветвей после повторного открытия приложения. */
  async getOwnDeviceSyncStatus(profile:Profile) {
    checkProfile(profile);const signal=this.begin(),live=this.requireLive();
    if(this.syncProfile()!==profile)throw Error("Откройте нужный профиль перед синхронизацией.");
    const {evaluateDeviceSync}=await import("./deviceSync");
    const entries=await evaluateDeviceSync(profile,cryptoAccount.invitation(live.session,profile),live.book.deviceSync?.[profile]??[],signal);
    await this.fresh(live,signal);
    if(this.syncProfile()!==profile)throw Error("Профиль изменился.");
    return {conflicts:entries.filter(e=>e.state==="conflict"),incomplete:entries.filter(e=>e.state==="incomplete")};
  }

  /** Только непубличный отпечаток состояния выбранного профиля для очереди. */
  async ownDeviceSyncVersion(profile:Profile) {
    checkProfile(profile);const signal=this.begin(),live=this.requireLive();
    if(this.syncProfile()!==profile)throw Error("Профиль изменился.");
    const version=await this.ownVersionFor(live,profile);
    await this.fresh(live,signal);
    if(this.syncProfile()!==profile)throw Error("Профиль изменился.");
    return version;
  }
  private async ownVersionFor(live:Loaded,profile:Profile) {
    const contacts=live.book[profile].map((row,i)=>({id:live.cards[profile][i].id,...row})).sort((a,b)=>a.id.localeCompare(b.id));
    const marks=[...(live.book.reputation?.[profile]??[])].sort((a,b)=>(a.kind+":"+a.id).localeCompare(b.kind+":"+b.id));
    const received=[...(live.book.receivedReputation?.[profile]??[])].sort((a,b)=>a.id.localeCompare(b.id));
    const own=[...(live.book.ownReputationV2?.[profile]??[])].sort();
    const journal=[...(live.book.deviceSync?.[profile]??[])].sort();
    const replica=await this.replica(live,profile,this.begin());
    const space=replica.exists?replica.s:undefined;
    const albumRevision=await replica.album.version();
    return digest(JSON.stringify({profile,card:cryptoAccount.invitation(live.session,profile),contacts,marks,received,own,journal,space,albumRevision}));
  }
}
export const accountService = new AccountService();
