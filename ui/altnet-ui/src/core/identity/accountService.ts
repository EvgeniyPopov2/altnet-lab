import { airRequest, type AirEndpoint, type AirMember, type AirInvite } from "../rtc/contactAir";
import * as cryptoAccount from "./account";
import { digest } from "./accountCrypto";
import { accountStore, type AccountStore, type StoredAccount } from "./accountStore";
import { getPanicMode, onPanicModeChange } from "../security/panic";
import { getPrivacyProfile } from "../settings/profile";

export type Profile = "anon" | "fast";
type Session = cryptoAccount.AccountSession;
type Invite = Awaited<ReturnType<typeof cryptoAccount.inspectInvitation>>;
export type DeviceView = {id: string; label: string; key: string; revoked: boolean; peerCert?: string};
export type ContactPreview = {id:string; displayName:string; callsign:string; fingerprint:string; revision:number; devices:DeviceView[]};
export type ProfileView = ContactPreview & {deviceId:string; primary:boolean; contacts:ContactPreview[]};
export type AccountSnapshot = {status:"loading"|"absent"|"locked"|"unlocked"|"error"; profiles?:Record<Profile, ProfileView>; error?:string};
export type Registration = {name:string; callsign:string; fastName:string; fastCallsign:string; deviceName:string; password:string};
export type Recovery = {backup:string; recoveryCode:string; password:string; deviceName:string};
type BookEntry = {token:string; removed:boolean; trustedSince?:number};
type Book = Record<Profile, BookEntry[]>;
type Loaded = {session: Session; row: StoredAccount; book: Book; cards: Record<Profile, Invite[]>};
type VoiceExpected = {nonce:string; peerNonce:string; localCert:string; peerCert:string; contactId:string};
const names: Profile[] = ["fast","anon"];
const pin = /^[a-f0-9]{64}$/;
const empty = (): Book => ({fast:[],anon:[]});
const closed = "Сначала откройте учётную запись.";

