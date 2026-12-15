import {describe,expect,it} from "vitest";
import {createHash,randomBytes} from "node:crypto";
import {mkdtemp,readFile,rm,rmdir,writeFile} from "node:fs/promises";
import {join} from "node:path";
import {tmpdir} from "node:os";
import {digest,envelope,fingerprint,keypair,sign,unpack} from "./accountCrypto";
import {device,signedCard,type Roster} from "./accountRoster";
import {acceptAnonymousMailboxRoute,ANONYMOUS_MAILBOX_ROUTE_TYPE,inspectAnonymousMailboxRoute,
  makeAnonymousMailboxRoute,type AnonymousRouteReplayState,type AnonymousRouteReplayStore} from "./anonymousMailboxRoute";

const recipient="b".repeat(64), now=1_800_000_000;
function onion() {
  const pub=randomBytes(32), version=Buffer.from([3]);
  const checksum=createHash("sha3-256").update(".onion checksum").update(pub).update(version).digest().subarray(0,2);
  const raw=Buffer.concat([pub,checksum,version]);
  let bits=0, value=0, result="";
  for(const byte of raw) { value=(value<<8)|byte;bits+=8;while(bits>=5){bits-=5;result+="abcdefghijklmnopqrstuvwxyz234567"[(value>>>bits)&31];value&=(1<<bits)-1;} }
  expect(bits).toBe(0);return result+".onion";
}
async function fixture(profile:"anon"|"fast"="anon") {
  const root=await keypair(),writer=await keypair(),one=await keypair(),two=await keypair();
  const d1=await device(one.x,"Первое"), d2=await device(two.x,"Второе");
  const start:Roster={v:1,profile,root:root.x,writer:writer.x,revision:1,prev:null,kind:"create",name:"Тест",callsign:"След",devices:[d1]};
  const first=await signedCard([],start,root), firstChain=unpack("alt://contact/v1/",first) as string[];
  const second:Roster={...start,revision:2,prev:await digest(firstChain[0]),kind:"edit",devices:[d1,d2]};
  const card=await signedCard(firstChain,second,writer), chain=unpack("alt://contact/v1/",card) as string[];
  const revoked=await signedCard(chain,{...second,revision:3,prev:await digest(chain[1]),devices:[{...d1,revoked:true},d2]},writer);
  return {card,revoked,device:d1.id,issuer:await fingerprint(root.x),one};
}
async function issue(f:Awaited<ReturnType<typeof fixture>>,generation=1,host:string|null=onion(),issued=now-20,expires=now+3600) {
  return makeAnonymousMailboxRoute(f.card,f.device,recipient,host,generation,issued,expires,
    payload=>sign(ANONYMOUS_MAILBOX_ROUTE_TYPE,payload,f.one));
}

// Test adapter only: the app must use its own atomic encrypted account store.
class EncryptedFixtureStore implements AnonymousRouteReplayStore {
  private path:string;
  private key:CryptoKey;
  cardHash:string;
  activeRecipient=recipient;
  constructor(path:string,key:CryptoKey,cardHash:string) {this.path=path;this.key=key;this.cardHash=cardHash;}
  async read():Promise<AnonymousRouteReplayState> {
    let data:Uint8Array;
    try {data=await readFile(this.path);} catch(error) {
      if((error as NodeJS.ErrnoException).code==="ENOENT")return {revision:0,entries:{}};
      throw error;
    }
    const clear=await crypto.subtle.decrypt({name:"AES-GCM",iv:Uint8Array.from(data.subarray(0,12))},this.key,Uint8Array.from(data.subarray(12)));
    return JSON.parse(new TextDecoder().decode(clear));
  }
  async compareAndSwap(expected:number,activeRecipient:string,cardHash:string,next:AnonymousRouteReplayState) {
    if(activeRecipient!==this.activeRecipient || cardHash!==this.cardHash || (await this.read()).revision!==expected)return false;
    const iv=crypto.getRandomValues(new Uint8Array(12));
    const encrypted=await crypto.subtle.encrypt({name:"AES-GCM",iv},this.key,new TextEncoder().encode(JSON.stringify(next)));
    await writeFile(this.path,Buffer.concat([iv,new Uint8Array(encrypted)]),{mode:0o600});return true;
  }
}

