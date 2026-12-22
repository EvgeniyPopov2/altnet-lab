import { base64url } from "jose";
import { ed25519, x25519 } from "@noble/curves/ed25519.js";
import { bytes, fields, open, requireValue, seal, sign, verify, type SecretKey } from "./accountCrypto";
import type { Persona } from "./accountRoster";

import {mediaTypes,isMedia,mediaLimit} from "./messageMedia";
import {FIND_LIMIT} from "./mailIntroduction";

const SIGN = "altnet-attachment-v1+jws";
const BOX = "altnet-attachment-v1+jwe";
export const PART = 192 * 1024;
export const MAX_FILE = 64 * 1024 * 1024;
export const STREAM_LIMIT = 3*1024**3;
export const MAIL_LIMIT=10*1024*1024+64*1024;
export const MAIL_PACKET_LIMIT=MAIL_LIMIT+8192;
export const kinds = {...mediaTypes,mail:"application/vnd.altnet.letter",film:"application/vnd.altnet.video",webm:"video/webm",png:"image/png", pdf:"application/pdf", txt:"text/plain", zip:"application/zip"} as const;
export type FileKind = keyof typeof kinds;
type Endpoint = { person: Persona; device: string };
export type Delivery = {scope:string; caption:string; note:boolean};
export type Descriptor = { id: string; cid: string; size: number; kind: FileKind; expires: number; delivery?:Delivery };

function publicKey(p: Endpoint) {
  const d = p.person.devices.find(row => !row.revoked && row.id === p.device);
  requireValue(d, "Устройство отозвано.");
  return d.key;
}

function hex(raw: Uint8Array) {
  return Array.from(raw, b => b.toString(16).padStart(2,"0")).join("");
}

export async function fileDigest(data: Uint8Array<ArrayBuffer>) {
  return "cidv1-sha256-"+hex(new Uint8Array(await crypto.subtle.digest("SHA-256",data)));
}

function valid(meta: Descriptor) {
  fields(meta, ["id","cid","size","kind","expires",...(meta.delivery?["delivery"]:[])]);
  requireValue((meta.kind==="mail")===(meta.delivery?.scope==="mail"));
  if(isMedia(meta.kind))requireValue((meta.delivery?.scope==="dm"||meta.delivery?.scope==="dm-story"&&(meta.kind==="circle"||meta.kind==="voice"))&&meta.delivery.note===false&&meta.size<=mediaLimit(meta.kind));
  if(meta.kind==="mail")requireValue(meta.size<=MAIL_LIMIT&&meta.delivery?.caption==="v1"&&meta.delivery.note===false);
  if(meta.delivery){
    fields(meta.delivery,["scope","caption","note"]);
    const {scope,caption,note}=meta.delivery;
    requireValue(typeof scope==="string" && (scope==="mail"||scope==="mail-registry"||scope==="mail-find"||scope==="mail-route"||scope==="mail-receipt"||scope==="dm-sync"||scope==="dm-story"||scope==="dm-pack"||scope==="dm"||/^c[a-f0-9]{15}:[a-f0-9]{64}:[a-f0-9]{64}:[1-9][0-9]{0,15}:[1-9][0-9]{0,15}:[1-9][0-9]{0,15}$/.test(scope)));
    if(scope==="dm-pack")requireValue(meta.kind==="txt"&&meta.size<=8*1048576&&note===false&&caption==="v1");
    if(scope==="dm-story"){
      const pin=caption==="pin-v1"||caption==="pin-music-v1";
      requireValue((meta.kind==="voice"?caption===(pin?"pin-music-v1":"music-v1"):(meta.kind==="png"||meta.kind==="circle")&&caption===(pin?"pin-v1":"v1"))&&
        meta.size<=10*1024*1024&&meta.expires<=Date.now()+(pin?7:1)*86400000+60000&&note===false);
    }
    if(scope==="dm-sync")requireValue(meta.kind==="txt"&&meta.size<=48000&&note===false&&caption==="v1");
    if(scope==="mail-route")requireValue(meta.kind==="txt"&&meta.size<=MAIL_PACKET_LIMIT&&note===false&&
      typeof caption==="string"&&/^r1:[da]:[a-f0-9]{64}:[a-f0-9]{64}:[a-f0-9]{64}:[0-9]{13}:[1-5]$/.test(caption));
    if(scope==="mail-receipt")requireValue(meta.kind==="txt"&&meta.size===64&&note===false&&caption==="stored-v1");
    if(scope==="mail-registry")requireValue(meta.kind==="txt"&&meta.size<=12288&&note===false&&
      typeof caption==="string"&&/^names-[qr]:[0-9]{13}:[a-f0-9]{64}$/.test(caption));
    if(scope==="mail-find")requireValue(meta.kind==="txt"&&meta.size<=FIND_LIMIT&&note===false&&
      typeof caption==="string"&&/^find:[0-9]{13}:[a-f0-9]{64}$/.test(caption));
    requireValue(typeof caption==="string" && bytes(JSON.stringify(caption)).length<=600 &&
      !/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u.test(caption) && typeof note==="boolean" &&
      (!note||(scope==="dm"&&caption.trim()&&meta.kind==="txt"&&meta.size===1)), "Сократите сообщение до 600 байт.");
  }
  const now = Date.now();
  requireValue(typeof meta.id==="string" && /^[a-f0-9]{64}$/.test(meta.id) &&
    typeof meta.cid==="string" && /^cidv1-sha256-[a-f0-9]{64}$/.test(meta.cid) &&
    Number.isSafeInteger(meta.size) && meta.size>0 && meta.size<=((meta.kind==="txt"||meta.kind==="film"||meta.kind==="webm")?STREAM_LIMIT:MAX_FILE) &&
    typeof meta.kind==="string" && Object.hasOwn(kinds,meta.kind) &&
    Number.isSafeInteger(meta.expires) && meta.expires>now && meta.expires<=now+8*86400000);
  return meta;
}

