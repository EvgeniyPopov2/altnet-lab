import { base64url, CompactEncrypt, CompactSign, compactDecrypt, compactVerify, decodeProtectedHeader, exportJWK, generateKeyPair, importJWK } from "jose";

export type SecretKey = { x: string; d: string };
export type Lock = { key: CryptoKey; salt: string };
const encoder = new TextEncoder();
const decoder = new TextDecoder("utf-8", { fatal: true });
const ITERATIONS = 600000;
export const MAX_BODY = 3 * 1024 * 1024;

export function requireValue(condition: unknown, message = "Недопустимый формат данных учётной записи."): asserts condition {
  if (!condition) throw new Error(message);
}
export function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
export function fields(value: unknown, keys: string[]): asserts value is Record<string, unknown> {
  requireValue(record(value) && Object.keys(value).length === keys.length && keys.every(k => Object.hasOwn(value, k)));
}
export function bytes(text: string) { return encoder.encode(text); }
export function fromBytes(data: Uint8Array) { return decoder.decode(data); }
export function random(size = 32) { return base64url.encode(crypto.getRandomValues(new Uint8Array(size))); }
export function binaryString(value: unknown, length: number): asserts value is string {
  requireValue(typeof value === "string" && value.length === Math.ceil(length * 4 / 3) && /^[A-Za-z0-9_-]+$/.test(value)
    && base64url.encode(base64url.decode(value)) === value);
}
export async function digest(text: string) {
  return [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes(text)))].map(b => b.toString(16).padStart(2, "0")).join("");
}
export function hexFingerprint(value: string) {
  requireValue(typeof value === "string" && value.length <= 160);
  const normalized = value.replace(/[\s:-]/g, "").toLowerCase();
  requireValue(/^[a-f0-9]{64}$/.test(normalized), "Требуется полный отпечаток SHA-256.");
  return normalized;
}
export async function fingerprint(x: string) {
  binaryString(x, 32);
  // RFC 7638, lexicographically sorted Ed25519 JWK members.
  return digest(JSON.stringify({ crv: "Ed25519", kty: "OKP", x }));
}
export async function keypair(): Promise<SecretKey> {
  const pair = await generateKeyPair("EdDSA", { crv: "Ed25519", extractable: true });
  const jwk = await exportJWK(pair.privateKey);
  binaryString(jwk.x, 32); binaryString(jwk.d, 32);
  return { x: jwk.x, d: jwk.d };
}
export function boundedText(value: unknown, limit: number, field: string): asserts value is string {
  requireValue(typeof value === "string" && value.length > 0 && value.length <= limit && value.trim() === value
    && !/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u.test(value), "Проверьте поле «" + field + "».");
}
export function envelope(prefix: string, value: unknown) {
  const json = JSON.stringify(value);
  requireValue(bytes(json).length <= MAX_BODY, "Слишком большой документ.");
  return prefix + base64url.encode(bytes(json));
}
export function unpack(prefix: string, token: string): unknown {
  requireValue(typeof token === "string" && token.startsWith(prefix) && token.length <= MAX_BODY * 2);
  const data = token.slice(prefix.length);
  requireValue(/^[A-Za-z0-9_-]+$/.test(data));
  const raw = base64url.decode(data);
  requireValue(raw.length <= MAX_BODY && base64url.encode(raw) === data);
  return JSON.parse(fromBytes(raw));
}
export async function sign(typ: string, payload: unknown, key: SecretKey) {
  const privateKey = await importJWK({ kty:"OKP", crv:"Ed25519", ...key }, "EdDSA");
  return new CompactSign(bytes(JSON.stringify(payload))).setProtectedHeader({ alg:"EdDSA", typ }).sign(privateKey);
}
export async function verify(typ: string, token: string, x: string): Promise<unknown> {
  requireValue(typeof token === "string" && token.length < MAX_BODY);
  const header = decodeProtectedHeader(token);
  fields(header, ["alg","typ"]); requireValue(header.alg === "EdDSA" && header.typ === typ);
  binaryString(x, 32);
  const key = await importJWK({ kty:"OKP", crv:"Ed25519", x }, "EdDSA");
  const { payload } = await compactVerify(token, key, { algorithms:["EdDSA"] });
  return JSON.parse(fromBytes(payload));
}
export function readUnverified(token: string): unknown {
  requireValue(typeof token === "string" && token.length < MAX_BODY);
  const parts = token.split("."); requireValue(parts.length === 3);
  for (const part of parts) requireValue(/^[A-Za-z0-9_-]+$/.test(part) && base64url.encode(base64url.decode(part))===part);
  return JSON.parse(fromBytes(base64url.decode(parts[1])));
}
export async function passwordLock(password: string, salt = random(16), forWrapping=false): Promise<Lock> {
  requireValue(typeof password === "string" && password.length >= 12 && password.length <= 256, "Пароль должен содержать от 12 до 256 символов.");
  binaryString(salt, 16);
  const material = await crypto.subtle.importKey("raw", bytes(password), "PBKDF2", false, ["deriveKey"]);
  const key = await crypto.subtle.deriveKey({ name:"PBKDF2", salt:Uint8Array.from(base64url.decode(salt)), iterations:ITERATIONS, hash:"SHA-256" },
    material, { name:"AES-GCM", length:256 }, forWrapping, ["encrypt","decrypt"]);
  return { key, salt };
}
export function headerOf(token: string, typ: string, withPassword: boolean) {
  requireValue(typeof token === "string" && token.length > 0 && token.length <= MAX_BODY * 2 && /^[A-Za-z0-9._-]+$/.test(token));
  const parts = token.split(".");
  requireValue(parts.length === 5 && parts[0].length <= 512 && parts[1] === "");
  const header = decodeProtectedHeader(token);
  fields(header, withPassword ? ["typ","alg","enc","salt","iterations"] : ["typ","alg","enc"]);
  requireValue(header.alg === "dir" && header.enc === "A256GCM" && header.typ === typ);
  if (withPassword) { requireValue(header.iterations === ITERATIONS); binaryString(header.salt, 16); }
  return header;
}
export async function seal(typ: string, text: string, key: CryptoKey | Uint8Array, salt?: string) {
  const clear = bytes(text);
  try {
    requireValue(clear.length <= MAX_BODY, "Слишком большой зашифрованный документ.");
    return await new CompactEncrypt(clear).setProtectedHeader({ alg:"dir", enc:"A256GCM", typ, ...(salt ? { salt, iterations:ITERATIONS } : {}) }).encrypt(key);
  } finally { clear.fill(0); }
}
export async function open(typ: string, token: string, key: CryptoKey | Uint8Array, withPassword = false) {
  headerOf(token, typ, withPassword);
  try {
    const {plaintext} = await compactDecrypt(token, key, {keyManagementAlgorithms:["dir"], contentEncryptionAlgorithms:["A256GCM"]});
    try { requireValue(plaintext.length <= MAX_BODY); return fromBytes(plaintext); } finally { plaintext.fill(0); }
  } catch { throw new Error("Не удалось открыть защищённые данные. Проверьте пароль или код восстановления."); }
}
export async function lockOf(typ: string, token: string, password: string) {
  const header = headerOf(token, typ, true);
  return passwordLock(password, header.salt as string);
}
export function recoveryKey(code: string) {
  requireValue(typeof code === "string" && code.startsWith("ALT-R1-"), "Проверьте код восстановления.");
  const key = code.slice(7); binaryString(key, 32);
  return base64url.decode(key);
}

