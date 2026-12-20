import {binaryString,digest,fields,readUnverified,requireValue,verify} from "../identity/accountCrypto";
import {accountService,type Profile} from "../identity/accountService";
import {validMailName} from "../identity/mailClaim";
import {workspaceRecords} from "../nativeWorkspaceRecords";
import {validId} from "./letter";
import type {MailBook} from "./mailbox";

type Root={root:string;keys:string[];period?:number};
type RecordProof={name:string;owner:string;votes:string[]};
export type NetworkBook=Root&{records:RecordProof[]};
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

export async function inspectProof(net:Root,name:string,votes:string[]):Promise<RecordProof>{
  requireValue(validMailName(name)&&Array.isArray(votes)&&votes.length===(net.period?5:4),invalid);
  const mark=await label(name);
  const seen=new Set<string>();
  let owner="";
  for(const token of votes){
    requireValue(typeof token==="string"&&token.length<1600,invalid);
    const {witness}=readUnverified(token) as {witness:string};
    requireValue(net.keys.includes(witness)&&!seen.has(witness),invalid);
    const v=await verify(net.period?"altnet-name-witness-v3+jws":scope,token,witness);
    fields(v,["net","witness","name","owner","until","seq",...(net.period?["epoch"]:[])]);
    if(net.period)requireValue(typeof v.epoch==="number"&&Number.isSafeInteger(v.epoch)&&
      v.epoch>=0&&net.keys[v.epoch%net.keys.length]!==witness,invalid);
    requireValue(v.net===net.root&&v.witness===witness&&v.name===mark&&v.until===0&&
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
  if(stored!==undefined){
    requireValue(stored.root===anchor.root&&Array.isArray(stored.records)&&stored.records.length<=256,invalid);
    for(const entry of stored.records){
      const checked=await inspectProof(anchor,entry.name,entry.votes);
      requireValue(!records.some(r=>r.name===checked.name||r.owner===checked.owner),invalid);
      records.push(checked);
    }
  }
  return {...anchor,records};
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
      const [reply]=await api.batch("name-registry",[{op:"registry",key:profile,value:{root:net.root,name,ticket}}]);
      check();
      fields(reply,["state","votes","reached","reserves"]);
      if(reply.state==="denied")throw Error(net.period?"Проверяющие временно ограничили выдачу допусков. Повторите попытку позже.":"Для регистрации нужен допуск четырёх проверяющих.");
      if(reply.state==="used")throw Error("У профиля уже есть зарегистрированное имя.");
      if(reply.state!=="confirmed")throw Error("Подписей пока недостаточно. Повторите проверку позже. Имя может быть занято.");
      const record=await inspectProof(net,name,reply.votes as string[]);
      await update(book=>{
        check();
        const active=book.network;
        requireValue(active?.root===net.root,invalid);
        requireValue(!active.records.some(r=>(r.name===name)!==(r.owner===record.owner)),invalid);
        // Удаляется только кеш публичных доказательств, привязки и собственное имя сохраняются.
        const rest=active.records.filter(r=>r.name!==name);
        const records=[record,...rest.filter(r=>r.owner===owner),...rest.filter(r=>r.owner!==owner)].slice(0,256);
        return {...book,network:{...active,records}};
      });
      return record.owner;
    }finally{pending=false;}
  }
  return {request};
}
