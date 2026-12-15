export function fingerprint(value:string) {
  return value.toUpperCase().match(/.{1,4}/g)?.join(" ") ?? "";
}
