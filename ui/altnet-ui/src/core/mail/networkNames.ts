import {binaryString,digest,fields,readUnverified,requireValue,verify} from "../identity/accountCrypto";
import {accountService,type Profile} from "../identity/accountService";
import {validMailName} from "../identity/mailClaim";
import {workspaceRecords} from "../nativeWorkspaceRecords";
import {validId} from "./letter";
import type {MailBook} from "./mailbox";

type Root={root:string;keys:string[];period?:number};
type RecordProof={name:string;owner:string;votes:string[]};
type Entry={key:string;tls:string;host:string;port:number;onion:string};
type Change={old:string;key:string;pin:string;snapshot:string;signatures:string[];row?:Entry};
export type NetworkBook=Root&{records:RecordProof[];trail?:Change[]};
const invalid="Не удалось проверить подписи общего реестра.";
const scope="altnet-name-witness-v2+jws";
const label=(name:string)=>digest("altnet-mail-name-v2/"+name);

export async function inspectRoot(config:Root){
  const rotation=config.period!==undefined;
  fields(config,rotation?["keys","root","period"]:["keys","root"]);
  requireValue(!rotation||config.period===60||config.period===86400,invalid);
  const size=rotation?8:6;
  requireValue(Array.isArray(config.keys)&&config.keys.length===size&&new Set(config.keys).size===size,invalid);
  config.keys.forEach(key=>binaryString(key,32));
  const keys=[...config.keys].sort();
  const root=await digest(JSON.stringify(rotation?["altnet-global-names-v3",config.period,keys]:["altnet-global-names-v2",keys]));
  requireValue(root===config.root,invalid);
  return rotation?{keys,root,period:config.period}:{keys,root};
}

// Старые записи содержат лишь отпечаток. Полная цепочка маршрутов хранится
// только в закрытой почте того профиля, который её получил.
async function compositions(net:Root,trail:Change[]){
  requireValue(Array.isArray(trail)&&trail.length<=12&&(!trail.length||net.period),invalid);
  const versions=new Map([[net.root,net.keys]]);
  const known=new Set(net.keys);
  let keys=net.keys, parent=net.root;
  for(const entry of trail){
    fields(entry,["old","key","pin","snapshot","signatures",...(Object.hasOwn(entry,"row")?["row"]:[])]);
    const {old,key,pin,snapshot,signatures}=entry;
    binaryString(key,32);
    if(Object.hasOwn(entry,"row")){
      const row=entry.row;
      fields(row,["key","tls","host","port","onion"]);
      requireValue(row.key===key&&typeof row.host==="string"&&/^2[0-9a-f]{2}:[0-9a-f:]+$/.test(row.host)&&
        typeof row.port==="number"&&Number.isInteger(row.port)&&row.port>=1024&&row.port<65535&&
        typeof row.onion==="string"&&/^[a-z2-7]{56}\.onion$/.test(row.onion)&&
        typeof row.tls==="string"&&/^[A-Za-z0-9_-]{1,1400}$/.test(row.tls),invalid);
      requireValue(await digest(JSON.stringify([key,row.tls,row.host,row.port,row.onion]))===pin,invalid);
    }
    requireValue(keys.includes(old)&&!known.has(key)&&validId(pin)&&validId(snapshot)&&
      Array.isArray(signatures)&&signatures.length===5,invalid);
    const change=await digest(JSON.stringify(["altnet-name-handover-v1",parent,old,key,pin,snapshot]));
    const seen=new Set<string>();
    for(const token of signatures){
      requireValue(typeof token==="string"&&token.length<1600,invalid);
      const {witness}=readUnverified(token) as {witness:string};
      requireValue(keys.includes(witness)&&!seen.has(witness),invalid);
      const v=await verify("altnet-name-handover-v1+jws",token,witness);
      fields(v,["witness","change"]);
      requireValue(v.witness===witness&&v.change===change,invalid);
      seen.add(witness);
    }
    keys=[...keys.filter(k=>k!==old),key].sort();
    known.add(key);
    parent=change;
    versions.set(parent,keys);
  }
  return versions;
}

export async function inspectProof(net:Root,name:string,votes:string[],trail:Change[]=[]):Promise<RecordProof>{
  return checkRecord(net,name,votes,await compositions(net,trail));
}

async function checkRecord(net:Root,name:string,votes:string[],versions:Map<string,string[]>):Promise<RecordProof>{
  requireValue(validMailName(name)&&Array.isArray(votes)&&votes.length===(net.period?5:4),invalid);
  const mark=await label(name);
  const seen=new Set<string>();
  let owner="",view="";
  for(const token of votes){
    requireValue(typeof token==="string"&&token.length<1600,invalid);
    const {witness,net:version}=readUnverified(token) as {witness:string;net:string};
    const keys=versions.get(version);
    requireValue(keys&&keys.includes(witness)&&!seen.has(witness)&&(!view||view===version),invalid);
    view=version;
    const v=await verify(net.period?"altnet-name-witness-v3+jws":scope,token,witness);
    fields(v,["net","witness","name","owner","until","seq",...(net.period?["epoch"]:[])]);
    if(net.period)requireValue(typeof v.epoch==="number"&&Number.isSafeInteger(v.epoch)&&
      v.epoch>=0&&keys[v.epoch%keys.length]!==witness,invalid);
    requireValue(v.net===view&&v.witness===witness&&v.name===mark&&v.until===0&&
      typeof v.seq==="number"&&Number.isSafeInteger(v.seq)&&v.seq>0&&typeof v.owner==="string"&&
      validId(v.owner)&&(!owner||v.owner===owner),invalid);
    seen.add(witness);
    owner=v.owner;
  }
  return {name,owner,votes:[...votes]};
}

