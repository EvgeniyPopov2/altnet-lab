import {base64url} from "jose";
import {binaryString,digest,envelope,fields,fingerprint,keypair,lockOf,open,passwordLock,random,
  readUnverified,requireValue,seal,sign,unpack,verify,type SecretKey} from "./accountCrypto";
import type {Profile} from "./accountRoster";

export type RecoveryMode="own"|"contacts";
export type Helper={id:string;device:string};
export type Destination=Helper&{key:string};
type Spec={profile:Profile;owner:string;writer:string;plan:string;created:number;mode:RecoveryMode};
type Deposit={backup:string;wrapper:string;part:string;certificate:string};
type Grant=Spec&{holder:string;device:string;index:number;backupHash:string;wrapperHash:string;partHash:string};
type Exchange=(secret:SecretKey,other:string,label:string)=>Promise<Uint8Array>;
const SHARE="altnet-recovery-deposit-v1+jwe",REPLY="altnet-recovery-answer-v1+jwe";
const GRANT="altnet-recovery-grant-v1+jws",CONSENT="altnet-recovery-consent-v1+jws";
const PASS="altnet-recovery-phrase-v1+jwe",WRAP="altnet-recovery-wrap-v1+jwe",PENDING="altnet-recovery-pending-v1+jwe";
const REQUEST="alt-rescue-v1.",MINUTE=60000,TTL=30*MINUTE;
const invalid="Пакет восстановления повреждён или относится к другому запросу.";
const hash=(v:unknown):v is string=>typeof v==="string"&&/^[a-f0-9]{64}$/.test(v);
function policy(profile:Profile,mode:RecoveryMode){
  requireValue((profile==="fast"||profile==="anon")&&(mode==="own"||mode==="contacts"),invalid);
}
function phraseCheck(value:string){
  requireValue(typeof value==="string"&&value.trim()===value&&value.length>=20&&value.length<=256&&
    new Set(value.split(/\s+/)).size>=4&&!/[\p{Cc}\p{Cf}]/u.test(value),
    "Нужны минимум четыре разных слова и 20 знаков. Выберите длинную фразу, которую не используете для входа.");
}
async function sendTo(derive:Exchange,kind:string,key:string,data:unknown){
  const sender=await keypair();
  const k=await derive(sender,key,kind);
  try{return sender.x+"."+await seal(kind,JSON.stringify(data),k);}
  finally{k.fill(0);}
}
async function receive(derive:Exchange,kind:string,key:SecretKey,raw:string){
  requireValue(typeof raw==="string"&&raw.length<=6*1024*1024&&raw[43]===".",invalid);
  const x=raw.slice(0,43);
  binaryString(x,32);
  const k=await derive(key,x,kind);
  try{return JSON.parse(await open(kind,raw.slice(44),k)) as unknown;}
  finally{k.fill(0);}
}

export async function provision(derive:Exchange,profile:Profile,mode:RecoveryMode,owner:string,writer:SecretKey,
  targets:Destination[],backup:string,code:string,phrase:string){
  policy(profile,mode);phraseCheck(phrase);
  const own=mode==="own";
  requireValue(targets.length===(own?1:3)&&targets.every(t=>hash(t.id)&&hash(t.device)&&(t.id===owner)===own)&&
    new Set(targets.map(t=>t.id)).size===targets.length&&new Set(targets.map(t=>t.device)).size===targets.length,
    "Выберите одно другое устройство или три разных проверенных контакта.");
  requireValue(backup.length<=1800000,"Копия слишком большая. Создайте комплект без адресной книги.");
  const spec:Spec={profile,mode,owner,writer:writer.x,plan:random(),created:Date.now()};
  const backupHash=await digest(backup),lock=await passwordLock(phrase);
  const layer=await seal(PASS,JSON.stringify({code,plan:spec.plan,backupHash}),lock.key,lock.salt);
  const secret=crypto.getRandomValues(new Uint8Array(32));
  let parts:Uint8Array[]=[];
  try{
    const wrapper=await seal(WRAP,layer,secret),wrapperHash=await digest(wrapper);
    parts=own?[secret]:await (await import("shamir-secret-sharing")).split(secret,3,2);
    const packets=[];
    for(const [index,t] of targets.entries()){
      requireValue(await fingerprint(t.key)===t.device);
      const part=base64url.encode(parts[index]);
      const grant:Grant={...spec,holder:t.id,device:t.device,index,backupHash,wrapperHash,partHash:await digest(part)};
      const certificate=await sign(GRANT,grant,writer);
      const packet=await sendTo(derive,SHARE,t.key,{backup,wrapper,part,certificate});
      packets.push({id:t.id,device:t.device,packet});
    }
    return packets;
  }finally{secret.fill(0);for(const p of parts)p.fill(0);}
}

async function checked(data:unknown){
  fields(data,["backup","wrapper","part","certificate"]);
  const {backup,wrapper,part,certificate}=data;
  requireValue(typeof backup==="string"&&backup.length<=1800000&&typeof wrapper==="string"&&wrapper.length<4096&&
    typeof certificate==="string"&&certificate.length<2600,invalid);
  const preview=readUnverified(certificate) as Grant;
  binaryString(preview.writer,32);
  const value=await verify(GRANT,certificate,preview.writer);
  fields(value,["owner","writer","profile","mode","created","plan","holder","device","index","backupHash","wrapperHash","partHash"]);
  const grant=value as Grant;
  policy(grant.profile,grant.mode);
  const own=grant.mode==="own";
  binaryString(grant.plan,32);
  binaryString(part,own?32:33);
  requireValue(hash(grant.owner)&&hash(grant.holder)&&hash(grant.device)&&own===(grant.holder===grant.owner)&&
    Number.isSafeInteger(grant.created)&&grant.created>0&&grant.created<=Date.now()+5*MINUTE&&
    Number.isInteger(grant.index)&&grant.index>=0&&grant.index<(own?1:3)&&
    grant.backupHash===await digest(backup)&&grant.wrapperHash===await digest(wrapper)&&grant.partHash===await digest(part),invalid);
  return {grant,deposit:{backup,wrapper,part,certificate} satisfies Deposit};
}