describe("Recipient-bound anonymous onion mailbox routes",()=>{
  it("accepts only a valid v3 onion signed by the active anon device for the named recipient",async()=>{
    const f=await fixture(), host=onion(), token=await issue(f,1,host);
    expect(await inspectAnonymousMailboxRoute(token,recipient,f.card,now)).toMatchObject({issuer:f.issuer,device:f.device,onion:host,generation:1});
    await expect(inspectAnonymousMailboxRoute(token,"c".repeat(64),f.card,now)).rejects.toThrow();
    const other=await fixture();
    await expect(inspectAnonymousMailboxRoute(token,recipient,other.card,now)).rejects.toThrow();
    const fast=await fixture("fast");
    await expect(issue(fast)).rejects.toThrow();
    const malformed=host.slice(0,10)+(host[10]==="a"?"b":"a")+host.slice(11);
    await expect(issue(f,1,malformed)).rejects.toThrow();
    const wrapped=unpack("alt://anon-mailbox-route/v1/",token) as {card:string;signature:string};
    const prefix="alt://anon-mailbox-route/v1/";
    const reordered=envelope(prefix,{signature:wrapped.signature,card:wrapped.card});
    const spaced=prefix+Buffer.from(JSON.stringify(wrapped,null,2)).toString("base64url");
    await expect(inspectAnonymousMailboxRoute(reordered,recipient,f.card,now)).rejects.toThrow(/Неканоническая/);
    await expect(inspectAnonymousMailboxRoute(spaced,recipient,f.card,now)).rejects.toThrow(/Неканоническая/);
    const alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let json=JSON.stringify(wrapped), encoded=Buffer.from(json).toString("base64url");
    while(encoded.length%4===0) {json+=" ";encoded=Buffer.from(json).toString("base64url");}
    const variant=encoded.slice(0,-1)+alphabet[alphabet.indexOf(encoded.at(-1)!)^1];
    expect(Buffer.from(variant,"base64url").equals(Buffer.from(encoded,"base64url"))).toBe(true);
    await expect(inspectAnonymousMailboxRoute(prefix+variant,recipient,f.card,now)).rejects.toThrow();
    const jws=wrapped.signature.split("."), sig=jws[2];
    expect(sig.length%4).toBe(2);
    jws[2]=sig.slice(0,-1)+alphabet[alphabet.indexOf(sig.at(-1)!)^1];
    expect(Buffer.from(jws[2],"base64url").equals(Buffer.from(sig,"base64url"))).toBe(true);
    await expect(inspectAnonymousMailboxRoute(envelope(prefix,{...wrapped,signature:jws.join(".")}),recipient,f.card,now)).rejects.toThrow();
    const parts=wrapped.signature.split(".");parts[1]=(parts[1][0]==="A"?"B":"A")+parts[1].slice(1);
    await expect(inspectAnonymousMailboxRoute(envelope("alt://anon-mailbox-route/v1/",{...wrapped,signature:parts.join(".")}),recipient,f.card,now)).rejects.toThrow();
  },30000);
  it("rechecks the current verified card, rejects revoked signers and expires routes",async()=>{
    const f=await fixture(), token=await issue(f);
    await expect(inspectAnonymousMailboxRoute(token,recipient,f.revoked,now)).rejects.toThrow(/отозвано/);
    await expect(inspectAnonymousMailboxRoute(token,recipient,f.card,now+3600)).rejects.toThrow(/истёк/);
    await expect(inspectAnonymousMailboxRoute(await issue(f,1,onion(),now+301,now+3600),recipient,f.card,now)).rejects.toThrow();
    await expect(issue(f,1,onion(),now,now+31*86400)).rejects.toThrow();
  },30000);
  it("persists anti-replay floors encrypted across restart and fails closed on contact changes",async()=>{
    const dir=await mkdtemp(join(tmpdir(),"altnet-anon-route-"));
    try {
      const f=await fixture(),cardHash=await digest(f.card),path=join(dir,"state.bin");
      const key=await crypto.subtle.generateKey({name:"AES-GCM",length:256},false,["encrypt","decrypt"]);
      let store=new EncryptedFixtureStore(path,key,cardHash);
      const old=await issue(f,1), latest=await issue(f,2), conflict=await issue(f,2);
      await acceptAnonymousMailboxRoute(old,recipient,f.card,now,store);
      await acceptAnonymousMailboxRoute(latest,recipient,f.card,now,store);
      const sealed=await readFile(path);expect(sealed.includes(Buffer.from("generation"))).toBe(false);
      store=new EncryptedFixtureStore(path,key,cardHash);
      await expect(acceptAnonymousMailboxRoute(old,recipient,f.card,now,store)).rejects.toThrow(/Устаревший/);
      await expect(acceptAnonymousMailboxRoute(conflict,recipient,f.card,now,store)).rejects.toThrow(/противоречивый/);
      await expect(acceptAnonymousMailboxRoute(latest,recipient,f.card,now,store)).resolves.toMatchObject({generation:2});
      const revoke=await issue(f,3,null);
      await expect(acceptAnonymousMailboxRoute(revoke,recipient,f.card,now,store)).resolves.toMatchObject({generation:3,onion:null});
      store=new EncryptedFixtureStore(path,key,cardHash);
      await expect(acceptAnonymousMailboxRoute(latest,recipient,f.card,now,store)).rejects.toThrow(/Устаревший/);
      expect(Object.values((await store.read()).entries)[0].token).toBe(revoke);
      const prior=await store.read();store.cardHash=await digest(f.revoked);
      await expect(acceptAnonymousMailboxRoute(await issue(f,4),recipient,f.card,now,store)).rejects.toThrow(/изменились/);
      expect(await store.read()).toEqual(prior);
      store.cardHash=cardHash;store.activeRecipient="c".repeat(64);
      await expect(acceptAnonymousMailboxRoute(await issue(f,4),recipient,f.card,now,store)).rejects.toThrow(/изменились/);
      expect(await store.read()).toEqual(prior);
      store.activeRecipient=recipient;
      const bad=structuredClone(prior), entry=Object.values(bad.entries)[0];entry.tokenHash="0".repeat(64);bad.revision++;
      expect(await store.compareAndSwap(prior.revision,recipient,cardHash,bad)).toBe(true);
      await expect(acceptAnonymousMailboxRoute(await issue(f,4),recipient,f.card,now,store)).rejects.toThrow(/Повреждено/);
    } finally {await rm(join(dir,"state.bin"),{force:true});await rmdir(dir);}
  },30000);
});
