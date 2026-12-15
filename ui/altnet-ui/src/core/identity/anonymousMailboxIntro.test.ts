import {describe,expect,it} from "vitest";
import {createHash,randomBytes} from "node:crypto";
import {base64url} from "jose";
import {ed25519,x25519} from "@noble/curves/ed25519.js";
import {digest,fingerprint,keypair,sign,unpack} from "./accountCrypto";
import {device,signedCard,type Roster} from "./accountRoster";
import {createAccount,inspectAnonymousIntroForNativeQa,invitation,lockAccount} from "./account";
import {ANONYMOUS_MAILBOX_ROUTE_TYPE,makeAnonymousMailboxRoute} from "./anonymousMailboxRoute";
import {acceptAnonymousMailboxIntro,ANONYMOUS_MAILBOX_INTRO_TYPE,anonymousContactIntroKey,anonymousMeetingKeys,
  openAnonymousMailboxIntro,sealAnonymousMailboxIntro,type AnonymousIntroState,type AnonymousIntroStore} from "./anonymousMailboxIntro";

const now=1_800_000_000;
function onion() {
  const pub=randomBytes(32),v=Buffer.from([3]),sum=createHash("sha3-256").update(".onion checksum").update(pub).update(v).digest().subarray(0,2);
  const raw=Buffer.concat([pub,sum,v]);let bits=0,n=0,out="";
  for(const b of raw){n=(n<<8)|b;bits+=8;while(bits>=5){bits-=5;out+="abcdefghijklmnopqrstuvwxyz234567"[(n>>>bits)&31];n&=(1<<bits)-1;}}
  return out+".onion";
}
async function person(profile:"anon"|"fast"="anon") {
  const root=await keypair(),writer=await keypair(),one=await keypair(),two=await keypair();
  const firstDevice=await device(one.x,"Первое"),secondDevice=await device(two.x,"Второе");
  const r1:Roster={v:1,profile,root:root.x,writer:writer.x,revision:1,prev:null,kind:"create",name:"Тест",callsign:"След",devices:[firstDevice]};
  const initial=await signedCard([],r1,root),c1=unpack("alt://contact/v1/",initial) as string[];
  const r2:Roster={...r1,revision:2,prev:await digest(c1[0]),kind:"edit",devices:[firstDevice,secondDevice]};
  const card=await signedCard(c1,r2,writer),c2=unpack("alt://contact/v1/",card) as string[];
  const revoked=await signedCard(c2,{...r2,revision:3,prev:await digest(c2[1]),devices:[{...firstDevice,revoked:true},secondDevice]},writer);
  return {card,revoked,one,two,id:await fingerprint(root.x),device:firstDevice.id,secondDevice:secondDevice.id};
}
async function issue(a:Awaited<ReturnType<typeof person>>,b:Awaited<ReturnType<typeof person>>,generation=1,host:string|null=onion(),at=now) {
  return makeAnonymousMailboxRoute(a.card,a.device,b.id,host,generation,at-1,at+3600,
    payload=>sign(ANONYMOUS_MAILBOX_ROUTE_TYPE,payload,a.one));
}
class Store implements AnonymousIntroStore {
  value:AnonymousIntroState={revision:0,entries:{}};
  active="";device="";sender="";recipient="";
  async read(){return structuredClone(this.value);}
  async commit(revision:number,active:string,device:string,sender:string,recipient:string,next:AnonymousIntroState){
    if(revision!==this.value.revision || active!==this.active || device!==this.device || sender!==this.sender || recipient!==this.recipient)return false;
    this.value=structuredClone(next);return true;
  }
}
async function setup() {
  const a=await person(),b=await person(),route=await issue(a,b),certificate=base64url.encode(randomBytes(256));
  const raw=randomBytes(32),clientAuth={privateKey:base64url.encode(raw),publicKey:base64url.encode(x25519.getPublicKey(raw))};raw.fill(0);
  const keyA=await anonymousContactIntroKey(a.card,a.one,b.card,b.device);
  const keyB=await anonymousContactIntroKey(b.card,b.one,a.card,a.device);
  const make=(r=route,cert:string|null=certificate,at=now)=>sealAnonymousMailboxIntro(a.card,a.device,b.card,b.device,r,cert,cert===null?null:clientAuth,at,a.one,
    claims=>sign(ANONYMOUS_MAILBOX_INTRO_TYPE,claims,a.one));
  const store=new Store();store.active=b.id;store.device=b.device;store.sender=await digest(a.card);store.recipient=await digest(b.card);
  return {a,b,route,certificate,clientAuth,keyA,keyB,make,store};
}