function params(meta:Descriptor,index:number) {
  const iv=new Uint8Array(12);
  new DataView(iv.buffer).setUint32(8,index);
  return {name:"AES-GCM",iv,additionalData:bytes([meta.id,meta.cid,meta.size,meta.kind,index].join("|")),tagLength:128};
}

function partReader(meta:Descriptor,body:CryptoKey,guard:()=>void){
  return async (i:number,encrypted:ArrayBuffer) => {
    guard();
    requireValue(Number.isSafeInteger(i)&&i>=0&&i*PART<meta.size&&meta.expires>Date.now()&&
      encrypted.byteLength===Math.min(PART,meta.size-i*PART)+16);
    const data=await crypto.subtle.decrypt(params(meta,i),body,encrypted);
    try{guard();return new Uint8Array(data);}
    catch(e){new Uint8Array(data).fill(0);throw e;}
  };
}

export async function linkedReader(meta:Descriptor,encoded:string,guard:()=>void){
  guard();valid(meta);
  const raw=base64url.decode(encoded);
  try{
    requireValue(raw.length===32);
    const body=await crypto.subtle.importKey("raw",Uint8Array.from(raw),"AES-GCM",false,["decrypt"]);
    guard();
    return partReader(meta,body,guard);
  }finally{raw.fill(0);}
}

