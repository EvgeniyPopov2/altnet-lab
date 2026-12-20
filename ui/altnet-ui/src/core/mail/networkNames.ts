import {base64url} from "jose";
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
type Checkpoint={height:number;base:string;head:string;keys:string[];snapshot:string;proof:Change[]};
type Origin={height:number;head:string};
export type NetworkBook=Root&{records:RecordProof[];trail?:Change[];checkpoints?:Checkpoint[];origin?:Origin};
const interval=12;
export const verifiedChanges=(net:NetworkBook)=>(net.checkpoints?.length??0)*interval+(net.trail?.length??0);
const invalid="Не удалось проверить подписи общего реестра.";
const scope="altnet-name-witness-v2+jws";
const label=(name:string)=>digest("altnet-mail-name-v2/"+name);

type Block={size:number;data:string};
type Archive={format:"registry-deflate-1"|"registry-deflate-2";root:string;height:number;count:number;origin?:Origin;
  pages:Block[];tail:Block|null;receipts:Block[]};
const limit=65536;
const group=6;

async function compress(value:unknown):Promise<Block>{
  const bytes=new TextEncoder().encode(JSON.stringify(value));
  requireValue(bytes.length<=limit,invalid);
  const stream=new Blob([bytes]).stream().pipeThrough(new CompressionStream("deflate"));
  const packed=new Uint8Array(await new Response(stream).arrayBuffer());
  return {size:bytes.length,data:base64url.encode(packed)};
}

async function unpack(block:Block){
  fields(block,["size","data"]);
  const {size,data}=block;
  requireValue(Number.isInteger(size)&&size>0&&size<=limit&&typeof data==="string"&&
    data.length<=Math.ceil((limit+64)*4/3)&&/^[A-Za-z0-9_-]+$/.test(data),invalid);
  const packed=new Uint8Array(base64url.decode(data));
  requireValue(base64url.encode(packed)===data,invalid);
  const reader=new Blob([packed]).stream().pipeThrough(new DecompressionStream("deflate")).getReader();
  const bytes=new Uint8Array(size);
  let offset=0;
  try{
    for(;;){
      const part=await reader.read();
      if(part.done)break;
      requireValue(offset+part.value.length<=size,invalid);
      bytes.set(part.value,offset);
      offset+=part.value.length;
    }
  }finally{await reader.cancel();}
  requireValue(offset===size,invalid);
  const raw=new TextDecoder("utf-8",{fatal:true}).decode(bytes);
  const value=JSON.parse(raw);
  requireValue(JSON.stringify(value)===raw,invalid);
  return value;
}

// Внутри зашифрованного ящика у доказательств свой поток без писем и ключей.
// Старые страницы, уже проверенные в установленном выпуске, не дублируем.
function prefix(origin:Origin|undefined,installed:Checkpoint[]){
  if(origin===undefined)return 0;
  fields(origin,["height","head"]);
  const n=origin.height/interval;
  requireValue(Number.isSafeInteger(origin.height)&&Number.isInteger(n)&&n>0&&n<=installed.length&&
    installed[n-1].head===origin.head&&installed[n-1].height===origin.height,invalid);
  return n;
}

export async function packNetwork(net:NetworkBook):Promise<Archive>{
  const pages:Block[]=[],receipts:Block[]=[];
  const history=net.checkpoints??[];
  for(const page of history.slice(prefix(net.origin,history)))pages.push(await compress(page));
  for(let i=0;i<net.records.length;i+=group)receipts.push(await compress(net.records.slice(i,i+group)));
  return {format:net.origin?"registry-deflate-2":"registry-deflate-1",...(net.origin?{origin:net.origin}:{}),
    root:net.root,height:verifiedChanges(net),count:net.records.length,
    pages,tail:net.trail?.length?await compress(net.trail):null,receipts};
}