function view(persona: Session["personas"][Profile]): ContactPreview {
  return {
    id: persona.id, displayName: persona.name, callsign: persona.callsign, fingerprint: persona.fingerprint, revision: persona.revision,
    devices: persona.devices.map(device => ({id:device.id, label:device.name, key:device.key, revoked:device.revoked,
      ...(device.certSha256 ? {peerCert:device.certSha256} : {})})),
  };
}
async function readBook(session: Session, row: StoredAccount) {
  const book: Book = JSON.parse(await cryptoAccount.openAccountData(session, row.book));
  const cards: Record<Profile, Invite[]> = {fast:[], anon:[]};
  if (!book || Object.keys(book).length !== 2) throw new Error("Повреждена адресная книга.");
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
  return {session,row,book,cards};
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
  private snapshot: AccountSnapshot = Object.freeze({status:"loading"});
  private listeners = new Set<() => void>();
  private generation = new AbortController();
  private started = false;
  private panicNotified = false;
  private channel?: BroadcastChannel;
  private reading?: Promise<void>;
  private writes:Promise<void>=Promise.resolve();
  constructor(store = accountStore()) { this.store = store; }
  getSnapshot = () => this.snapshot;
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
    if (row?.revision !== live.row.revision || row.vault !== live.row.vault || row.book !== live.row.book) {
      this.lock();
      throw new Error("Учётная запись изменилась. Откройте её заново.");
    }
  }
  private setLive(live: Loaded) {
    if (this.live && this.live.session !== live.session) cryptoAccount.lockAccount(this.live.session);
    this.live = live;
    const profiles = {} as Record<Profile,ProfileView>;
    for (const p of names) profiles[p] = {...view(live.session.personas[p]), deviceId:live.session.deviceIds[p], primary:cryptoAccount.isPrimaryAccount(live.session),
      contacts:live.cards[p].filter((_, i) => !live.book[p][i].removed).map(view)};
    this.publish({status:"unlocked",profiles});
  }
  private watch() {
    if (this.started || typeof window === "undefined") return;
    this.started = true;
    const panic = (enabled:boolean) => { this.panicNotified=enabled; if (enabled) this.lock(); };
    onPanicModeChange(panic);
    window.addEventListener("pagehide", this.lock);
    window.addEventListener("storage", e => { if (e.key === "altnet.panic.v1") panic(e.newValue === "1"); });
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
  lock = () => {
    this.generation.abort();
    this.generation = new AbortController();
    this.reading = undefined;
    const unlocked = !!this.live;
    if (this.live) cryptoAccount.lockAccount(this.live.session);
    this.live = undefined;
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
      book=merged;
    }
    const expected=base ? current!.row.revision : 0;
    const next:StoredAccount = {revision:expected+1,vault,book:await cryptoAccount.sealAccountData(session, JSON.stringify(book))};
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
  async unlock(password:string) {
    const signal = this.begin(); this.watch();
    const row = await this.store.read();
    if (!row) throw new Error("Учётная запись ещё не создана.");
    const session = await cryptoAccount.unlockAccount(row.vault,password);
    const live = await readBook(session,row);
    this.guard(signal);
    const current = await this.store.read();
    this.guard(signal);
    if (current?.revision !== row.revision || current.vault !== row.vault || current.book !== row.book) throw new Error("Хранилище изменилось во время открытия.");
    this.setLive(live);
  }
  async recover(input: Recovery) {
    const signal = this.begin(); await this.emptyOnly(signal);
    const {backup,recoveryCode,password,deviceName} = input;
    const made = await cryptoAccount.recoverAccount({backup,recoveryCode,password,deviceName,fastCertSha256:await nativeCertificate()});
    await this.save(made.session,made.vault,empty(),0,signal);
    return {backup:made.backup,recoveryCode:made.recoveryCode};
  }
  async exportBackup(code:string) {
    const signal=this.begin(), live=this.requireLive();
    const backup=await cryptoAccount.exportBackup(live.session,code);
    await this.fresh(live,signal); return backup;
  }
  private async mutate(make:(session:Session)=>Promise<{session:Session;vault:string}>) {
    const signal=this.begin(), live=this.requireLive();
    const next = await make(live.session);
    await this.save(next.session,next.vault,live.book,live,signal);
  }
  async rename(profile:Profile, change:{name:string;callsign:string}) {
    checkProfile(profile);
    await this.mutate(session=>cryptoAccount.renameAccount(session,{name:change.name,callsign:change.callsign,profile}));
  }
  async revokeDevice(profile:Profile, deviceId:string) {
    checkProfile(profile);
    await this.mutate(session=>cryptoAccount.revokeDevice(session,profile,deviceId));
  }
  async bindFastCertificate() {
    const cert=await nativeCertificate();
    if (!cert) throw new Error("Сертификат локального устройства недоступен.");
    await this.mutate(session=>cryptoAccount.bindFastCertificate(session,cert));
  }
  async createEnrollment(input:{deviceName:string;password:string}) {
    const signal=this.begin(); await this.emptyOnly(signal);
    const {deviceName,password}=input;
    const result=await cryptoAccount.createEnrollment({deviceName,password,fastCertSha256:await nativeCertificate()});
    this.guard(signal); return result;
  }
  async inspectEnrollment(request:string) {
    const signal=this.begin(); this.requireLive();
    const result=await cryptoAccount.inspectEnrollment(request);
    this.guard(signal); return result;
  }
  async approveEnrollment(request:string,pairingCode:string) {
    const signal=this.begin(), live=this.requireLive();
    const next=await cryptoAccount.approveEnrollment(live.session,request,pairingCode);
    await this.save(next.session,next.vault,live.book,live,signal);
    return next.response;
  }
  async finishEnrollment(pending:string,password:string,response:string,expectedFastFingerprint:string) {
    const signal=this.begin(); await this.emptyOnly(signal);
    const next=await cryptoAccount.finishEnrollment(pending,password,response,expectedFastFingerprint);
    await this.save(next.session,next.vault,empty(),0,signal);
  }
  async airBook() {
    if (getPrivacyProfile()!=="fast") throw Error("Выберите быстрый профиль.");
    const signal=this.begin(), live=this.requireLive();
    const endpoint=await airRequest<AirEndpoint>("airEndpoint",{device:live.session.deviceIds.fast});
    const own=await cryptoAccount.airCard(live.session,endpoint);
    const contacts=live.cards.fast.filter((c,i)=>c.air && !live.book.fast[i].removed);
    const me:AirMember={...endpoint,id:live.session.personas.fast.id,name:live.session.personas.fast.callsign};
    const sync=await cryptoAccount.fastSyncKeys(live.session,live.cards.fast.filter((_,i)=>!live.book.fast[i].removed));
    await this.fresh(live,signal);
    const trustedSince=Object.fromEntries(live.cards.fast.map((c,i)=>[c.id,live.book.fast[i].trustedSince??0]));
    const versions=await Promise.all(contacts.map(async c=>({device:c.air!.device,hash:await digest(c.token)})));
    return {me,own,sync:{...sync,peers:sync.peers.map(p=>({...p,since:trustedSince[p.id]}))},versions,contacts:contacts.map(c=>({member:{...c.air!,id:c.id,name:c.callsign},card:c.token}))};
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
  async exportCard(profile:Profile) {
    checkProfile(profile);
    const signal=this.begin(), live=this.requireLive();
    await this.fresh(live,signal);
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
  trustContact(profile:Profile,token:string,fingerprint:string) {
    if (!fingerprint) throw new Error("Введите сверенный отпечаток.");
    return this.accept(profile,token,fingerprint);
  }
  updateContact(profile:Profile,token:string) { return this.accept(profile,token); }
  async removeContact(profile:Profile,id:string) {
    checkProfile(profile);
    const signal=this.begin(), live=this.requireLive(), i=live.cards[profile].findIndex(c=>c.id===id);
    if (i < 0 || live.book[profile][i].removed) throw new Error("Контакт не найден.");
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
}
export const accountService = new AccountService();
