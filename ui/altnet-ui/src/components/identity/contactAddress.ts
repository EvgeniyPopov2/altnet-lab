export const maxIdentityText = 6 * 1024 * 1024;

export function isJoinLink(value:unknown):boolean {
  return typeof value === "string" && /^alt:\/\/join\/(?:v1\/[A-Za-z0-9_-]{160}|v[23]\/[A-Za-z0-9_-]{260,1400})$/.test(value);
}

export function isContactLink(value:unknown): value is string {
  return typeof value === "string" && value.length<=maxIdentityText && (isJoinLink(value) || /^alt:\/\/contact\/v1\/[A-Za-z0-9_-]+$/.test(value));
}