export async function unbox(derive:Exchange,profile:Profile,holder:string,key:SecretKey,packet:string){
  const item=await checked(await receive(derive,SHARE,key,packet));
  requireValue(item.grant.profile===profile&&item.grant.holder===holder&&item.grant.device===await fingerprint(key.x),invalid);
  return item;
}

async function challenge(request:string){
  requireValue(typeof request==="string"&&request.length<=1024,invalid);
  const body=unpack(REQUEST,request);
  fields(body,["mode","profile","key","nonce","expires"]);
  const {mode,profile,key,nonce,expires}=body;
  requireValue((mode==="own"||mode==="contacts")&&(profile==="anon"||profile==="fast"),invalid);
  binaryString(key,32);binaryString(nonce,32);
  requireValue(typeof expires==="number"&&Number.isSafeInteger(expires)&&expires>Date.now()&&expires<=Date.now()+TTL+MINUTE,
    "Срок запроса истёк или часы устройств расходятся. Создайте новый запрос.");
  const mark=await digest(request);
  return {mode,profile,key,expires,mark,check:mark.slice(0,32)};
}
export async function requestHelp(profile:Profile,mode:RecoveryMode,password:string){
  policy(profile,mode);
  const key=await keypair(),lock=await passwordLock(password),expires=Date.now()+TTL;
  const request=envelope(REQUEST,{mode,profile,key:key.x,nonce:random(),expires});
  const pending=await seal(PENDING,JSON.stringify({request,key}),lock.key,lock.salt);
  return {request,pending,expires,check:(await challenge(request)).check};
}
export async function approve(derive:Exchange,device:SecretKey,part:Awaited<ReturnType<typeof unbox>>,
  request:string,observed:string){
  const q=await challenge(request);
  requireValue(q.mode===part.grant.mode&&q.profile===part.grant.profile&&q.check===observed.replace(/[ -]/g,"").toLowerCase(),
    "Код сверки или способ восстановления не совпал. Не передавайте ответ.");
  const signature=await sign(CONSENT,{request:q.mark,certificate:await digest(part.deposit.certificate)},device);
  return sendTo(derive,REPLY,q.key,{deposit:part.deposit,signature,device:device.x});
}
export type FinishHelp={pending:string;password:string;phrase:string;responses:string[];expectedOwner:string};
export async function assemble(derive:Exchange,input:FinishHelp){
  const {pending,password,phrase,responses,expectedOwner}=input;
  phraseCheck(phrase);
  requireValue(hash(expectedOwner)&&pending.length<=4096,invalid);
  const lock=await lockOf(PENDING,pending,password);
  const {request,key}=JSON.parse(await open(PENDING,pending,lock.key,true));
  const q=await challenge(request);
  requireValue(q.key===key.x&&Array.isArray(responses)&&responses.length===(q.mode==="own"?1:2),
    "Для своего устройства нужен один ответ, для доверенных контактов нужны два.");
  const entries=[];
  for(const raw of responses){
    const value=await receive(derive,REPLY,key,raw);
    fields(value,["deposit","signature","device"]);
    const {grant,deposit}=await checked(value.deposit);
    binaryString(value.device,32);
    requireValue(grant.owner===expectedOwner&&grant.mode===q.mode&&grant.profile===q.profile&&
      grant.device===await fingerprint(value.device)&&typeof value.signature==="string"&&value.signature.length<1024,invalid);
    const proof=await verify(CONSENT,value.signature,value.device);
    fields(proof,["request","certificate"]);
    requireValue(proof.request===q.mark&&proof.certificate===await digest(deposit.certificate),invalid);
    entries.push({grant,deposit});
  }
  const {grant:g,deposit:d}=entries[0];
  if(entries.length===2){
    const b=entries[1].grant;
    requireValue(g.plan===b.plan&&g.writer===b.writer&&g.backupHash===b.backupHash&&g.wrapperHash===b.wrapperHash&&
      g.index!==b.index&&g.holder!==b.holder&&g.device!==b.device&&g.partHash!==b.partHash,
      "Нужны ответы двух разных контактов от одного комплекта.");
  }
  const parts=entries.map(e=>base64url.decode(e.deposit.part));
  let raw:Uint8Array|undefined;
  try{
    raw=parts.length===1?parts[0]:await (await import("shamir-secret-sharing")).combine(parts);
    const layer=await open(WRAP,d.wrapper,raw);
    const pass=await lockOf(PASS,layer,phrase);
    const result=JSON.parse(await open(PASS,layer,pass.key,true));
    fields(result,["code","plan","backupHash"]);
    requireValue(result.plan===g.plan&&result.backupHash===g.backupHash&&typeof result.code==="string"&&Date.now()<q.expires,invalid);
    return {backup:d.backup,recoveryCode:result.code,authority:{profile:g.profile,owner:g.owner,writer:g.writer}};
  }finally{raw?.fill(0);for(const p of parts)p.fill(0);}
}
