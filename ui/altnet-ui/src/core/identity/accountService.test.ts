import { describe, expect, it, vi } from "vitest";
import { AccountService } from "./accountService";
import { airCard, createAccount, fastSyncKeys, invitation, renameAccount, sealAccountData } from "./account";
import { validateStored, type AccountStore, type StoredAccount } from "./accountStore";

vi.mock("../settings/profile", () => ({getPrivacyProfile: () => "fast"}));
const password = "test-strong-passphrase-2026";
const opts = {password, name:"Луна", callsign:"Луна", fastName:"Маяк",fastCallsign:"Маяк",deviceName:"Станция"};
function memory(initial:StoredAccount | null = null) {
  let row = initial;
  return {
    async read() { return row ? structuredClone(row) : null; },
    async write(revision,next,signal) {
      signal?.throwIfAborted();
      if ((row?.revision ?? 0) !== revision) throw new Error("CAS conflict");
      row = structuredClone(next);
    },
  } satisfies AccountStore;
}
async function endpoint(sha256:string) {
  const {vault,session}=await createAccount({...opts,fastCertSha256:sha256});
  const book=await sealAccountData(session, JSON.stringify({fast:[],anon:[]}));
  const store=memory({revision:1,vault,book});
  const service=new AccountService(store);
  await service.unlock(password);
  return {service, store, card:invitation(session,"fast"), fingerprint:session.personas.fast.fingerprint,
    id:session.personas.fast.id};
}