async function expand(anchor:Root,archive:Archive,installed:Checkpoint[]):Promise<NetworkBook>{
  const delta=archive.format==="registry-deflate-2";
  fields(archive,["format","root","height","count","pages","tail","receipts",...(delta?["origin"]:[])]);
  const skip=prefix(archive.origin,installed);
  const {root,format,count,pages,receipts,tail,height}=archive;
  requireValue((format==="registry-deflate-1"||delta&&skip>0)&&root===anchor.root&&Number.isInteger(count)&&count>=0&&count<=256&&
    Array.isArray(pages)&&Array.isArray(receipts)&&receipts.length===Math.ceil(count/group),invalid);
  const records:RecordProof[]=[],checkpoints=installed.slice(0,skip);
  for(const page of pages)checkpoints.push(await unpack(page));
  for(const block of receipts){
    const part=await unpack(block);
    requireValue(Array.isArray(part)&&part.length===Math.min(group,count-records.length),invalid);
    records.push(...part);
  }
  const trail=tail===null?[]:await unpack(tail);
  requireValue(Array.isArray(trail)&&height===checkpoints.length*interval+trail.length,invalid);
  return {...anchor,records,checkpoints,trail};
}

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
async function compositions(net:Root,trail:Change[],pages:Checkpoint[]=[]){
  requireValue(Array.isArray(pages)&&Array.isArray(trail)&&trail.length<=interval&&
    (!(trail.length||pages.length)||net.period),invalid);
  // Старая сборка могла сохранить двенадцатый переход без заголовка.
  requireValue(!pages.length||trail.length<interval,invalid);
  const versions=new Map([[net.root,net.keys]]);
  const known=new Set(net.keys);
  let keys=net.keys, parent=net.root;
  async function advance(entry:Change){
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
  for(const page of pages){
    fields(page,["height","base","head","snapshot","keys","proof"]);
    requireValue(page.base===parent&&page.height===versions.size-1+interval&&
      Array.isArray(page.proof)&&page.proof.length===interval,invalid);
    for(const entry of page.proof){
      requireValue(entry?.row,invalid);
      await advance(entry);
    }
    // Ключи определяются подписями старого состава. Заголовок лишь сверяем.
    requireValue(page.head===parent&&page.snapshot===page.proof[interval-1].snapshot&&
      Array.isArray(page.keys)&&page.keys.length===keys.length&&page.keys.every((k,i)=>keys[i]===k),invalid);
  }
  for(const entry of trail)await advance(entry);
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
export async function loadNetwork(profile:Profile,stored?:NetworkBook|Archive){
  const api=workspaceRecords();
  const response=api?.globalNames?(await api.batch("name-registry",[{op:"status",key:profile}]))[0]:null;
  if(response===null&&!stored)return;
  requireValue(response,"Общий реестр отсутствует в этой сборке. Проверьте обновление.");
  requireValue(typeof response==="object",invalid);
  const {checkpoints:installed=[],...config}=response as Root&{checkpoints?:Checkpoint[]};
  const anchor=await inspectRoot(config);
  const source=await compositions(anchor,[],installed);
  const last=installed.at(-1);
  const origin=last?{height:last.height,head:last.head}:undefined;
  let compressed=false;
  if(stored&&"format" in stored){
    stored=await expand(anchor,stored,installed);
    compressed=true;
  }
  const records:RecordProof[]=[];
  let trail=stored?.trail??[];
  let checkpoints=stored?.checkpoints??[];
  let versions=await compositions(anchor,trail,checkpoints);
  // Сопоставляем решения, даже если локальная запись и выпуск получили
  // разные допустимые пятёрки подписей. Отставший кеш можно дополнить.
  const common=versions.size<=source.size?versions:source;
  for(const id of common.keys())requireValue(versions.has(id)&&source.has(id),invalid);
  if(last&&source.size>=versions.size){
    versions=source;
    checkpoints=installed;
    trail=[];
  }
  if(stored!==undefined){
    requireValue(stored.root===anchor.root&&Array.isArray(stored.records)&&stored.records.length<=256,invalid);
    for(const entry of stored.records){
      const checked=await checkRecord(anchor,entry.name,entry.votes,versions);
      // В прежнем кеше владелец был подсказкой. Восстанавливаем его из подписей.
      if(compressed)requireValue(checked.owner===entry.owner,invalid);
      requireValue(!records.some(r=>r.name===checked.name||r.owner===checked.owner),invalid);
      records.push(checked);
    }
  }
  return {...anchor,records,...(trail.length?{trail}:{}),...(checkpoints.length?{checkpoints}:{}),...(origin?{origin}:{})};
}

// Свежие подписи действующего состава нужны отдельно от бессрочного
// свидетельства имени. Старый ответ не подходит даже для того же владельца.
export async function confirmMailWriter(profile:Profile,net:NetworkBook,name:string,owner:string,
                                         check:()=>void,service:Pick<typeof accountService,"mailControl">,code?:string){
  check();
  const api=workspaceRecords();
  requireValue(api?.globalNames&&net.period&&validMailName(name)&&
    net.records.some(r=>r.name===name&&r.owner===owner),"Сначала проверьте владельца имени в реестре.");
  const versions=await compositions(net,net.trail??[],net.checkpoints);
  const [view,keys]=Array.from(versions.entries()).at(-1)!;
  const nonce=await digest(base64url.encode(crypto.getRandomValues(new Uint8Array(32))));
  const {request:control,writer,restored}=await service.mailControl(profile,net.root,name,owner,nonce,code);
  const skip=prefix(net.origin,net.checkpoints??[]);
  const start=performance.now();
  check();
  const [reply]=await api.batch("name-registry",[{op:"registry",key:profile,value:{
    root:net.root,name,ticket:null,trail:net.trail??[],checkpoints:net.checkpoints?.slice(skip)??[],
    ...(net.origin?{origin:net.origin}:{}),control,
  }}]);
  check();
  fields(reply,["controls"]);
  requireValue(Array.isArray(reply.controls)&&reply.controls.length===5&&performance.now()-start<104000,
    "Нет пяти свежих подтверждений. Обновите сведения об имени и повторите проверку.");
  const mark=await label(name),seen=new Set<string>();
  let head:string|undefined,active:string|undefined;
  for(const token of reply.controls){
    requireValue(typeof token==="string"&&token.length<1600,invalid);
    const {witness}=readUnverified(token) as {witness:string};
    requireValue(keys.includes(witness)&&!seen.has(witness),invalid);
    const v=await verify("altnet-mail-control-v1+jws",token,witness);
    fields(v,["net","name","owner","nonce","witness","writer","head"]);
    requireValue(v.net===view&&v.name===mark&&v.owner===owner&&v.nonce===nonce&&v.witness===witness&&
      typeof v.head==="string"&&typeof v.writer==="string"&&
      (head===undefined||head===v.head&&active===v.writer),invalid);
    if(v.writer){binaryString(v.writer,32);requireValue(validId(v.head),invalid);}
    else requireValue(v.head==="",invalid);
    head=v.head;active=v.writer;seen.add(witness);
  }
  if(code!==undefined)requireValue(head===await digest(JSON.stringify(control.chain)),invalid);
  requireValue(!active||active===writer,"Эта карточка заменена. Обновите её перед отправкой.");
  requireValue(active||!restored,"Завершите восстановление имени на этом устройстве.");
  const fresh=await service.mailControl(profile,net.root,name,owner,nonce);
  requireValue(fresh.writer===writer,"Карточка изменилась во время проверки.");
  check();
  return !!active;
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
      const skip=prefix(net.origin,net.checkpoints??[]);
      const cached=net.checkpoints?.length?{checkpoints:net.checkpoints.slice(skip),trail:net.trail??[],
        ...(net.origin?{origin:net.origin}:{})}:
        net.trail?.length&&net.trail.every(entry=>entry.row)?{trail:net.trail}:{};
      const [reply]=await api.batch("name-registry",[{op:"registry",key:profile,value:{root:net.root,name,ticket,...cached}}]);
      check();
      const moved=reply&&typeof reply==="object"&&Object.hasOwn(reply,"trail");
      const paged=moved&&Object.hasOwn(reply,"checkpoints");
      fields(reply,["state","votes","reached","reserves",...(moved?["trail"]:[]),...(paged?["checkpoints"]:[]),
        ...(net.origin?["origin"]:[])]);
      if(net.origin){
        fields(reply.origin,["height","head"]);
        requireValue(moved&&reply.origin.height===net.origin.height&&reply.origin.head===net.origin.head,invalid);
      }
      const trail=moved?reply.trail as Change[]:[];
      const extra=paged?reply.checkpoints as Checkpoint[]:[];
      requireValue(Array.isArray(extra),invalid);
      const checkpoints=skip?[...net.checkpoints!.slice(0,skip),...extra]:extra;
      const versions=await compositions(net,trail,checkpoints);
      const previous=await compositions(net,net.trail??[],net.checkpoints);
      const history=checkpoints.length?{checkpoints,trail}:trail.length?{trail}:{};
      requireValue([...previous.keys()].every(id=>versions.has(id)),"Проверяющий отстал от последней смены. Повторите позже.");
      if(paged||net.trail?.some(entry=>entry.row))requireValue(trail.every(entry=>entry.row),invalid);
      requireValue(checkpoints.length>=(net.checkpoints?.length??0),invalid);
      // Даже запрос свободного имени может быть последним контактом со старым составом.
      if(reply.state!=="confirmed"&&versions.size>1&&trail.every(entry=>entry.row)&&
         (versions.size>previous.size||checkpoints.length>(net.checkpoints?.length??0)||net.trail?.some(entry=>!entry.row))){
        await update(book=>{
          check();
          requireValue(book.network===net,invalid);
          return {...book,network:{...net,...history}};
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
        requireValue(active===net&&verifiedChanges(active)<=versions.size-1,invalid);
        return {...book,network:{...active,records,...history}};
      });
      return record.owner;
    }finally{pending=false;}
  }
  async function control(name:string,id:string,code?:string){
    const net=snapshot().network;
    requireValue(net&&!pending&&(!code||id===owner),"Сначала проверьте имя и дождитесь завершения запроса.");
    pending=true;
    try{
      return await confirmMailWriter(profile,net,name,id,()=>{
        check();
        requireValue(snapshot().network===net,invalid);
      },accountService,code);
    }finally{pending=false;}
  }
  return {request,control};
}
