import {CompactEncrypt,compactDecrypt,decodeProtectedHeader,exportJWK,generateKeyPair,importJWK} from "jose";
import {binaryString,bytes,digest,fields,fromBytes,random,requireValue} from "./accountCrypto";
import type {MailPeer} from "./mailIntroduction";

export const MAX_RELAYS=4;
export type MailChain={limit:number;entry:string;x:string;y:string};
const TYPE="altnet-mail-return-v2+jwe";
const ALGORITHM="ECDH-ES";
const CURVE="P-256";
const ENC="A256GCM";
export function checkChain(value:unknown):asserts value is MailChain{
  fields(value,["limit","entry","x","y"]);
  requireValue(typeof value.limit==="number"&&Number.isInteger(value.limit)&&value.limit>=2&&value.limit<=MAX_RELAYS);
  requireValue(typeof value.entry==="string"&&/^[a-f0-9]{64}$/.test(value.entry));
  binaryString(value.x,32);binaryString(value.y,32);
}
// Для каждой попытки отдельная привязка. Идентификаторы посредников в подпись не включаются.
export function entryFor(peer:MailPeer,nonce:string,salt:string){
  binaryString(salt,24);
  return digest(["altnet-mail-entry-v2",nonce,salt,peer.id,peer.device].join("|"));
}
export async function createChain(first:MailPeer,nonce:string,limit:number){
  const pair=await generateKeyPair(ALGORITHM,{crv:CURVE,extractable:true});
  const {x,y,d}=await exportJWK(pair.privateKey);
  binaryString(d,32);
  const salt=random(24);
  const chain={entry:await entryFor(first,nonce,salt),limit,x,y};
  checkChain(chain);
  return {chain,secret:d,salt};
}
function publicKey(chain:MailChain){
  checkChain(chain);
  return {kty:"EC",crv:CURVE,x:chain.x,y:chain.y};
}
export async function validateReplyKey(chain:MailChain){
  await importJWK(publicKey(chain),ALGORITHM);
}
// Стандартный JWE поверх попарного канала. Ответ может прочитать только инициатор.
export async function sealAnswer(chain:MailChain,proof:string){
  const key=await importJWK(publicKey(chain),ALGORITHM);
  const plain=bytes(proof);
  try{
    return await new CompactEncrypt(plain).setProtectedHeader({typ:TYPE,alg:ALGORITHM,enc:ENC}).encrypt(key);
  }finally{plain.fill(0);}
}
export function checkAnswer(token:string){
  requireValue(typeof token==="string"&&/^[a-zA-Z0-9_-]{1,768}\.\.[a-zA-Z0-9_-]{16}\.[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]{22}$/.test(token));
  const header=decodeProtectedHeader(token);
  fields(header,["typ","alg","enc","epk"]);
  requireValue(header.typ===TYPE&&header.alg===ALGORITHM&&header.enc===ENC);
  fields(header.epk,["kty","crv","x","y"]);
  requireValue(header.epk.kty==="EC"&&header.epk.crv===CURVE);
  binaryString(header.epk.x,32);binaryString(header.epk.y,32);
}
export async function openAnswer(chain:MailChain,secret:string,token:string){
  checkAnswer(token);binaryString(secret,32);
  const key=await importJWK({...publicKey(chain),d:secret},ALGORITHM);
  const {plaintext}=await compactDecrypt(token,key,{keyManagementAlgorithms:[ALGORITHM],contentEncryptionAlgorithms:[ENC]});
  try{return fromBytes(plaintext);}finally{plaintext.fill(0);}
}