describe("Хранилище личности и адресная книга", () => {
  it("изолирует настройки SMTP и IMAP от писем, другого профиля и прошлых сессий",async()=>{
    let active:"fast"|"anon"="fast";
    const service=new AccountService(memory(),undefined,()=>active);
    await service.register(opts);
    const {anon,fast}=service.getSnapshot().profiles!;
    const values=new Map<string,string>(),signal=new AbortController().signal;
    const localStorage={getItem:(key:string)=>values.get(key)??null,setItem:(key:string,s:string)=>values.set(key,s)};
    vi.stubGlobal("window",Object.assign(new EventTarget(),{localStorage}));
    vi.stubGlobal("BroadcastChannel",undefined);
    try{
      const data=JSON.stringify([{email:"name@example.org",gateway:"201::5"}]);
      const open=()=>service.mailArchive("fast",fast.id,fast.deviceId,signal,"external-mail");
      const store=await open();
      await store.save(data);
      expect((await open()).data).toBe(data);
      expect([...values.entries()].flat().join("")).not.toMatch(/name@example|201::5/);
      const internal=await service.mailArchive("fast",fast.id,fast.deviceId,signal);
      expect(internal.data).toBeNull();
      await internal.save("internal");
      const [outside,inside]=[...values.keys()];
      const saved=values.get(outside)!;
      values.set(outside,values.get(inside)!);
      await expect(open()).rejects.toThrow();
      values.set(outside,saved);
      active="anon";
      await expect(open()).rejects.toThrow();
      await expect(store.save("wrong profile")).rejects.toThrow();
      await expect(service.mailArchive("anon",anon.id,anon.deviceId,signal,"external-mail")).rejects.toThrow();
      active="fast";
      await service.lock();
      await expect(store.save("locked")).rejects.toThrow();
      expect(values.get(outside)).toBe(saved);
    }finally{vi.unstubAllGlobals();}
  });
  it("шифрует локальные группы хранителей и разделяет их между профилями",async()=>{
    let active:"fast"|"anon"="anon";
    const service=new AccountService(memory(),undefined,()=>active);
    await service.register(opts);
    const {anon,fast}=service.getSnapshot().profiles!;
    const values=new Map<string,string>();
    const localStorage={getItem:(key:string)=>values.get(key)??null,setItem:(key:string,s:string)=>values.set(key,s)};
    vi.stubGlobal("window",Object.assign(new EventTarget(),{localStorage}));
    vi.stubGlobal("BroadcastChannel",undefined);
    try{
      const device="d".repeat(64),groups={strict:true,refresh:false,devices:{[device]:{network:4,machine:8,metered:true}}};
      await service.keeperGroups("anon",anon.id,groups);
      expect(await service.keeperGroups("anon",anon.id)).toEqual(groups);
      for(const field of [device,anon.id,"network","machine","strict","metered","refresh"])
        expect([...values.entries()].flat().join("")).not.toContain(field);
      await expect(service.keeperGroups("anon",anon.id,{...groups,refresh:0 as unknown as boolean})).rejects.toThrow();
      await expect(service.keeperGroups("anon",anon.id,{strict:false,devices:{[device]:{network:65,machine:0}}})).rejects.toThrow();
      active="fast";
      await expect(service.keeperGroups("anon",anon.id)).rejects.toThrow();
      expect(await service.keeperGroups("fast",fast.id)).toEqual({strict:false,devices:{}});
      active="anon";
      expect(await service.keeperGroups("anon",anon.id)).toEqual(groups);
      const key=Array.from(values.keys())[0];
      values.set(key,"damaged");
      await expect(service.keeperGroups("anon",anon.id)).rejects.toThrow();
      service.lock();
      await expect(service.keeperGroups("anon",anon.id,groups)).rejects.toThrow();
    } finally {vi.unstubAllGlobals();}
  });
  it("запоминает только доступные серверы зашифрованно, с привязкой к профилю",async()=>{
    let active:"fast"|"anon"="anon";
    const service=new AccountService(memory(),undefined,()=>active);
    await service.register(opts);
    const {anon,fast}=service.getSnapshot().profiles!;
    const b=new AccountService(memory());
    await b.register(opts);
    const peer=b.getSnapshot().profiles!.anon;
    const tag="c123456789012345",id=peer.id+":"+tag;
    const item={cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq",title:"#"+tag+" ◈1m Радио"};
    await b.rename("anon",{name:opts.name,callsign:opts.callsign,showcase:{bio:"",glyph:"wave",palette:"lime",items:[item]}});
    const values=new Map<string,string>();
    const localStorage={getItem:(key:string)=>values.get(key)??null,setItem:(key:string,s:string)=>values.set(key,s)};
    vi.stubGlobal("window",Object.assign(new EventTarget(),{localStorage}));
    vi.stubGlobal("BroadcastChannel",undefined);
    try{
      const join=()=>service.memberships("anon",anon.id,{id,join:true});
      await expect(join()).rejects.toThrow();
      await service.trustContact("anon",await b.exportCard("anon"),peer.id);
      expect(await join()).toEqual([id]);
      expect([...values.entries()].flat().join("")).not.toContain(tag);
      active="fast";
      await expect(join()).rejects.toThrow();
      expect(await service.memberships("fast",fast.id)).toEqual([]);
      active="anon";
      const pending=service.memberships("anon",anon.id,{id,join:false});
      service.lock();
      await expect(pending).rejects.toThrow();
      await service.unlock(password);
      expect(await service.memberships("anon",anon.id)).toEqual([id]);
      await service.setReputation("anon","person",peer.id,"blocked");
      await expect(join()).rejects.toThrow();
      expect(await service.memberships("anon",anon.id,{id,join:false})).toEqual([]);
      const key=[...values.keys()][0];
      values.set(key,"damaged");
      await expect(service.memberships("anon",anon.id)).rejects.toThrow();
      expect(values.get(key)).toBe("damaged");
    }finally{vi.unstubAllGlobals();}
  },20000);

  it("останавливает подготовленное приглашение при смене прав, блокировке и закрытии сеанса",async()=>{
    const service=new AccountService(memory()),b=new AccountService(memory());
    await Promise.all([service.register(opts),b.register(opts)]);
    const {id}=service.getSnapshot().profiles!.fast,guest=b.getSnapshot().profiles!.fast;
    const peer={id:guest.id,device:guest.deviceId};
    const tag="c123456789012345",item={cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq",title:"#"+tag+" ◈1m Радио"};
    await service.rename("fast",{name:opts.fastName,callsign:opts.fastCallsign,showcase:{bio:"",glyph:"wave",palette:"lime",items:[item]}});
    await service.trustContact("fast",await b.exportCard("fast"),peer.id);
    const values=new Map<string,string>(),air=vi.fn();
    const localStorage={getItem:(key:string)=>values.get(key)??null,setItem:(key:string,s:string)=>values.set(key,s)};
    vi.stubGlobal("window",Object.assign(new EventTarget(),{localStorage,altNetVoice:{air}}));
    vi.stubGlobal("BroadcastChannel",undefined);
    try{
      const grant=(role:"writer"|"reader")=>service.rooms("fast",id,{op:"edit",tag,edit:{op:"grant",peer,role}});
      const prepare=async()=>(await service.rooms("fast",id,{op:"prepare",tag,peer})).prepared!;
      await expect(prepare()).rejects.toThrow();
      await grant("writer");
      const old=await prepare();
      await grant("reader");
      await expect(old.send()).rejects.toThrow();
      const beforeLock=await prepare();
      service.lock();
      await expect(beforeLock.send()).rejects.toThrow();
      await service.unlock(password);
      expect((await service.rooms("fast",id)).state.hosted[0].members[0].role).toBe("reader");
      const beforeBlock=await prepare();
      const revision=service.getSnapshot().airRevision;
      const access=service.fileContact("fast",peer.id,peer.device);
      await service.setReputation("fast","person",peer.id,"blocked");
      expect(service.getSnapshot().airRevision).not.toBe(revision);
      expect(access.check).toThrow();
      expect(()=>service.fileContact("fast",peer.id,peer.device)).toThrow();
      await expect(beforeBlock.send()).rejects.toThrow();
      await expect(prepare()).rejects.toThrow();
      expect(air).not.toHaveBeenCalled();
      const key=[...values.keys()].find(k=>k.startsWith("altnet.channels."))!;
      expect(values.get(key)).not.toContain(tag);
      expect(values.get(key)).not.toContain(peer.id);
      values.set(key,"damaged");
      await expect(service.rooms("fast",id)).rejects.toThrow();
      expect(values.get(key)).toBe("damaged");
    }finally{vi.unstubAllGlobals();}
  },20000);

  it("разделяет профили видео, шифрует подписки и не пишет анонимные просмотры на диск",async()=>{
    let active:"fast"|"anon"="anon";
    const service=new AccountService(memory(),undefined,()=>active);
    await service.register(opts);
    const {anon,fast}=service.getSnapshot().profiles!;
    const clip={cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq",title:"Открытие",duration:17,at:9};
    const values=new Map<string,string>();
    const localStorage={getItem:(key:string)=>values.get(key)??null,setItem:(key:string,s:string)=>values.set(key,s)};
    vi.stubGlobal("window",Object.assign(new EventTarget(),{localStorage}));
    vi.stubGlobal("BroadcastChannel",undefined);
    try{
      await service.movieShelf("anon",anon.id,{op:"watch",clip});
      expect(values.size).toBe(0);
      await service.movieShelf("anon",anon.id,{op:"follow",id:"a".repeat(64),value:true});
      const saved=[...values.values()][0];
      expect(saved).not.toContain("a".repeat(64));
      expect((await service.movieShelf("anon",anon.id)).history[0]).toEqual(clip);
      await expect(service.movieShelf("fast",fast.id)).rejects.toThrow();
      await expect(service.movieShelf("anon",fast.id)).rejects.toThrow();
      active="fast";
      await Promise.all([service.movieShelf("fast",fast.id,{op:"watch",clip}),
        service.movieShelf("fast",fast.id,{op:"save",clip,value:true})]);
      expect(values.size).toBe(2);
      expect([...values.values()].join("")).not.toContain(clip.cid);
      const film={source:fast.id,cid:clip.cid,title:clip.title};
      const value={stars:4,text:"Личный текст рецензии",spoiler:true};
      const show={name:"Наш сериал",source:fast.id,seen:[1001]};
      await Promise.all([
        service.movieShelf("fast",fast.id,{op:"collection",name:"Кино на выходные",first:film}),
        service.movieShelf("fast",fast.id,{op:"opinion",film,value}),
        service.movieShelf("fast",fast.id,{op:"favourite",show,on:true}),
      ]);
      for(const token of [film.cid,film.source,value.text,show.name,"Кино на выходные"])
        expect([...values.values()].join("")).not.toContain(token);
      const late=service.movieShelf("fast",fast.id,{op:"forget"});
      service.lock();
      await expect(late).rejects.toThrow();
      await service.unlock(password);
      const result=await service.movieShelf("fast",fast.id);
      expect(result.history).toEqual([clip]);expect(result.saved).toHaveLength(1);
      expect(result.collections).toEqual([{name:"Кино на выходные",items:[film]}]);
      expect(result.reviews).toEqual([{...film,...value}]);
      expect(result.shows).toEqual([show]);
      expect(result.following).toEqual([]);
      active="anon";
      expect(await service.movieShelf("anon",anon.id)).toEqual({following:["a".repeat(64)],saved:[],history:[]});
      values.set([...values.keys()][0],[...values.values()][1]);
      await expect(service.movieShelf("anon",anon.id)).rejects.toThrow();
    }finally{vi.unstubAllGlobals();}
  },20000);

  it("меняет пароль только после проверки старого и сохраняет профили и контакты", async () => {
    const store=memory(), service=new AccountService(store), contact=await createAccount(opts);
    const recovery=await service.register(opts);
    await service.trustContact("fast",invitation(contact.session,"fast"),contact.session.personas.fast.id);
    const before=structuredClone(service.getSnapshot().profiles!);
    const stored=await store.read();
    await expect(service.changePassword("wrong-password-2026","new-strong-password-2026")).rejects.toThrow();
    await expect(service.changePassword(password,"short")).rejects.toThrow();
    expect(await store.read()).toEqual(stored);
    expect(service.getSnapshot().profiles).toEqual(before);
    await service.changePassword(password,"new-strong-password-2026");
    const changed=await store.read();
    expect(changed!.revision).toBe(stored!.revision+1);
    expect(changed!.vault).not.toBe(stored!.vault);
    service.lock();
    await expect(service.unlock(password)).rejects.toThrow();
    await service.unlock("new-strong-password-2026");
    expect(service.getSnapshot().profiles).toEqual(before);
    const restored=new AccountService(memory());
    await restored.recover({backup:recovery.backup,recoveryCode:recovery.recoveryCode,password:"recovery-password-2026",deviceName:"Восстановление"});
    expect(restored.getSnapshot().profiles!.anon.id).toBe(before.anon.id);
    expect(restored.getSnapshot().profiles!.fast.id).toBe(before.fast.id);
  }, 30000);

  it("не теряет прежнюю запись при конфликте или сбое записи смены пароля", async () => {
    const store=memory(), first=new AccountService(store), second=new AccountService(store);
    await first.register(opts);
    await second.unlock(password);
    await first.rename("fast",{name:"Новое имя",callsign:"Новый"});
    const committed=await store.read();
    await expect(second.changePassword(password,"new-strong-password-2026")).rejects.toThrow();
    expect(await store.read()).toEqual(committed);
    await second.unlock(password);
    expect(second.getSnapshot().profiles!.fast.displayName).toBe("Новое имя");

    let fail=false;
    const flaky:AccountStore={read:()=>store.read(),write:async (expected,next,signal)=>{
      if (fail) throw new Error("Запись не выполнена");
      await store.write(expected,next,signal);
    }};
    const third=new AccountService(flaky);
    await third.unlock(password);
    fail=true;
    await expect(third.changePassword(password,"new-strong-password-2026")).rejects.toThrow();
    expect(await store.read()).toEqual(committed);
    await third.unlock(password);
    expect(third.getSnapshot().profiles!.fast.displayName).toBe("Новое имя");
  }, 30000);

  it("не создаёт личность при чтении, отличает сбой от первого запуска и хранит только JWE", async () => {
    const store=memory(), service=new AccountService(store);
    await service.initialize();
    expect(service.getSnapshot()).toEqual({status:"absent"});
    expect(await store.read()).toBeNull();
    const {backup,recoveryCode}=await service.register(opts);
    const live=service.getSnapshot().profiles!;
    expect(live.anon.id).not.toEqual(live.fast.id);
    expect(live.anon.displayName).toBe(opts.name); expect(live.fast.displayName).toBe(opts.fastName);
    const row=await store.read();
    expect(validateStored(row)).toEqual(row);
    expect(Object.keys(row!).sort()).toEqual(["book","reputation","revision","vault"]);
    for (const text of [opts.fastName,password,recoveryCode,backup,live.fast.fingerprint])
      expect(JSON.stringify(row)).not.toContain(text);
    service.lock(); expect(service.getSnapshot()).toEqual({status:"locked"});
    await expect(service.exportCard("fast")).rejects.toThrow();
    await expect(service.unlock("wrong-passphrase")).rejects.toThrow();
    await service.unlock(password);
    expect(service.getSnapshot().profiles!.fast.id).toBe(live.fast.id);
    const unavailable=new AccountService({read:async()=>{throw new Error();},write:async()=>{throw new Error();}});
    await unavailable.initialize(); expect(unavailable.getSnapshot().status).toBe("error");
    await expect(unavailable.register(opts)).rejects.toThrow();
    expect(() => validateStored({revision:1,vault:"plaintext",book:"plaintext"})).toThrow();
  });

  it("обновляет только подписанную карточку активного проверенного устройства и сохраняет отзыв доверия",async()=>{
    const a=await endpoint("a".repeat(64));
    const b=await createAccount(opts);
    const id=b.session.personas.fast.id, dev=b.session.deviceIds.fast;
    const route={device:dev,address:"201::12",certificate:"A".repeat(200)};
    const original=await airCard(b.session,route);
    const changed=await renameAccount(b.session,{profile:"fast",name:"Маяк",callsign:"Маяк семь"});
    const card=await airCard(changed.session,route);
    await expect(a.service.applyFastUpdate(id,dev,card,false)).rejects.toThrow();
    await a.service.trustContact("fast",original,id);
    await expect(a.service.applyFastUpdate(id,b.session.deviceIds.anon,card,false)).rejects.toThrow();
    await expect(a.service.applyFastUpdate(id,dev,card,true)).resolves.toBe("defer");
    expect(a.service.getSnapshot().profiles!.fast.contacts[0].revision).toBe(1);
    await Promise.all([a.service.applyFastUpdate(id,dev,card,false),a.service.rename("fast",{name:"Связь",callsign:"Станция"})]);
    expect(a.service.getSnapshot().profiles!.fast).toMatchObject({callsign:"Станция",contacts:[{callsign:"Маяк семь",revision:2}]});
    await expect(a.service.applyFastUpdate(id,dev,original,false)).rejects.toThrow();
    await a.service.removeContact("fast",id);
    await expect(a.service.applyFastUpdate(id,dev,card,false)).rejects.toThrow();
    expect(a.service.getSnapshot().profiles!.fast.contacts).toHaveLength(0);
  });
  it("выводит общий ключ только для конкретной пары быстрых устройств",async()=>{
    const [a,b,c]=await Promise.all([createAccount(opts),createAccount(opts),createAccount(opts)]);
    const [ab,ba,ca]=await Promise.all([[a,b],[b,a],[c,a]].map(([local,peer])=>fastSyncKeys(local.session,[peer.session.personas.fast])));
    expect(ab.peers[0].key).toEqual(ba.peers[0].key);
    expect(ca.peers[0].key).not.toEqual(ab.peers[0].key);
    expect(ab.storage).not.toEqual(ba.storage);
    await expect(fastSyncKeys(a.session,[b.session.personas.anon])).rejects.toThrow();
  });
  it("отменяет запись при блокировке в процессе регистрации", async () => {
    const store=memory(), service=new AccountService(store);
    await service.initialize();
    const registration=service.register(opts);
    service.lock();
    await expect(registration).rejects.toThrow();
    expect(await store.read()).toBeNull();
  });

  it("проверяет цепи устройств, привязки к сертификатам, обе подписи и свежесть перед звонком", async () => {
    const ca="a".repeat(64), cb="b".repeat(64);
    const [a,b]=await Promise.all([endpoint(ca),endpoint(cb)]);
    await expect(a.service.verifyVoicePeer(ca,cb)).rejects.toThrow();
    await expect(a.service.trustContact("anon",b.card,b.fingerprint)).rejects.toThrow();
    await expect(a.service.trustContact("fast",b.card,"0".repeat(64))).rejects.toThrow();
    await a.service.trustContact("fast",b.card,b.fingerprint);
    await b.service.trustContact("fast",a.card,a.fingerprint);
    expect(a.service.getSnapshot().profiles!.anon.contacts).toHaveLength(0);
    const nonce = (byte:number) => btoa(String.fromCharCode(...new Uint8Array(32).fill(byte))).replace(/=$/,"");
    const proofForA={nonce:nonce(0),peerNonce:nonce(1),localCert:ca,peerCert:cb,contactId:b.id};
    const proofForB={nonce:proofForA.peerNonce,peerNonce:proofForA.nonce,localCert:cb,peerCert:ca,contactId:a.id};
    const signed=await a.service.signVoiceProof(proofForA);
    await b.service.verifyVoiceProof(signed,proofForB);
    await expect(b.service.verifyVoiceProof(signed,{...proofForB,nonce:nonce(2)})).rejects.toThrow();
    await expect(a.service.verifyVoiceProof(signed,proofForA)).rejects.toThrow();
    const stale=new AccountService(a.store);
    await stale.unlock(password);
    await b.service.rename("fast",{name:"Север",callsign:"Север"});
    await a.service.updateContact("fast",await b.service.exportCard("fast"));
    await expect(a.service.updateContact("fast",b.card)).rejects.toThrow();
    await a.service.removeContact("fast",b.id);
    await expect(a.service.trustContact("fast",b.card,b.fingerprint)).rejects.toThrow();
    await expect(a.service.verifyVoicePeer(ca,cb)).rejects.toThrow();
    await expect(stale.verifyVoicePeer(ca,cb)).rejects.toThrow();
    expect(stale.getSnapshot().status).toBe("locked");
  }, 20000);
});