// Каждая отправка получает новый случайный идентификатор и ключ. Для заголовка
// и тела используются разные назначения HKDF. Номер части однозначен в пределах ключа.
export function attachmentCrypto(secret:SecretKey, me:Endpoint, peer:Endpoint, guard:()=>void) {
  const profile=me.person.profile;
  requireValue(profile===peer.person.profile && me.person.id!==peer.person.id && publicKey(me)===secret.x);
  const remote=publicKey(peer);
  function binding(send:boolean) {
    const [a,b]=send?[me,peer]:[peer,me];
    return [profile,a.person.id,a.device,b.person.id,b.device].join("|");
  }
  async function key(send:boolean,id:string,purpose:"meta"|"body",transfer=false) {
    guard();
    requireValue(/^[a-f0-9]{64}$/.test(id));
    const raw=base64url.decode(secret.d);
    let scalar:Uint8Array|undefined,shared:Uint8Array|undefined;
    try {
      scalar=ed25519.utils.toMontgomerySecret(raw);
      shared=x25519.getSharedSecret(scalar,ed25519.utils.toMontgomery(base64url.decode(remote)));
      const material=await crypto.subtle.importKey("raw",Uint8Array.from(shared),"HKDF",false,["deriveKey"]);
      return await crypto.subtle.deriveKey({name:"HKDF",hash:"SHA-256",salt:bytes(id),
        info:bytes("AltNet attachment v1|"+purpose+"|"+binding(send))},material,
        {name:"AES-GCM",length:256},transfer&&purpose==="body",["encrypt","decrypt"]);
    } finally {raw.fill(0);scalar?.fill(0);shared?.fill(0);}
  }
  return {
    async writer(size:number,cid:string,kind:FileKind,delivery?:Delivery) {
      guard();
      const id=hex(crypto.getRandomValues(new Uint8Array(32)));
      const meta=valid({id,size,cid,kind,...(delivery?{delivery}:{}),expires:Date.now()+(delivery?.scope==="dm-story"&&delivery.caption!=="pin-v1"&&delivery.caption!=="pin-music-v1"?1:7)*86400000});
      const signature=await sign(SIGN,{context:binding(true),meta},secret);
      const header=await seal(BOX,signature,await key(true,id,"meta"));
      requireValue(header.length<=4096);
      const body=await key(true,id,"body");
      let offset=0;
      return {id,header,async encrypt(data:Uint8Array<ArrayBuffer>){
        guard();
        requireValue(data.length===Math.min(PART*8,size-offset)&&data.length>0);
        const first=offset/PART;
        offset+=data.length; // Не использовать тот же nonce повторно, даже если операция прервана.
        const out=new Uint8Array(data.length+16*Math.ceil(data.length/PART));
        for(let pos=0,i=0;pos<data.length;pos+=PART,i++){
          guard();
          out.set(new Uint8Array(await crypto.subtle.encrypt(params(meta,first+i),body,data.subarray(pos,pos+PART))),i*(PART+16));
        }
        guard();
        return out.buffer;
      }};
    },
    async encode(data:Uint8Array<ArrayBuffer>,kind:FileKind,delivery?:Delivery) {
      guard();
      requireValue(data.length<=MAX_FILE);
      const id=hex(crypto.getRandomValues(new Uint8Array(32)));
      const meta=valid({id,kind,...(delivery?{delivery}:{}),size:data.length,cid:await fileDigest(data),expires:Date.now()+(delivery?.scope==="dm-story"&&delivery.caption!=="pin-v1"&&delivery.caption!=="pin-music-v1"?1:7)*86400000});
      const signature=await sign(SIGN,{context:binding(true),meta},secret);
      const header=await seal(BOX,signature,await key(true,id,"meta"));
      const body=await key(true,id,"body");
      const out=new Uint8Array(data.length+16*Math.ceil(data.length/PART));
      for(let pos=0,i=0;pos<data.length;pos+=PART,i++){
        guard();
        out.set(new Uint8Array(await crypto.subtle.encrypt(params(meta,i),body,data.subarray(pos,pos+PART))),i*(PART+16));
      }
      guard();
      requireValue(header.length<=4096);
      return {id,header,bytes:out.buffer};
    },
    async inspect(id:string,header:string,outgoing:boolean) {
      requireValue(typeof header==="string" && header.length<=4096);
      const claims=await verify(SIGN,await open(BOX,header,await key(outgoing,id,"meta")),outgoing?secret.x:remote);
      fields(claims,["context","meta"]);
      const meta=valid(claims.meta as Descriptor);
      requireValue(claims.context===binding(outgoing) && meta.id===id);
      guard();
      return meta;
    },
    async reader(meta:Descriptor,outgoing=false) {
      const body=await key(outgoing,valid(meta).id,"body");
      return partReader(meta,body,guard);
    },
    // Только ключ тела одной проверенной передачи, внутри запечатанной реплики.
    async link(id:string,header:string,outgoing:boolean){
      const meta=await this.inspect(id,header,outgoing);
      requireValue((meta.kind==="film"||meta.kind==="webm"||meta.kind==="txt"&&meta.size>MAX_FILE)&&
        !meta.delivery?.note&&meta.delivery?.scope!=="dm-sync"&&!meta.delivery?.scope.startsWith("mail"));
      const body=await key(outgoing,id,"body",true);
      const raw=new Uint8Array(await crypto.subtle.exportKey("raw",body));
      try{guard();return {meta,contentKey:base64url.encode(raw)};}finally{raw.fill(0);}
    }
  };
}