describe("Приватный обмен анонимным маршрутом",()=>{
  it("выводит одинаковые материалы встречи только для выбранной пары, отдельно от ключа конверта",async()=>{
    const {a,b,keyA}=await setup();
    const keys=await anonymousMeetingKeys(a.card,a.one,b.card,b.device);
    expect(await anonymousMeetingKeys(b.card,b.one,a.card,a.device)).toEqual(keys);
    expect(keys.key).toMatch(/^ED25519-V3:[A-Za-z0-9+/]{86}==$/);
    expect(new Set([keys.server,keys.client,keys.auth,base64url.encode(keyA)]).size).toBe(4);
    expect((await anonymousMeetingKeys(a.card,a.one,b.card,b.secondDevice)).key).not.toEqual(keys.key);
    await expect(anonymousMeetingKeys(a.card,a.one,b.revoked,b.device)).rejects.toThrow();
    await expect(anonymousMeetingKeys(a.revoked,a.one,b.card,b.device)).rejects.toThrow();
    await expect(anonymousMeetingKeys(a.card,a.one,a.card,a.secondDevice)).rejects.toThrow();
    const fast=await person("fast");
    await expect(anonymousMeetingKeys(a.card,a.one,fast.card,fast.device)).rejects.toThrow();
  });
  it("native-QA wrapper не выдаёт закрытые ключи и отказывает после lock или отзыва",async()=>{
    const peer=await person(),local=await createAccount({password:"изолированный тестовый пароль 42",name:"Тест",callsign:"Линия",deviceName:"QA"});
    try {
      const localCard=invitation(local.session,"anon"),localId=local.session.personas.anon.id,localDevice=local.session.deviceIds.anon;
      const route=await makeAnonymousMailboxRoute(peer.card,peer.device,localId,onion(),1,now-1,now+3600,
        payload=>sign(ANONYMOUS_MAILBOX_ROUTE_TYPE,payload,peer.one));
      const certificate=base64url.encode(randomBytes(256)),raw=randomBytes(32);
      const auth={privateKey:base64url.encode(raw),publicKey:base64url.encode(x25519.getPublicKey(raw))};raw.fill(0);
      const token=await sealAnonymousMailboxIntro(peer.card,peer.device,localCard,localDevice,route,certificate,auth,now,peer.one,
        claims=>sign(ANONYMOUS_MAILBOX_INTRO_TYPE,claims,peer.one));
      const checked=await inspectAnonymousIntroForNativeQa(local.session,token,peer.card,peer.device,now);
      expect(checked.certificate).toBe(certificate);expect(checked.device).toBe(peer.device);
      expect(JSON.stringify(checked)).not.toContain(auth.privateKey);
      expect(Object.hasOwn(checked,"clientAuth")).toBe(false);
      await expect(inspectAnonymousIntroForNativeQa(local.session,token,peer.revoked,peer.device,now)).rejects.toThrow();
      const pending=inspectAnonymousIntroForNativeQa(local.session,token,peer.card,peer.device,now);
      lockAccount(local.session);await expect(pending).rejects.toThrow();
    } finally {lockAccount(local.session);}
  },30000);
  it("шифрует маршрут и сертификат только для подтверждённой пары устройств",async()=>{
    const f=await setup();expect(f.keyA).toEqual(f.keyB);
    const raw=base64url.decode(f.a.one.d),oldSecret=ed25519.utils.toMontgomerySecret(raw);
    const shared=x25519.getSharedSecret(oldSecret,ed25519.utils.toMontgomery(base64url.decode(f.b.one.x)));
    const material=await crypto.subtle.importKey("raw",Uint8Array.from(shared),"HKDF",false,["deriveBits"]);
    const pair=[f.a.id+"/"+f.a.device,f.b.id+"/"+f.b.device].sort().join("|");
    const oldKey=new Uint8Array(await crypto.subtle.deriveBits({name:"HKDF",hash:"SHA-256",salt:new Uint8Array(32),
      info:new TextEncoder().encode("AltNet anonymous contact introduction v1|"+pair)},material,256));
    expect(oldKey).not.toEqual(f.keyA);raw.fill(0);oldSecret.fill(0);shared.fill(0);oldKey.fill(0);
    const token=await f.make();
    expect(token).not.toContain(f.route);expect(token).not.toContain(f.certificate);expect(token).not.toContain(f.clientAuth.privateKey);expect(token).not.toContain(f.a.id);expect(token).not.toContain(f.b.id);
    const opened=await openAnonymousMailboxIntro(token,f.b.card,f.b.device,f.a.card,f.a.device,now,f.b.one);
    expect(opened.route.issuer).toBe(f.a.id);expect(opened.route.recipient).toBe(f.b.id);expect(opened.certificate).toBe(f.certificate);
    expect(opened.clientAuth).toEqual(f.clientAuth);
    await expect(openAnonymousMailboxIntro(token.replace("intro-v2.","intro-v1."),f.b.card,f.b.device,f.a.card,f.a.device,now,f.b.one)).rejects.toThrow();
    const c=await person(),wrong=await anonymousContactIntroKey(c.card,c.one,f.a.card,f.a.device);
    await expect(openAnonymousMailboxIntro(token,c.card,c.device,f.a.card,f.a.device,now,c.one)).rejects.toThrow();
    await expect(openAnonymousMailboxIntro(token,f.b.card,f.b.device,f.a.card,f.a.device,now,c.one)).rejects.toThrow();
    const [head,...rest]=token.split(".");const damaged=head+"."+rest.slice(0,-1).join(".")+"."+(rest.at(-1)![0]==="A"?"B":"A")+rest.at(-1)!.slice(1);
    await expect(openAnonymousMailboxIntro(damaged,f.b.card,f.b.device,f.a.card,f.a.device,now,f.b.one)).rejects.toThrow();
    f.keyA.fill(0);f.keyB.fill(0);wrong.fill(0);
  },30000);
  it("отказывает при отозванном устройстве, другом профиле или подмене карточки",async()=>{
    const f=await setup(),token=await f.make(),other=await person(),fast=await person("fast");
    await expect(openAnonymousMailboxIntro(token,f.b.card,f.b.device,f.a.revoked,f.a.device,now,f.b.one)).rejects.toThrow();
    await expect(openAnonymousMailboxIntro(token,f.b.revoked,f.b.device,f.a.card,f.a.device,now,f.b.one)).rejects.toThrow();
    await expect(openAnonymousMailboxIntro(token,f.b.card,f.b.device,other.card,other.device,now,f.b.one)).rejects.toThrow();
    await expect(openAnonymousMailboxIntro(token,f.b.card,f.b.secondDevice,f.a.card,f.a.device,now,f.b.one)).rejects.toThrow(/активному устройству/);
    await expect(openAnonymousMailboxIntro(token,f.b.card,f.b.device,f.a.card,f.a.device,now,{...f.b.one,d:other.one.d})).rejects.toThrow();
    await expect(anonymousContactIntroKey(f.a.card,f.a.one,fast.card,fast.device)).rejects.toThrow();
    await expect(anonymousContactIntroKey(f.a.card,f.a.one,f.a.card,f.a.device)).rejects.toThrow();
    await expect(f.make(f.route,null)).rejects.toThrow();
  },30000);
  it("отвергает клиентский секрет, не соответствующий выданному публичному ключу",async()=>{
    const f=await setup(),wrong={...f.clientAuth,publicKey:base64url.encode(randomBytes(32))};
    await expect(sealAnonymousMailboxIntro(f.a.card,f.a.device,f.b.card,f.b.device,f.route,f.certificate,wrong,now,f.a.one,
      claims=>sign(ANONYMOUS_MAILBOX_INTRO_TYPE,claims,f.a.one))).rejects.toThrow(/ключ/);
    await expect(sealAnonymousMailboxIntro(f.a.card,f.a.device,f.b.card,f.b.device,f.route,f.certificate,null,now,f.a.one,
      claims=>sign(ANONYMOUS_MAILBOX_INTRO_TYPE,claims,f.a.one))).rejects.toThrow();
  },30000);
  it("атомарно защищает поколение, сертификат и обе текущие карточки от повтора и подмены",async()=>{
    const f=await setup(),first=await f.make();
    await expect(acceptAnonymousMailboxIntro(first,f.b.card,f.b.device,f.a.card,f.a.device,now,f.b.one,f.store)).resolves.toMatchObject({recipient:f.b.id});
    const again=await f.make();expect(again).not.toBe(first);
    await expect(acceptAnonymousMailboxIntro(again,f.b.card,f.b.device,f.a.card,f.a.device,now,f.b.one,f.store)).resolves.toMatchObject({recipient:f.b.id});
    const replacementKey=randomBytes(32),replacementAuth={privateKey:base64url.encode(replacementKey),
      publicKey:base64url.encode(x25519.getPublicKey(replacementKey))};replacementKey.fill(0);
    const switched=await sealAnonymousMailboxIntro(f.a.card,f.a.device,f.b.card,f.b.device,f.route,f.certificate,
      replacementAuth,now,f.a.one,claims=>sign(ANONYMOUS_MAILBOX_INTRO_TYPE,claims,f.a.one));
    await expect(acceptAnonymousMailboxIntro(switched,f.b.card,f.b.device,f.a.card,f.a.device,now,f.b.one,f.store))
      .rejects.toThrow(/противоречивый/);
    const altered=await f.make(f.route,base64url.encode(randomBytes(256)));
    await expect(acceptAnonymousMailboxIntro(altered,f.b.card,f.b.device,f.a.card,f.a.device,now,f.b.one,f.store)).rejects.toThrow(/противоречивый/);
    const revoked=await f.make(await issue(f.a,f.b,2,null),null);
    await expect(acceptAnonymousMailboxIntro(revoked,f.b.card,f.b.device,f.a.card,f.a.device,now,f.b.one,f.store)).resolves.toMatchObject({certificate:null});
    await expect(acceptAnonymousMailboxIntro(first,f.b.card,f.b.device,f.a.card,f.a.device,now,f.b.one,f.store)).rejects.toThrow(/Устаревший/);
    const snapshot=await f.store.read();f.store.recipient="0".repeat(64);
    await expect(acceptAnonymousMailboxIntro(await f.make(await issue(f.a,f.b,3)),f.b.card,f.b.device,f.a.card,f.a.device,now,f.b.one,f.store)).rejects.toThrow(/изменились/);
    expect(await f.store.read()).toEqual(snapshot);
    f.store.recipient=await digest(f.b.card);f.store.sender="0".repeat(64);
    await expect(acceptAnonymousMailboxIntro(await f.make(await issue(f.a,f.b,3)),f.b.card,f.b.device,f.a.card,f.a.device,now,f.b.one,f.store)).rejects.toThrow(/изменились/);
    expect(await f.store.read()).toEqual(snapshot);
  },30000);
  it("повторно проверяет сохранённый floor и не открывает истёкший маршрут",async()=>{
    const f=await setup(),first=await f.make();
    await acceptAnonymousMailboxIntro(first,f.b.card,f.b.device,f.a.card,f.a.device,now,f.b.one,f.store);
    const original=await f.store.read(),key=Object.keys(original.entries)[0];
    f.store.value=structuredClone(original);f.store.value.entries[key].generation++;
    await expect(acceptAnonymousMailboxIntro(await f.make(await issue(f.a,f.b,2)),f.b.card,f.b.device,f.a.card,f.a.device,now,f.b.one,f.store)).rejects.toThrow(/Повреждено/);
    f.store.value=structuredClone(original);f.store.value.entries[key].signatureHash="0".repeat(64);
    await expect(acceptAnonymousMailboxIntro(await f.make(await issue(f.a,f.b,2)),f.b.card,f.b.device,f.a.card,f.a.device,now,f.b.one,f.store)).rejects.toThrow(/Повреждено/);
    f.store.value=structuredClone(original);const prior=f.store.value.entries[key].token;
    f.store.value.entries[key].token=prior.slice(0,-1)+(prior.at(-1)==="A"?"B":"A");
    await expect(acceptAnonymousMailboxIntro(await f.make(await issue(f.a,f.b,2)),f.b.card,f.b.device,f.a.card,f.a.device,now,f.b.one,f.store)).rejects.toThrow();
    f.store.value=structuredClone(original);
    const later=now+3601;
    await expect(openAnonymousMailboxIntro(first,f.b.card,f.b.device,f.a.card,f.a.device,later,f.b.one)).rejects.toThrow(/истёк/);
    const next=await f.make(await issue(f.a,f.b,2,onion(),later),f.certificate,later);
    await expect(acceptAnonymousMailboxIntro(next,f.b.card,f.b.device,f.a.card,f.a.device,later,f.b.one,f.store)).resolves.toMatchObject({recipient:f.b.id});
  },30000);
});
