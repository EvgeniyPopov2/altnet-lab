import {describe,expect,it} from "vitest";
import {CompactEncrypt} from "jose";
import {createAccount,lockAccount,unlockAccount} from "../src/core/identity/account";
import {passwordLock,seal} from "../src/core/identity/accountCrypto";
import {verifyNativeVault} from "../../../browser/tor-browser/native/AccountVaultVerifier.experimental.mjs";

// Synthetic in-memory values only. Node WebCrypto and a JWE test vector do not
// test the privileged Gecko bridge, native storage, lock ordering or Windows.
const ascii="synthetic-test-password-2026";
const cases=[ascii,"парольДляТестовогоПрофиля42","cafe\u0301-synthetic-password-42","test-surrogate-"+"\ud800"+"-pass-42", "123456789012", "x".repeat(256), "test-emoji-🔐-password42"];
async function currentUnlock(vault,password) {
  try {const session=await unlockAccount(vault,password);lockAccount(session);return true;} catch {return false;}
}
function change(value) {const c=value[0]==="A"?"B":"A";return c+value.slice(1);}
function rewriteHeader(vault,edit) {
  const p=vault.split("."),value=JSON.parse(Buffer.from(p[0],"base64url").toString("utf8"));edit(value);
  p[0]=Buffer.from(JSON.stringify(value),"utf8").toString("base64url");return p.join(".");
}
async function account(password) {
  const made=await createAccount({password,name:"Тест",callsign:"След",deviceName:"Вектор"});
  lockAccount(made.session);return made.vault;
}

describe("Experimental independent verifier for existing JWE vault",()=>{
  it("agrees with current account unlock for real generated vaults and Unicode passwords",async()=>{
    for (const password of cases) {
      const vault=await account(password);
      expect(await verifyNativeVault(vault,password)).toBe(true);
      expect(await currentUnlock(vault,password)).toBe(true);
      expect(await verifyNativeVault(vault,password+"!wrong")).toBe(false);
      expect(await currentUnlock(vault,password+"!wrong")).toBe(false);
    }
  },60000);
  it("rejects corrupted compact fields, unsupported headers and wrong password",async()=>{
    const vault=await account(ascii),items=[];
    for (const index of [0,2,3,4]) {const p=vault.split(".");p[index]=change(p[index]);items.push(p.join("."));}
    items.push(rewriteHeader(vault,h=>{h.iterations=600001;}));
    items.push(rewriteHeader(vault,h=>{h.alg="none";}));
    items.push(rewriteHeader(vault,h=>{h.enc="A128GCM";}));
    items.push(rewriteHeader(vault,h=>{h.typ="other";}));
    items.push(rewriteHeader(vault,h=>{h.salt="A";}));
    items.push(rewriteHeader(vault,h=>{h.unknown=true;}));
    items.push("",vault+".","%%%",vault.replace("..",".x."));
    for(const item of items) {
      expect(await verifyNativeVault(item,ascii)).toBe(false);
      expect(await currentUnlock(item,ascii)).toBe(false);
    }
    expect(await verifyNativeVault(vault,"short")).toBe(false);
    expect(await currentUnlock(vault,"short")).toBe(false);
  },60000);
  it("matches legacy acceptance of equivalent noncanonical encoded tag bytes",async()=>{
    const vault=await account(ascii),parts=vault.split("."),original=parts[4];
    const alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    const alternative=[...alphabet].map(ch=>original.slice(0,-1)+ch)
      .find(value=>value!==original && Buffer.from(value,"base64url").equals(Buffer.from(original,"base64url")));
    expect(alternative).toBeDefined();parts[4]=alternative;
    const alias=parts.join(".");
    expect(await verifyNativeVault(alias,ascii)).toBe(await currentUnlock(alias,ascii));
  },30000);
  it("rejects authenticated plaintext beyond the existing account limit",async()=>{
    const lock=await passwordLock(ascii);
    const oversized=new Uint8Array(3*1024*1024+1);oversized.fill(65);
    const vault=await new CompactEncrypt(oversized).setProtectedHeader({typ:"altnet-account-v1+jwe",alg:"dir",enc:"A256GCM",
      salt:lock.salt,iterations:600000}).encrypt(lock.key);oversized.fill(0);
    expect(await verifyNativeVault(vault,ascii)).toBe(false);
    expect(await currentUnlock(vault,ascii)).toBe(false);
  },60000);
  it("rejects authenticated plaintext with invalid UTF-8",async()=>{
    const lock=await passwordLock(ascii);
    const vault=await new CompactEncrypt(new Uint8Array([0xc3,0x28])).setProtectedHeader({typ:"altnet-account-v1+jwe",
      alg:"dir",enc:"A256GCM",salt:lock.salt,iterations:600000}).encrypt(lock.key);
    expect(await verifyNativeVault(vault,ascii)).toBe(false);
    expect(await currentUnlock(vault,ascii)).toBe(false);
  },30000);
  it("proves authenticated bytes alone do not validate the account schema",async()=>{
    const lock=await passwordLock(ascii);
    const malformed=await seal("altnet-account-v1+jwe",JSON.stringify({bad:true}),lock.key,lock.salt);
    expect(await verifyNativeVault(malformed,ascii)).toBe(true);
    expect(await currentUnlock(malformed,ascii)).toBe(false);
  },30000);
});
