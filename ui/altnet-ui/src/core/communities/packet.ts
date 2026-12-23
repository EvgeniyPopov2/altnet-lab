import {parseBatch,type CatalogueBatch} from "./catalogue";
import {base64url} from "jose";
import {ed25519,x25519} from "@noble/curves/ed25519.js";
import {fields,requireValue,envelope,unpack,open,seal,sign,verify,type SecretKey} from "../identity/accountCrypto";
import type {Persona} from "../identity/accountRoster";
import {parsePacket,type Packet} from "./rooms";

export const ROOM_PREFIX="alt://community/v1/";
const SIGN="altnet-community-message-v1+jws",BOX="altnet-community-message-v1+jwe";
type Endpoint={person:Persona;device:string};
function publicKey({person,device}:Endpoint){
  const row=person.devices.find(d=>!d.revoked&&d.id===device);
  requireValue(row,"Устройство недоступно.");
  return row.key;
}

// Тот же способ получения ключа, что для своей пары устройств, с отдельным
// назначением, направлением и привязкой к обеим карточкам и устройствам.
async function withKey<T>(local:SecretKey,me:Endpoint,peer:Endpoint,send:boolean,purpose:string,
  run:(key:Uint8Array,context:string,from:Endpoint)=>Promise<T>){
  const profile=me.person.profile;
  requireValue(me.person.id!==peer.person.id&&profile===peer.person.profile&&publicKey(me)===local.x);
  const remote=publicKey(peer),from=send?me:peer,to=send?peer:me;
  const context=[profile,from.person.id,from.device,to.person.id,to.device].join("|");
  const raw=base64url.decode(local.d);
  let privateKey:Uint8Array|undefined,shared:Uint8Array|undefined,key:Uint8Array|undefined;
  try{
    privateKey=ed25519.utils.toMontgomerySecret(raw);
    shared=x25519.getSharedSecret(privateKey,ed25519.utils.toMontgomery(base64url.decode(remote)));
    const material=await crypto.subtle.importKey("raw",Uint8Array.from(shared),"HKDF",false,["deriveBits"]);
    key=new Uint8Array(await crypto.subtle.deriveBits({name:"HKDF",hash:"SHA-256",salt:new Uint8Array(32),
      info:new TextEncoder().encode(purpose+context)},material,256));
    return await run(key,context,from);
  }finally{raw.fill(0);privateKey?.fill(0);shared?.fill(0);key?.fill(0);}
}
type Wire=Packet|CatalogueBatch;
function parseWire(value:unknown,allow:boolean){
  if(allow&&(value as Wire)?.kind==="discovery")return parseBatch(value);
  return parsePacket(value);
}
export function exchange(local:SecretKey,me:Endpoint,peer:Endpoint,send:boolean,body:Packet|string):Promise<Packet|string>;
export function exchange(local:SecretKey,me:Endpoint,peer:Endpoint,send:boolean,body:Wire|string,allow:boolean):Promise<Wire|string>;
export async function exchange(local:SecretKey,me:Endpoint,peer:Endpoint,send:boolean,body:Wire|string,allow=false){
  return withKey(local,me,peer,send,"AltNet community delivery v1|",async(key,context,from)=>{
    if(typeof body!=="string"){
      requireValue(send);
      const signature=await sign(SIGN,{context,packet:parseWire(body,allow)},local);
      const token=envelope(ROOM_PREFIX,await seal(BOX,signature,key));
      requireValue(token.length<=60000,"Слишком большая лента.");
      return token;
    }
    requireValue(body.length<=60000);
    const encrypted=unpack(ROOM_PREFIX,body);
    requireValue(typeof encrypted==="string");
    const claims=await verify(SIGN,await open(BOX,encrypted,key),publicKey(from));
    fields(claims,["context","packet"]);requireValue(context===claims.context);
    return parseWire(claims.packet,allow);
  });
}

// Для большой группы тот же адресный обмен в отдельном контексте.
// Внутри находится подписанный комплект, который проверяется и при импорте.
export async function groupFile(local:SecretKey,me:Endpoint,peer:Endpoint,send:boolean,value:string){
  const type="altnet-group-file-v1+jwe";
  return withKey(local,me,peer,send,"AltNet group file v1|",key=>send?seal(type,value,key):open(type,value,key));
}
