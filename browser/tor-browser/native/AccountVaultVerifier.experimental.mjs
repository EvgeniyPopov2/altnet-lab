/* Experimental only: not wired into the browser, storage or account bridge.
 * Verifies authentication of the CURRENT caller-supplied JWE and password.
 * A future native caller must obtain the JWE from trusted storage itself and
 * recheck the same vault, account revision, context and WindowGlobal after
 * this asynchronous function returns. Never trust a page-supplied vault.
 * Decryption does NOT validate the local account structure or signed cards.
 */
const TYPE = "altnet-account-v1+jwe";
const ITERATIONS = 600000;
const MAX = 6 * 1024 * 1024;
const enc = new TextEncoder();
const dec = new TextDecoder("utf-8", {fatal:true});

function decode(text, expected, requireCanonical=false, allowEmpty=false) {
  if (allowEmpty && text === "") return new Uint8Array();
  if (typeof text !== "string" || !/^[A-Za-z0-9_-]+$/.test(text)) throw Error();
  const base = text.replace(/-/g,"+").replace(/_/g,"/");
  const raw = atob(base + "=".repeat((4 - base.length % 4) % 4));
  const bytes = Uint8Array.from(raw, c => c.charCodeAt(0));
  const canonical = btoa(raw).replace(/=/g,"").replace(/\+/g,"-").replace(/\//g,"_");
  if ((requireCanonical && canonical !== text) || (expected !== undefined && bytes.length !== expected)) throw Error();
  return bytes;
}

/** Authenticates data, returns only a boolean; never exposes cleartext or key.
 * Input JS strings and GC-managed memory cannot be guaranteed to be erased.
 */
export async function verifyNativeVault(vault, password) {
  let secret, plain, material;
  try {
    if (typeof password !== "string" || password.length < 12 || password.length > 256 ||
        typeof vault !== "string" || !vault || vault.length > MAX || !/^[A-Za-z0-9._-]+$/.test(vault)) return false;
    const parts = vault.split(".");
    if (parts.length !== 5 || parts[0].length > 512 || parts[1] !== "") return false;
    const header = JSON.parse(dec.decode(decode(parts[0])));
    if (!header || typeof header !== "object" || Array.isArray(header) ||
        Object.keys(header).sort().join(",") !== "alg,enc,iterations,salt,typ" ||
        header.typ !== TYPE || header.alg !== "dir" || header.enc !== "A256GCM" || header.iterations !== ITERATIONS) return false;
    const salt = decode(header.salt, 16, true), iv = decode(parts[2], 12), ciphertext = decode(parts[3], undefined, false, true), tag = decode(parts[4], 16);
    const payload = new Uint8Array(ciphertext.length + tag.length);
    payload.set(ciphertext); payload.set(tag, ciphertext.length);
    secret = enc.encode(password);
    material = await crypto.subtle.importKey("raw",secret,"PBKDF2",false,["deriveKey"]);
    const key = await crypto.subtle.deriveKey({name:"PBKDF2",salt,iterations:ITERATIONS,hash:"SHA-256"},
      material,{name:"AES-GCM",length:256},false,["decrypt"]);
    plain = new Uint8Array(await crypto.subtle.decrypt({name:"AES-GCM",iv,additionalData:enc.encode(parts[0]),tagLength:128},key,payload));
    if (plain.length > 3 * 1024 * 1024) return false;
    dec.decode(plain); // Existing account decoding rejects invalid UTF-8.
    return true;
  } catch {
    // Never return or log exception content: libraries may include input data.
    return false;
  } finally {
    secret?.fill(0); plain?.fill(0); material = undefined;
  }
}