// Сетевой ответ не может выбрать состав. Нужен корень установленной сборки.
export async function loadNetwork(profile:Profile,stored?:NetworkBook){
  const api=workspaceRecords();
  const response=api?.globalNames?(await api.batch("name-registry",[{op:"status",key:profile}]))[0]:null;
  if(response===null&&!stored)return;
  requireValue(response,"Общий реестр отсутствует в этой сборке. Проверьте обновление.");
  const anchor=await inspectRoot(response as Root);
  const records:RecordProof[]=[];
  const trail=stored?.trail??[];
  const versions=await compositions(anchor,trail);
  if(stored!==undefined){
    requireValue(stored.root===anchor.root&&Array.isArray(stored.records)&&stored.records.length<=256,invalid);
    for(const entry of stored.records){
      const checked=await checkRecord(anchor,entry.name,entry.votes,versions);
      requireValue(!records.some(r=>r.name===checked.name||r.owner===checked.owner),invalid);
      records.push(checked);
    }
  }
  return {...anchor,records,...(trail.length?{trail}:{})};
}

export function networkNames(profile:Profile,owner:string,check:()=>void,snapshot:()=>MailBook,
                             update:(edit:(b:MailBook)=>MailBook)=>Promise<void>){
  let pending=false;
  async function request(name:string,register:boolean){
    check();
    const api=workspaceRecords(),net=snapshot().network;
    requireValue(api?.globalNames&&net&&validMailName(name)&&!pending,"Проверьте имя и дождитесь завершения запроса.");
    if(register){
      requireValue(accountService.getSnapshot().profiles?.[profile].primary,"Нужно основное устройство.");
      requireValue(!net.records.some(r=>r.owner===owner&&r.name!==name),"У профиля уже есть имя.");
      requireValue(!snapshot().pins.some(p=>p.name===name),"Это имя закреплено за другим ключом.");
    }
    pending=true;
    try{
      const ticket=register?await accountService.claimNetworkName(profile,net.root,name,!!net.period):null;
      check();
      const cached=net.trail?.length&&net.trail.every(entry=>entry.row)?{trail:net.trail}:{};
      const [reply]=await api.batch("name-registry",[{op:"registry",key:profile,value:{root:net.root,name,ticket,...cached}}]);
      check();
      const moved=reply&&typeof reply==="object"&&Object.hasOwn(reply,"trail");
      fields(reply,["state","votes","reached","reserves",...(moved?["trail"]:[])]);
      const trail=moved?reply.trail as Change[]:[];
      const versions=await compositions(net,trail);
      const previous=await compositions(net,net.trail??[]);
      requireValue([...previous.keys()].every(id=>versions.has(id)),"Проверяющий отстал от последней смены. Повторите позже.");
      if(net.trail?.some(entry=>entry.row))requireValue(trail.every(entry=>entry.row),invalid);
      // Даже запрос свободного имени может быть последним контактом со старым составом.
      if(reply.state!=="confirmed"&&trail.length&&trail.every(entry=>entry.row)&&
         (trail.length>previous.size-1||!net.trail?.every(entry=>entry.row))){
        await update(book=>{
          check();
          requireValue(book.network===net,invalid);
          return {...book,network:{...net,trail}};
        });
      }
      if(reply.state==="denied")throw Error(net.period?"Проверяющие временно ограничили выдачу допусков. Повторите попытку позже.":"Для регистрации нужен допуск четырёх проверяющих.");
      if(reply.state==="used")throw Error("У профиля уже есть зарегистрированное имя.");
      if(reply.state!=="confirmed")throw Error("Подписей пока недостаточно. Повторите проверку позже. Имя может быть занято.");
      const record=await checkRecord(net,name,reply.votes as string[],versions);
      await update(book=>{
        check();
        const active=book.network;
        requireValue(active?.root===net.root,invalid);
        requireValue(!active.records.some(r=>(r.name===name)!==(r.owner===record.owner)),invalid);
        // Удаляется только кеш публичных доказательств, привязки и собственное имя сохраняются.
        const rest=active.records.filter(r=>r.name!==name);
        const records=[record,...rest.filter(r=>r.owner===owner),...rest.filter(r=>r.owner!==owner)].slice(0,256);
        requireValue((active.trail?.length??0)<=trail.length,invalid);
        return {...book,network:{...active,records,...(trail.length?{trail}:{})}};
      });
      return record.owner;
    }finally{pending=false;}
  }
  return {request};
}
