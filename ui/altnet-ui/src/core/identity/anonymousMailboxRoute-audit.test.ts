import {describe,expect,it} from "vitest";
import {base64url} from "jose";
import {sha3_256} from "@noble/hashes/sha3.js";
import {envelope,keypair,sign,unpack} from "./accountCrypto";
import {device,signedCard,type Roster} from "./accountRoster";
import {ANONYMOUS_MAILBOX_ROUTE_TYPE,inspectAnonymousMailboxRoute,makeAnonymousMailboxRoute} from "./anonymousMailboxRoute";

const now=1_800_000_000,recipient="a".repeat(64),prefix="alt://anon-mailbox-route/v1/";
function address(){
  const tag=new TextEncoder().encode(".onion checksum"),pub=new Uint8Array(32).fill(42);
  const data=new Uint8Array(tag.length+33);data.set(tag);data.set(pub,tag.length);data[data.length-1]=3;
  const checksum=sha3_256(data),bytes=new Uint8Array(35);bytes.set(pub);bytes.set(checksum.subarray(0,2),32);bytes[34]=3;
  const alphabet="abcdefghijklmnopqrstuvwxyz234567";let buffer=0,bits=0,out="";
  for(const byte of bytes){buffer=(buffer<<8)|byte;bits+=8;while(bits>=5){bits-=5;out+=alphabet[(buffer>>>bits)&31];buffer&=(1<<bits)-1;}}
  return out+".onion";
}
async function fixture(){
  const root=await keypair(),writer=await keypair(),signer=await keypair();
  const own=await device(signer.x,"Тест");
  const row:Roster={v:1,profile:"anon",root:root.x,writer:writer.x,revision:1,prev:null,kind:"create",name:"Тест",callsign:"След",devices:[own]};
  const card=await signedCard([],row,root);
  const token=await makeAnonymousMailboxRoute(card,own.id,recipient,address(),1,now,now+3600,p=>sign(ANONYMOUS_MAILBOX_ROUTE_TYPE,p,signer));
  return {card,token};
}
function alternatePadding(part:string){
  const alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_",idx=alphabet.indexOf(part.at(-1)!);
  expect(idx%16).toBe(0);
  const changed=part.slice(0,-1)+alphabet[idx+1];
  expect(base64url.decode(changed)).toEqual(base64url.decode(part));return changed;
}
describe("Независимый аудит лукового маршрута",()=>{
  it("не допускает переупаковку той же подписи в другой идентификатор маршрута",async()=>{
    const {card,token}=await fixture(),wrapper=unpack(prefix,token) as {card:string;signature:string};
    const alternate=envelope(prefix,{signature:wrapper.signature,card:wrapper.card});
    expect(alternate).not.toBe(token);
    await expect(inspectAnonymousMailboxRoute(alternate,recipient,card,now)).rejects.toThrow();
    let body=JSON.stringify(wrapper);
    while(new TextEncoder().encode(body).length%3!==1)body+=" ";
    const payload=base64url.encode(new TextEncoder().encode(body));
    await expect(inspectAnonymousMailboxRoute(prefix+alternatePadding(payload),recipient,card,now)).rejects.toThrow();
    const parts=wrapper.signature.split(".");parts[2]=alternatePadding(parts[2]);
    await expect(inspectAnonymousMailboxRoute(envelope(prefix,{...wrapper,signature:parts.join(".")}),recipient,card,now)).rejects.toThrow();
  },30000);
  it("не принимает адрес другого получателя и неверное время",async()=>{
    const {card,token}=await fixture();
    await expect(inspectAnonymousMailboxRoute(token,"b".repeat(64),card,now)).rejects.toThrow();
    await expect(inspectAnonymousMailboxRoute(token,recipient,card,now+3600)).rejects.toThrow();
    await expect(inspectAnonymousMailboxRoute(token,recipient,card,-1)).rejects.toThrow();
  },30000);
});
