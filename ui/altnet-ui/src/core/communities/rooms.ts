import {reserveShow,dutyPreview,initialServer,serverSpam,canMirror,canRequest,checkPortal,checkRequest,checkServer,editServer,portalWrite,reconcileServer,rememberPost,serverEntry,serverView,visible,writes,
  type Portal,type Server,type ServerEdit,type ServerRequest} from "./server";
import {ackFor,archiveFields,checkArchive,checkCopies,checkSlice,checkStored,confirmCopy,
  type Archive,type Copy,type Stamp,type Slice,type Stored} from "./groupArchive";
import {checkBallot,checkCouncil,checkEndorsements,panelFor,propose,type Ballot,type Council,type Panel,type Release,type Endorsements} from "./council";
import {checkAuthority,checkRetired,transferFields,retired,canAct} from "./succession";
import {checkControl,checkDesk,checkGovernance,deskFor,govern,moderate,publication,receiveControl,reconcile,
  type Complaint,type Control,type Desk,type GovernanceEdit,type Office,type Receipt} from "./governance";
import {administer,checkManagement,checkRights,rights,record,moderation,checkTicket,lease,permitted,canConnect,
  type Admin,type Rights,type RecordLine,type Pause,type Pass,type Policy,type Ticket} from "./management";
import {checkGroup,checkForum,checkBook,changeForum,checkMove,visibleForum,writable,
  type Group,type Move,type Book,type Forum} from "./forum";
import {validateLocal,type Enrollment,type Watch} from "./alerts";
import {admitted,arrive,checkPulse,forViewer,tally,type Pulse,type Presence} from "./audience";
import {checkScreening,live,updateScreening,type CinemaEdit,type Screening} from "./cinema";
import {boundedText,fields,requireValue} from "../identity/accountCrypto";
import type {ContactPreview,ProfileView} from "../identity/accountService";
import {readAnnouncement} from "./directory";

export const roles={reader:"Читатель",writer:"Автор",moderator:"Модератор",removed:"Исключён"};
export type Role=keyof typeof roles;
const level={removed:0,reader:1,writer:2,moderator:3};
export type Channel={id:number;name:string;min:Exclude<Role,"removed">};
type Post={subject?:number;reportable?:true;restrictable?:true;sender?:string;self?:true;topic?:number;id:number;channel:number;author:string;text:string};
export type Peer={id:string;device:string};
type Grant=Peer&{office?:Office;activity?:number[];pause?:Pause;declined?:number;lastPulse?:number;role:Role;epoch:number;seen:number;chat?:number;mesh?:true};
export type Link=Peer&{limiter?:number;access?:Rights;epoch:number;chat:number;channels:number[]};
export type Content={group?:Group;forum?:Forum;channels:Channel[];posts:Post[]};
export type Board=Content&{portal?:Portal;stamp?:Stamp;part?:Slice;council?:Panel;release?:Release;authority?:string;offer?:string;desk?:Desk;receipts?:Receipt[];strict?:boolean;access?:Rights;expires?:number;declined?:number;cinema?:Screening;kind:"board";tag:string;seq:number;epoch:number;role:Role;chat?:number;links?:Link[]};
export type Proposal={rev?:number;kind:"proposal";tag:string;seq:number;epoch:number;channel:number;text:string;remove:number};
export type Entry={srv?:ServerRequest;control?:Control;policy?:number;topic?:number;move?:Move;id:number;channel:number;text:string};
export type Parcel={after:number;upto:number;token:string};
export type Batch={stored?:Stored;after?:number;relay?:{author:Peer;parcel:Parcel};claim?:string;quit?:true;pulse?:Pulse;kind:"chat";tag:string;epoch:number;seq:number;entries:Entry[]};
export type Stream=Peer&{unsent?:Entry[];receipted?:Stored;pulse?:Pulse;tag:string;epoch:number;host:boolean;cursor:number;pending:Entry[]};
// Квитанция относится к исходному номеру сообщения, а не к номеру конверта.
export type Mirror={receivedParcel?:number;parcel?:Parcel;kind:"mirror";end?:true;root:Peer;tag:string;epoch:number;target:number;seq:number;
  ack:number;entries:Entry[];boxes:string[];ask:number;after:number;answer:number;copies:string[];more:boolean};
export type Keeper=Peer&{filter?:{until:number;seen:number;times:{id:number;at:number}[]};parcels?:Parcel[];ackedParcel?:number;reportedParcel?:number;forwarded?:number;offeredParcel?:number;root:Peer;tag:string;epoch:number;target:number;cursor:number;seen:number;notified:boolean;
  ack:number;offered:number;reported:number;saved:Entry[];boxes:string[];ask:number;after:number;restored:number;
  wants:number;offset:number;answered:number};
export type Packet=Ballot|Ticket|Board|Proposal|Batch|Mirror;
export type Hosted=Content&{server?:Server;archive?:Archive;council?:Council;release?:Release;authority?:string;outgoing?:string;reports?:Complaint[];strict?:boolean;log?:RecordLine[];policy?:Policy;passes?:Pass[];book?:Book;cinema?:Screening;tag:string;seq:number;members:Grant[]};
export type Letter=Peer&{packet:Packet};
export type Store={copies?:Copy[];endorsements?:Endorsements;retired?:import("./succession").Retired[];watches?:Watch[];enroll?:Enrollment[];hosted:Hosted[];inbox:Letter[];sent:number;streams?:Stream[];keepers?:Keeper[]};
export type Edit=ServerEdit | CinemaEdit | Admin | GovernanceEdit
  | {op:"group";group:Group;create:boolean}
  | {op:"disband"}
  | {op:"forum";channel:number;move:Move}
  | {op:"rename";channel:number;name:string}
  | {op:"grant";peer:Peer;role:Role;chat?:boolean;mesh?:boolean}
  | {op:"channel";name:string;min:Channel["min"]}
  | {op:"drop";channel:number}
  | {op:"post";channel:number;text:string;topic?:number}
  | {op:"erase";id:number}
  | {op:"review";peer:Peer;seq:number;allow:boolean};

export function samePeer(a:Peer,b:Peer){return a.id===b.id&&a.device===b.device;}
export function emptyRooms():Store{return {hosted:[],inbox:[],sent:0};}
export function hosted(store:Store,tag:string):Hosted{
  return store.hosted.find(h=>h.tag===tag)??{tag,seq:1,channels:[{id:1,name:"Общий",min:"reader"}],posts:[],members:[]};
}
export function active(person:{id:string;devices:{id:string;revoked?:boolean}[]}|undefined,peer:Peer){
  return person?.id===peer.id&&person.devices.some(d=>d.id===peer.device&&!d.revoked);
}
export function hasRoom(person:Pick<ContactPreview,"showcase">,tag:string){
  return person.showcase?.items.filter(item=>readAnnouncement(item)?.tag===tag).length===1;
}
const number=(n:unknown)=>typeof n==="number"&&Number.isSafeInteger(n)&&n>0;
const tagId=(s:unknown)=>typeof s==="string"&&/^c[a-f0-9]{15}$/.test(s);
const validRole=(r:unknown):r is Role=>typeof r==="string"&&Object.hasOwn(roles,r);
const validId=(s:unknown)=>typeof s==="string"&&/^[a-f0-9]{64}$/.test(s);
export function canRead(role:Role,c:Channel){return level[role]>=level[c.min];}
const counter=(n:unknown)=>n===0||number(n);
function checkPeer(p:Peer){
  fields(p,["id","device"]);requireValue(validId(p.id)&&validId(p.device));
}
function checkBoxes(boxes:string[],limit:number){
  requireValue(Array.isArray(boxes)&&boxes.length<=limit&&boxes.every(b=>typeof b==="string"&&
    b.length<=5000&&/^[A-Za-z0-9._-]+$/.test(b)));
}
function extra(p:object,...keys:string[]){return keys.filter(k=>Object.hasOwn(p,k));}
function checkContent(content:Content&{seq:number},role:Role,local=false){
  if("group" in content){requireValue(content.group);checkGroup(content.group);}
  if("forum" in content){requireValue(content.forum);checkForum(content.forum,content.channels,content.seq);}
  const {channels,posts}=content;
  requireValue(Array.isArray(channels)&&channels.length<=12&&Array.isArray(posts)&&posts.length<=(local?4096:64));
  const channelIds=new Set<number>(),ids=new Set<number>();
  for(const c of channels){
    fields(c,["id","name","min"]);
    requireValue(number(c.id)&&!channelIds.has(c.id)&&validRole(c.min)&&level[c.min]>0&&canRead(role,c));
    boundedText(c.name,40,"Канал");channelIds.add(c.id);
  }
  for(const post of posts){
    fields(post,["id","channel","author","text",...extra(post,"topic","self"),...(local?extra(post,"sender"):extra(post,"subject","reportable","restrictable"))]);
    if("subject" in post)requireValue((content.group||("portal" in content&&(content as Board).portal?.duty))&&number(post.subject));
    if("reportable" in post)requireValue(content.group&&post.reportable===true&&!post.self);
    if("restrictable" in post)requireValue(post.reportable&&post.restrictable===true&&role==="moderator");
    if("sender" in post)requireValue(validId(post.sender));
    if("self" in post)requireValue(post.self===true);
    if("topic" in post)requireValue(number(post.topic)&&content.forum?.topics.some(t=>t.id===post.topic&&t.channel===post.channel));
    requireValue(number(post.id)&&!ids.has(post.id)&&channelIds.has(post.channel));
    boundedText(post.author,32,"Позывной");boundedText(post.text,800,"Сообщение");ids.add(post.id);
  }
  requireValue(local||new TextEncoder().encode(JSON.stringify({channels,posts,forum:content.forum,group:content.group})).length<=20500,
    "Лента заполнена. Уберите старые сообщения перед публикацией.");
}
function checkParcel(p:Parcel){
  fields(p,["after","upto","token"]);
  requireValue(counter(p.after)&&p.after<p.upto);
  requireValue(number(p.upto)&&typeof p.token==="string"&&p.token.startsWith("alt://community/v1/")&&p.token.length<=10400);
}
export function parsePacket(value:unknown):Packet{
  const p=value as Packet;
  requireValue(tagId(p.tag)&&number(p.seq)&&number(p.epoch));
  if(p.kind==="ballot"){checkBallot(p);return p;}
  if(p.kind==="ticket"){checkTicket(p);return p;}
  if(p.kind==="board"){
    fields(p,["kind","tag","seq","epoch","role","channels","posts",...extra(p,"portal","stamp","part","council","release","authority","offer","group","forum","declined","access","expires","strict","desk","receipts"),...("chat" in p?["chat"]:[]),...("links" in p?["links"]:[]),...("cinema" in p?["cinema"]:[])]);
    if("chat" in p)requireValue((p.chat===0||number(p.chat))&&p.role!=="removed");
    requireValue(validRole(p.role)&&p.epoch<=p.seq);
    if("access" in p||"expires" in p){
      requireValue(p.group&&p.access&&p.role!=="removed"&&number(p.expires)&&p.expires===p.seq+lease);
      checkRights(p.access,p.seq,p.role);
    }
    if("declined" in p)requireValue(number(p.declined)&&p.chat!==undefined&&p.declined!<=p.chat);
    if(p.role==="removed")requireValue(!p.forum&&!p.posts.length&&!p.channels.length&&!p.links);
    if("group" in p)requireValue(p.chat!==undefined||p.role==="removed");
    checkContent(p,p.role);checkDesk(p);checkAuthority(p);checkCouncil(p);checkSlice(p);checkPortal(p);
    if("cinema" in p){requireValue(p.chat!==undefined&&p.role!=="removed"&&p.cinema);checkScreening(p.cinema,p.channels,p.seq);}
    if("links" in p){
      requireValue(p.chat!==undefined&&level[p.role]>=level.writer&&Array.isArray(p.links)&&p.links.length<=8);
      const ids=new Set<string>();
      for(const l of p.links){
        fields(l,["id","device","epoch","chat","channels",...extra(l,"access","limiter")]);
        if("limiter" in l)requireValue(!!p.group&&number(l.limiter)&&l.limiter!<=p.seq);
        requireValue(!!p.access===!!l.access);
        if(l.access)checkRights(l.access,p.seq);
        requireValue(validId(l.id)&&validId(l.device)&&!ids.has(l.id)&&number(l.epoch)&&l.epoch<=p.seq&&
          l.epoch!==p.epoch&&counter(l.chat)&&Array.isArray(l.channels)&&l.channels.length>0&&
          l.channels.length<=12&&new Set(l.channels).size===l.channels.length&&l.channels.every(id=>p.channels.some(c=>c.id===id)));
        ids.add(l.id);
      }
    }
  }else if(p.kind==="mirror"){
    fields(p,["kind","root","tag","epoch","target","seq","ack","entries","boxes","ask","after","answer","copies","more",...extra(p,"parcel","receivedParcel"),...("end" in p?["end"]:[])]);
    if("receivedParcel" in p)requireValue(counter(p.receivedParcel));
    if("parcel" in p){requireValue(p.parcel&&!p.end);checkParcel(p.parcel);}
    if("end" in p)requireValue(p.end===true&&!p.entries.length&&!p.copies.length&&!p.ask&&!p.answer);
    checkPeer(p.root);checkEntries(p.entries);requireValue(p.entries.every(shareable));checkBoxes(p.boxes,8);checkBoxes(p.copies,8);
    requireValue(number(p.target)&&[p.ack,p.ask,p.after,p.answer].every(counter)&&typeof p.more==="boolean"&&
      p.entries.length===p.boxes.length&&(!p.entries.length||p.entries.at(-1)!.id<=p.seq)&&
      (!!p.answer||!p.copies.length)&&(!p.more||p.copies.length>0)&&(!p.after||!!p.ask)&&
      new TextEncoder().encode(JSON.stringify(p)).length<=21000);
  }else if(p.kind==="chat"){
    fields(p,["kind","tag","epoch","seq","entries",...extra(p,"stored","quit","claim","relay","after"),...("pulse" in p?["pulse"]:[])]);
    if("stored" in p){
      requireValue(p.stored&&!p.entries.length&&!p.relay&&!p.quit&&!p.pulse&&!p.claim&&!("after" in p));
      checkStored(p.stored);
    }
    if("after" in p)requireValue(counter(p.after)&&!p.relay&&!p.claim&&!p.quit&&!p.pulse&&p.entries[0]?.id>p.after!);
    if("relay" in p){
      requireValue(p.relay&&!p.entries.length&&!p.quit&&!p.claim&&!p.pulse);
      fields(p.relay,["author","parcel"]);checkPeer(p.relay.author);checkParcel(p.relay.parcel);
    }
    if("claim" in p)requireValue(typeof p.claim==="string"&&p.claim.length<=4800&&p.claim.startsWith("alt://community/v1/")&&!p.quit&&!p.pulse&&!p.entries.length);
    if("quit" in p)requireValue(p.quit===true&&!p.pulse&&!p.entries.length);
    if("pulse" in p){requireValue(p.pulse);checkPulse(p.pulse);requireValue(p.pulse.seq<=p.seq);}
    checkEntries(p.entries);
    requireValue(!p.entries.length||p.entries.at(-1)!.id<=p.seq);
  }else{
    fields(p,["kind","tag","seq","epoch","channel","remove","text",...extra(p,"rev")]);
    if("rev" in p)requireValue(number(p.rev));
    requireValue(p.kind==="proposal"&&number(p.channel)&&(p.remove===0||number(p.remove)));
    if(p.remove)requireValue(p.text==="");else boundedText(p.text,800,"Сообщение");
  }
  return p;
}
export function checkedStore(store:Store):Store{
  fields(store,["hosted","inbox","sent",...extra(store,"copies","endorsements","retired","enroll","watches"),...("streams" in store?["streams"]:[]),...("keepers" in store?["keepers"]:[])]);
  checkCopies(store.copies);checkRetired(store);checkEndorsements(store.endorsements);
  validateLocal(store.watches??[],store.enroll??[]);
  if("streams" in store){
    requireValue(Array.isArray(store.streams)&&store.streams.length<=512);
    const ids=new Set<string>();
    for(const s of store.streams){
      fields(s,["id","device","epoch","tag","host","cursor","pending",...extra(s,"receipted","unsent"),...("pulse" in s?["pulse"]:[])]);
      if("receipted" in s){requireValue(!s.host&&s.receipted);checkStored(s.receipted);}
      if("pulse" in s){requireValue(s.pulse);checkPulse(s.pulse);requireValue(!s.host);}
      const key=[s.id,s.device,s.tag,s.host].join(":");
      requireValue(validId(s.id)&&validId(s.device)&&tagId(s.tag)&&typeof s.host==="boolean"&&
        number(s.epoch)&&number(s.cursor)&&!ids.has(key));
      checkEntries(s.pending,128);
      if("unsent" in s){
        requireValue(!s.host&&s.unsent);
        checkEntries(s.unsent,128);
        requireValue(s.unsent.length+s.pending.length<=128);
      }
      requireValue(!s.host||!s.pending.length);
      ids.add(key);
    }
  }
  requireValue(Array.isArray(store.hosted)&&store.hosted.length<=32&&Array.isArray(store.inbox)&&store.inbox.length<=256&&
    (store.sent===0||number(store.sent)));
  const tags=new Set<string>(),keys=new Set<string>();
  for(const h of store.hosted){
    fields(h,["tag","seq","members","channels","posts",...extra(h,"server","archive","council","release","authority","outgoing","group","forum","book","log","policy","passes","strict","reports"),...("cinema" in h?["cinema"]:[])]);
    requireValue(tagId(h.tag)&&!tags.has(h.tag)&&number(h.seq)&&Array.isArray(h.members)&&h.members.length<=256);
    tags.add(h.tag);
    checkAuthority(h);checkCouncil(h);checkArchive(h);checkServer(h);checkManagement(h);checkGovernance(h);checkContent(h,"moderator",true);
    if(h.forum){requireValue(h.book);checkBook(h.forum,h.book);}else requireValue(!("book" in h));
    if("cinema" in h){requireValue(h.cinema);checkScreening(h.cinema,h.channels,h.seq,true);}
    const seen=new Set<string>();
    for(const g of h.members){
      fields(g,["id","device","role","epoch","seen",...extra(g,"declined","pause","office","activity"),...("chat" in g?["chat"]:[]),...("mesh" in g?["mesh"]:[]),...("lastPulse" in g?["lastPulse"]:[])]);
      if("declined" in g)requireValue(number(g.declined)&&g.chat!==undefined&&g.declined!<=g.chat);
      if(h.group&&g.role!=="removed")requireValue(g.chat!==undefined);
      if("lastPulse" in g)requireValue(number(g.lastPulse));
      if("mesh" in g)requireValue(g.mesh===true&&g.chat!==undefined&&level[g.role]>=level.writer);
      if("chat" in g)requireValue((g.chat===0||number(g.chat))&&g.role!=="removed");
      requireValue(validId(g.id)&&validId(g.device)&&!seen.has(g.id)&&validRole(g.role)&&number(g.epoch)&&
        g.epoch<=h.seq&&(g.seen===0||number(g.seen)));
      seen.add(g.id);
    }
  }
  for(const l of store.inbox){
    fields(l,["id","device","packet"]);
    const p=parsePacket(l.packet);
    requireValue(p.kind!=="chat"&&p.kind!=="mirror"&&p.kind!=="ticket"&&p.kind!=="ballot");
    const key=l.id+":"+p.kind+":"+p.tag;
    requireValue(validId(l.id)&&validId(l.device)&&!keys.has(key));keys.add(key);
  }
  if("keepers" in store){
    requireValue(Array.isArray(store.keepers)&&store.keepers.length<=64);
    const pairs=new Set<string>();
    for(const k of store.keepers){
      fields(k,["id","device","root","tag","epoch","target","cursor","seen","notified","ack","offered","reported",
        "saved","boxes","ask","after","restored","wants","offset","answered",...extra(k,"filter","parcels","ackedParcel","reportedParcel","forwarded","offeredParcel")]);
      if("filter" in k){
        const f=k.filter;
        requireValue(f&&counter(f.until)&&counter(f.seen)&&Array.isArray(f.times)&&f.times.length<=64);
        fields(f,["until","seen","times"]);
        for(const t of f.times){fields(t,["id","at"]);requireValue(number(t.id)&&number(t.at));}
      }
      if(k.parcels){
        requireValue(Array.isArray(k.parcels)&&k.parcels.length<=128);
        let last=0;
        for(const x of k.parcels){checkParcel(x);requireValue(x.upto>last);last=x.upto;}
      }
      requireValue([k.forwarded??0,k.offeredParcel??0,k.ackedParcel??0,k.reportedParcel??0].every(counter));
      checkPeer(k.root);checkBoxes(k.boxes,128);checkEntries(k.saved,128);
      const pair=[k.root.id,k.tag,k.id].join("|"),b=boardFrom(store,k.tag,k.root),l=b?.links?.find(x=>samePeer(x,k));
      requireValue(b&&l&&l.epoch===k.target&&b.epoch===k.epoch&&!pairs.has(pair)&&number(k.cursor)&&
        [k.seen,k.ack,k.offered,k.reported,k.ask,k.after,k.restored,k.wants,k.offset,k.answered].every(counter)&&
        typeof k.notified==="boolean"&&k.boxes.length===k.saved.length&&k.saved.every(e=>shareable(e)&&l.channels.includes(e.channel)));
      pairs.add(pair);
    }
  }
  requireValue(JSON.stringify(store).length<=900000,"Недостаточно места в списке серверов.");
  return store;
}

// В сеть уходит только выборка для указанного устройства. Состав участников
// и тексты из недоступных каналов не попадают в подписываемый документ.
export function snapshotFor(h:Hosted,peer:Peer):Board{
  const g=h.members.find(m=>samePeer(m,peer));
  requireValue(g,"Сначала задайте доступ.");
  const channels=h.channels.filter(c=>visible(h,g,c));
  // Только явно включённые авторы узнают устройства друг друга и пересечение каналов.
  const links=g.mesh?h.members.filter(m=>m.mesh&&!samePeer(m,g)).map(m=>({
    id:m.id,device:m.device,epoch:m.epoch,...(m.office?.allow.includes("restrict")?{limiter:m.office.revision}:{}),chat:m.chat!,...(h.group?{access:rights(h,m)}:{}),channels:channels.filter(c=>canMirror(h,g,c)&&canMirror(h,m,c)).map(c=>c.id)
  })).filter(l=>l.channels.length) : undefined;
  // На устройстве владельца сохраняется история. В сеть идёт только
  // свежая часть доступных каналов, помещающаяся в один конверт.
  const film=h.cinema;
  const cinema=film&&g.chat!==undefined&&channels.some(c=>c.id===film.channel)&&live(film)&&admitted(film.audience,g.epoch)
    ?film.audience?{...film,audience:forViewer(film.audience,g.epoch)}:film:undefined;
  const group=h.group&&(g.role==="removed"?{name:"Группа",about:"",icon:0}:h.group);
  const forum=g.role!=="removed"?visibleForum(h,channels,peer.id):undefined;
  const posts:Post[]=[];
  const encoder=new TextEncoder();
  const portal=serverView(h,g,channels,links);
  const privateData={...(portal?{portal}:{}),...panelFor(h,peer),...deskFor(h,g),...transferFields(h,peer)};
  if(h.outgoing){
    requireValue(privateData.offer,"Управление уже передано другому устройству.");
    return {kind:"board",tag:h.tag,seq:h.seq,epoch:g.epoch,role:g.role,group,chat:g.chat,channels,posts,
      access:rights(h,g),expires:h.seq+lease,offer:privateData.offer,...(h.authority?{authority:h.authority}:{})};
  }
  let bytes=encoder.encode(JSON.stringify({channels,posts,cinema,group,forum,...privateData})).length;
  const reserve=archiveFields(h,peer,(links?17800:20500)-(cinema?400:0)-bytes);
  if(reserve.stamp)bytes+=encoder.encode(JSON.stringify(reserve)).length;
  for(let i=h.posts.length-1;i>=0&&posts.length<64;i--){
    const {sender,self:own,...row}=h.posts[i];
    const canReport=!!group&&!!sender&&sender!==peer.id;
    const canRestrict=canReport&&privateData.desk?.allow.includes("restrict")&&h.members.some(m=>
      m.id===sender&&m.epoch<=row.id&&(m.role==="reader"||m.role==="writer")&&(!m.pause||m.pause.until<=Date.now()));
    // Ссылка на срок членства доступна только участникам взаимного хранения.
    const author=portal?.duty&&sender?(sender===g.id&&g.epoch<=row.id?g:links?.find(l=>l.id===sender&&l.epoch<=row.id&&l.channels.includes(row.channel))):
      group&&links&&sender?h.members.find(m=>m.id===sender&&m.role==="writer"&&m.mesh&&m.epoch<=row.id):undefined;
    const visible=author?{...row,subject:author.epoch}:row;
    const post=sender===peer.id&&!own?{...visible,self:true as const}:{...visible,
      ...(canReport?{reportable:true as const}:{}),...(canRestrict?{restrictable:true as const}:{})};
    if(!channels.some(c=>c.id===post.channel))continue;
    bytes+=encoder.encode(JSON.stringify(post)).length+(posts.length?1:0);
    if(bytes>(links?17800:20500)-(cinema?400:0))break;
    posts.unshift(post);
  }
  return {kind:"board",...reserve,...privateData,...(group&&g.role!=="removed"?{access:rights(h,g),expires:h.seq+lease}:{}),...(group?{group}:{}),...(forum?{forum}:{}),...(g.declined?{declined:g.declined}:{}),...(cinema?{cinema}:{}),...(links?{links}:{}),tag:h.tag,seq:h.seq,epoch:g.epoch,role:g.role,channels,posts,...(g.chat!==undefined?{chat:g.chat}:{})};
}
export function allowed(h:Hosted,peer:Peer,p:Proposal){
  const grant=h.members.find(m=>samePeer(m,peer)),channel=h.channels.find(c=>c.id===p.channel);
  return !!(!h.group&&grant&&channel&&p.tag===h.tag&&p.epoch===grant.epoch&&p.seq>grant.seen&&
    level[grant.role]>=level.writer&&p.rev===h.server?.rev&&writes(h,grant,channel)&&
    (!h.server||!serverSpam(h,grant,{id:p.seq,channel:p.channel,text:p.text},Date.now()))&&(!p.remove||!h.server&&
    (grant.role==="moderator"&&h.posts.some(post=>post.id===p.remove&&post.channel===p.channel))));
}

export function mergeLetter(state:Store,incoming:Letter):Store{
  const p=parsePacket(incoming.packet);
  requireValue(p.kind!=="chat"&&p.kind!=="mirror"&&p.kind!=="ticket"&&p.kind!=="ballot");
  if(p.kind==="board"&&p.group&&retired(state,p.tag,incoming))return state;
  const prior=state.inbox.find(l=>l.id===incoming.id&&l.packet.tag===p.tag&&l.packet.kind===p.kind);
  if(p.kind==="board"&&prior&&(prior.device!==incoming.device||prior.packet.kind!=="board"||!!prior.packet.group!==!!p.group))return state;
  if(p.kind==="proposal"&&!allowed(hosted(state,p.tag),incoming,p))return state;
  if(prior&&prior.packet.epoch===p.epoch&&prior.packet.seq>=p.seq)return state;
  if(prior&&p.kind==="board"&&(prior.packet.seq>=p.seq||prior.packet.epoch>p.epoch))return state;
  if(!prior&&state.inbox.filter(l=>l.id===incoming.id).length>=12)return state;
  let streams=state.streams;
  if(streams&&p.kind==="board"){
    streams=streams.flatMap(s=>{
      if(s.host||!samePeer(s,incoming)||s.tag!==p.tag)return [s];
      if(p.chat===undefined||s.epoch!==p.epoch)return [];
      const pending=s.pending.filter(e=>e.id>p.chat!&&currentEntry(e));
      if(!p.portal)return [{...s,pending:pending.filter(e=>p.channels.some(c=>c.id===e.channel))}];
      // Не подписываем старый текст для новой аудитории. Убираем его из
      // сетевой очереди и оставляем только у автора до явного удаления.
      const unsent=[...s.unsent??[]];
      const current=pending.filter(e=>{
        if(e.policy===p.portal!.rev&&(e.srv?canRequest(p,e.srv,e.channel):portalWrite(p,e.channel)))return true;
        unsent.push(e);return false;
      });
      return [{...s,pending:current,unsent:unsent.sort((a,b)=>a.id-b.id)}];
    });
  }
  const keepers=state.keepers?.flatMap(k=>{
    if(p.kind!=="board"||k.tag!==p.tag||!samePeer(k.root,incoming))return [k];
    const l=p.links?.find(x=>samePeer(x,k));
    if(!l||l.epoch!==k.target||p.epoch!==k.epoch)return [];
    // После подтверждения владельцем удаляем временные копии. Удалённое
    // модератором сообщение не должно вернуться из резерва.
    const retain=(e:Entry)=>e.id>l.chat&&l.channels.includes(e.channel)&&(!p.portal||e.policy===p.portal.rev)&&(!l.access||(e.policy??1)===l.access.revision);
    const keep={...k,saved:k.saved.filter(retain),boxes:k.boxes.filter((_,i)=>retain(k.saved[i]))};
    if(keep.parcels)keep.parcels=keep.parcels.filter(x=>x.upto>l.chat);
    return [keep];
  });
  return checkedStore({...state,...(keepers?{keepers}:{}),...(streams?{streams}:{}),inbox:[...state.inbox.filter(l=>l!==prior),incoming]});
}

export function applyEdit(state:Store,owner:ProfileView,tag:string,action:Edit):Store{
  requireValue(owner.primary&&tagId(tag),"Нужно основное устройство владельца.");
  const h=hosted(state,tag),seq=Math.max(Date.now(),h.seq+1),next={...h,seq};
  canAct(h,action);
  const pending=propose(h,owner.id,action,seq);
  if(pending)return checkedStore({...state,hosted:state.hosted.map(g=>g===h?pending:g)});
  let inbox=state.inbox;
  let streams=state.streams;
  if(action.op==="group"){
    checkGroup(action.group);
    requireValue(action.create?!state.hosted.some(x=>x.tag===tag)&&!hasRoom(owner,tag):!!h.group);
    next.group=action.group;
    Object.assign(next,record(next,{actor:owner.id,action:action.create?"create":"group"}));
    return checkedStore({...state,hosted:[...state.hosted.filter(r=>r.tag!==tag),next]});
  }else if(action.op==="disband"){
    requireValue(h.group&&h.members.every(x=>x.role==="removed"),"Сначала отзовите доступ у участников.");
    return checkedStore({...state,hosted:state.hosted.filter(x=>x!==h),
      inbox:inbox.filter(l=>l.packet.kind!=="proposal"||l.packet.tag!==tag),
      streams:(streams??[]).filter(s=>!s.host||s.tag!==tag),watches:(state.watches??[]).filter(w=>w.id!==owner.id||w.tag!==tag)});
  }else requireValue(h.group||hasRoom(owner,tag),"Сервер недоступен.");
  const actor=owner.id;
  if(action.op==="server"){
    const edited=editServer(next,action,h.seq);
    const updated=reconcileServer(edited);
    // Пересчитываем аудиторию без сброса времени фильма у остальных зрителей.
    const film=updated.cinema,channel=updated.channels.find(c=>c.id===film?.channel);
    if(film?.audience&&channel){
      const hall=film.audience;
      updated.cinema={...film,audience:tally(hall,hall.seats.filter(s=>!s.epoch||
        updated.members.some(m=>m.epoch===s.epoch&&visible(updated,m,channel))))};
    }
    return checkedStore({...state,hosted:[...state.hosted.filter(r=>r!==h),updated],
      inbox:inbox.filter(l=>l.packet.kind!=="proposal"||l.packet.tag!==tag||allowed(updated,l,l.packet))});
  }else if(action.op==="delegate"||action.op==="decide"||action.op==="guard"){
    Object.assign(next,govern(next,owner,action));
  }else if(action.op==="policy"||action.op==="pause"||action.op==="issue"||action.op==="cancel"||action.op==="renew"){
    if(action.op==="issue")requireValue(active(owner.contacts.find(c=>c.id===action.peer.id),action.peer));
    if(!h.group){
      requireValue(action.op==="issue"||action.op==="cancel"||action.op==="renew"&&h.server?.autonomous);
      if(action.op==="issue")requireValue(!action.review&&action.role!=="moderator","Ссылка даёт доступ только читателю или автору.");
      next.server=h.server??initialServer(seq);
    }
    Object.assign(next,administer(next,actor,action));
    if(next.server&&action.op!=="renew")Object.assign(next,reconcileServer(next,action.op==="issue"?"issue":"cancelPass",action.op==="cancel"?action.seq:seq));
  }else if(action.op==="forum"){
    Object.assign(next,changeForum(next,action.channel,action.move,owner.id,"owner"));
    const event=moderation(action.move);
    if(event)Object.assign(next,record(next,{actor,...event}));
  }else if(action.op==="rename"){
    const name=action.name.trim();
    requireValue(h.channels.some(c=>c.id===action.channel)&&!h.channels.some(c=>c.id!==action.channel&&c.name.toLowerCase()===name.toLowerCase()),"Имя канала занято.");
    next.channels=h.channels.map(c=>c.id===action.channel?{...c,name}:c);
  }else if(action.op==="screen"||action.op==="allow"||action.op==="attend"||action.op==="clock"||action.op==="finish"){
    let screenAction=action;
    if(action.op==="screen"&&action.planned){
      requireValue(!action.broadcast&&!action.party);
      const {server,party}=reserveShow(h,action.planned,action.channel,action.cid,seq);
      next.server=server;screenAction={...action,party};
    }
    if(screenAction.op==="screen"){
      const action=screenAction;
      const channel=h.channels.find(c=>c.id===action.channel);
      if(action.party?.closed)requireValue(action.party.invited.every(epoch=>h.members.some(g=>g.epoch===epoch&&
        g.chat!==undefined&&channel&&visible(h,g,channel)&&active(owner.contacts.find(p=>p.id===g.id),g)&&
        streamFor(state,tag,g,true)?.epoch===epoch)));
      requireValue(channel&&h.members.some(g=>(!action.party?.closed||action.party.invited.includes(g.epoch))&&g.chat!==undefined&&visible(h,g,channel)&&
        active(owner.contacts.find(p=>p.id===g.id),g)&&streamFor(state,tag,g,true)?.epoch===g.epoch),
        "Для этого канала нужен участник с автодоставкой.");
    }
    const cinema=updateScreening(h.cinema,screenAction,seq,Math.min(seq,Date.now()),owner.callsign);
    if(cinema)next.cinema=cinema;
    else delete next.cinema;
  }else if(action.op==="grant"){
    const {peer,role}=action;
    requireValue(validRole(role)&&(role==="removed"||active(owner.contacts.find(c=>c.id===peer.id),peer)));
    const prior=h.members.find(m=>m.id===peer.id);
    requireValue(!prior||prior.device===peer.device||prior.role==="removed"&&role!=="removed","Доступ уже связан с другим устройством.");
    if(prior&&h.cinema?.audience){
      const hall=h.cinema.audience;
      next.cinema={...h.cinema,audience:tally(hall,hall.seats.filter(s=>s.epoch!==prior.epoch))};
    }
    const chat=!!(h.group||action.chat)&&role!=="removed";
    const mesh=!!action.mesh&&chat&&level[role]>=level.writer;
    requireValue(!mesh||h.members.filter(m=>m.mesh&&m.id!==peer.id).length<8,"В группе взаимного хранения уже восемь участников.");
    requireValue((prior?.role!==role||chat!==(prior.chat!==undefined)||mesh!==!!prior.mesh)&&(role!=="removed"||prior));
    if(next.server&&h.passes)next.passes=h.passes.filter(t=>t.id!==peer.id);
    if(h.group){
      next.passes=h.passes?.filter(t=>t.id!==peer.id)??[];
      Object.assign(next,record(next,{actor,action:"grant",role,target:peer.id}));
    }
    streams=streams?.filter(s=>!s.host||!samePeer(s,peer)||s.tag!==tag);
    next.members=[...h.members.filter(m=>m.id!==peer.id),{id:peer.id,device:peer.device,role,epoch:seq,seen:0,...(prior?.pause&&role!=="removed"?{pause:prior.pause}:{}),...(mesh?{mesh:true as const}:{}),...(chat?{chat:0}:{})}];
    if(next.server&&prior&&prior.role!=="removed"&&role!=="removed"&&samePeer(prior,peer)){
      const server=structuredClone(next.server);
      const seat=server.seats.find(x=>x.epoch===prior.epoch);
      if(seat)seat.epoch=seq;
      for(const event of server.events){
        if(event.by===prior.epoch)event.by=seq;
        event.guests=event.guests.map(a=>a===prior.epoch?seq:a);
      }
      next.server=server;
    }
  }else if(action.op==="channel"){
    const name=action.name.trim();
    requireValue(h.channels.length<12&&!h.channels.some(c=>c.name.toLowerCase()===name.toLowerCase()),"Имя занято или достигнут предел каналов.");
    next.channels=[...h.channels,{id:seq,name,min:action.min}];
  }else if(action.op==="drop"){
    requireValue(!h.server?.events.some(e=>e.channel===action.channel),"Сначала завершите и уберите мероприятия этого канала.");
    requireValue(action.channel!==1&&!h.posts.some(p=>p.channel===action.channel)&&![...h.forum?.topics??[],...h.forum?.polls??[],...h.forum?.lists??[]].some(x=>x.channel===action.channel),"Можно удалить только пустой дополнительный канал.");
    next.channels=h.channels.filter(c=>c.id!==action.channel);
    if(h.cinema?.channel===action.channel)delete next.cinema;
  }else if(action.op==="post"){
    requireValue(writable(h.forum,action.channel,action.topic??0),"Тема закрыта.");
    next.posts=[...h.posts,{id:seq,channel:action.channel,text:action.text.trim(),author:owner.callsign,self:true,...(action.topic?{topic:action.topic}:{})}];
  }else if(action.op==="erase"){
    next.posts=h.posts.filter(p=>p.id!==action.id);
  }else{
    const letter=inbox.find(l=>samePeer(l,action.peer)&&l.packet.tag===tag&&l.packet.kind==="proposal");
    const p=letter?.packet,person=owner.contacts.find(c=>c.id===action.peer.id);
    requireValue(person&&active(person,action.peer)&&p?.kind==="proposal"&&p.seq===action.seq&&allowed(h,action.peer,p),
      "Предложение устарело или доступ изменён.");
    next.members=h.members.map(g=>samePeer(g,action.peer)?{...g,seen:p.seq}:g);
    if(action.allow){
      if(p.remove)next.posts=h.posts.filter(post=>post.id!==p.remove);
      else{
        next.posts=[...h.posts,{id:seq,channel:p.channel,text:p.text,author:person.callsign,sender:person.id}];
        Object.assign(next,rememberPost(next,next.members.find(m=>samePeer(m,action.peer))!,p.channel,seq));
      }
    }
  }
  if(action.op==="channel"||action.op==="rename"||action.op==="drop"||action.op==="erase")
    Object.assign(next,record(next,{actor,action:action.op,object:action.op==="channel"?seq:action.op==="erase"?action.id:action.channel}));
  inbox=inbox.filter(l=>l.packet.kind!=="proposal"||l.packet.tag!==tag||allowed(next,l,l.packet));
  return checkedStore({...state,...(streams?{streams}:{}),hosted:[...state.hosted.filter(r=>r.tag!==tag),reconcileServer(reconcile(next),action.op,action.op==="grant"?seq:action.op==="erase"?action.id:"channel" in action?action.channel:seq)],inbox});
}

// Личный выбор и содержание адресной книги не уходят к другим участникам.
// Истёкшие временные решения больше не действуют. Они не должны
// удерживать за собой сообщения при повторном подключении через Tor.
export function currentEntry(e:Entry,now=Date.now()){
  return e.srv?.type!=="patrol"||e.srv.end>now;
}
export function shareable(e:Entry){
  if(e.srv)return e.srv.type==="patrol";
  if(e.control)return e.control.kind==="restrict";
  const m=e.move;
  return !m||m.kind==="tick"||m.kind==="poll"||m.kind==="tasks"||m.kind==="topic"||
    m.kind==="lock"||m.kind==="pin"||m.kind==="erase";
}
export function checkEntries(entries:Entry[],limit=8){
  requireValue(Array.isArray(entries)&&entries.length<=limit,"Дождитесь доставки сообщений в очереди.");
  let last=0;
  for(const entry of entries){
    fields(entry,["id","channel","text",...extra(entry,"srv","topic","move","policy","control")]);
    if("srv" in entry){
      requireValue(entry.srv&&entry.policy&&!entry.control&&!entry.topic&&!entry.move&&entry.text==="Действие");
      checkRequest(entry.srv);
    }
    if("control" in entry){
      requireValue(entry.control&&!entry.topic&&!entry.move&&entry.text==="Действие"&&entry.policy);
      checkControl(entry.control);
    }
    if("policy" in entry)requireValue(number(entry.policy));
    if("topic" in entry)requireValue(number(entry.topic));
    if("move" in entry){
      requireValue(entry.move&&!entry.topic&&entry.text==="Действие");
      checkMove(entry.move);
      requireValue(new TextEncoder().encode(JSON.stringify(entry.move)).length<=2300,"Сократите текст действия.");
    }
    requireValue(number(entry.id)&&entry.id>last&&number(entry.channel));
    boundedText(entry.text,800,"Сообщение");
    last=entry.id;
  }
}

// Участник повторяет неподтверждённую часть своей очереди целиком. Поэтому
// замена ещё не принятого конверта более новым не теряет предыдущий текст.
export function streamFor(state:Store,tag:string,peer:Peer,host:boolean){
  return state.streams?.find(s=>s.host===host&&s.tag===tag&&samePeer(s,peer));
}
function setStream(state:Store,s:Stream):Store{
  const old=streamFor(state,s.tag,s,s.host);
  return checkedStore({...state,streams:[...(state.streams??[]).filter(x=>x!==old),s]});
}
export function forgetUnsent(state:Store,tag:string,peer:Peer,id:number){
  const s=streamFor(state,tag,peer,false);
  requireValue(s&&s.unsent&&s.unsent.some(x=>x.id===id));
  return setStream(state,{...s,unsent:s.unsent.filter(x=>x.id!==id)});
}
export function boardFrom(state:Store,tag:string,peer:Peer){
  const p=state.inbox.find(l=>samePeer(l,peer)&&l.packet.tag===tag&&l.packet.kind==="board")?.packet;
  return p?.kind==="board"?p:undefined;
}
export function activate(state:Store,peer:Peer,packet:Board|Batch){
  const host=packet.kind==="board",{tag,epoch,seq}=packet;
  const grant=host?hosted(state,tag).members.find(m=>samePeer(m,peer)):boardFrom(state,tag,peer);
  requireValue(grant?.epoch===epoch&&grant.chat!==undefined,"Разрешение больше не действует.");
  const old=streamFor(state,tag,peer,host);
  if(packet.kind==="chat"&&packet.relay){
    const {author,parcel}=packet.relay;
    state={...state,keepers:state.keepers?.map(k=>samePeer(k.root,peer)&&samePeer(k,author)&&k.tag===tag&&k.parcels?.[0]?.token===parcel.token?
      {...k,forwarded:parcel.upto}:k)??[]};
  }
  const received=packet.kind==="chat"?(packet.stored??(old?.epoch===epoch?old.receipted:undefined)):undefined;
  return setStream(state,{id:peer.id,device:peer.device,tag,epoch,host,...(received?{receipted:received}:{}),cursor:Math.max(seq,old?.cursor??0),pending:old?.pending??[],...(old?.unsent?{unsent:old.unsent}:{}),...(old?.pulse&&old.pulse.seq>seq?{pulse:old.pulse}:{})});
}
export function audiencePulse(state:Store,tag:string,peer:Peer,session:number,presence:Presence){
  const b=boardFrom(state,tag,peer),s=streamFor(state,tag,peer,false);
  requireValue(s&&b?.chat!==undefined&&s.epoch===b.epoch&&b.cinema?.audience&&b.cinema.session===session&&live(b.cinema));
  const seq=Math.max(Date.now(),state.sent+1,s.cursor+1);
  return setStream({...state,sent:seq},{...s,pulse:{...presence,session,seq}});
}
export function offlineUntil(state:Store,b:Board,root:Peer,subject:number,now=Date.now()){
  if(b.portal?.duty)return dutyPreview(state,b,root,now).until.get(subject)??0;
  if(!b.expires||b.expires<=now||!b.links?.length)return 0;
  let until=0;
  function collect(entries:Entry[],rev?:number){
    if(!rev)return;
    for(const e of entries){
      const c=e.control;
      if(c?.kind!=="restrict"||c.revision!==rev||e.id>now+30000||e.id<rev)continue;
      if(b.posts.some(p=>p.id===c.id&&p.channel===e.channel&&p.subject===subject))
        until=Math.max(until,Math.min(e.id+c.minutes*60000,b.expires!));
    }
  }
  if(b.desk?.allow.includes("restrict"))collect(streamFor(state,b.tag,root,false)?.pending??[],b.desk.revision);
  for(const k of state.keepers??[]){
    if(k.tag!==b.tag||!samePeer(root,k.root))continue;
    const link=b.links.find(l=>samePeer(l,k));
    if(link?.access&&link.access.until<=now)collect(k.saved,link.limiter);
  }
  return until;
}
export function enqueueText(state:Store,tag:string,peer:Peer,channel:number,text:string,topic=0,move?:Move,control?:Control,srv?:ServerRequest){
  const board=boardFrom(state,tag,peer),s=streamFor(state,tag,peer,false);
  requireValue(s&&board?.chat!==undefined&&!board.offer&&s.epoch===board.epoch&&canConnect(board)&&
    board.channels.some(c=>c.id===channel),"Сначала включите чат в этом канале.");
  requireValue(!topic||writable(board.forum,channel,topic),"Тема закрыта.");
  requireValue(offlineUntil(state,board,peer,board.epoch)<=Date.now(),"Администратор временно ограничил запись.");
  const pending=s.pending.filter(e=>currentEntry(e));
  if(board.portal){
    requireValue(pending.length+(s.unsent?.length??0)<128,"Разберите неотправленные сообщения.");
    const route=board.portal.routes.find(x=>x.channel===channel);
    if(!srv&&route?.slow)requireValue(!s.pending.some(e=>e.channel===channel&&!e.srv),"Дождитесь подтверждения предыдущего сообщения.");
  }
  if(srv){
    checkRequest(srv);
    requireValue(!control&&!topic&&!move&&canRequest(board,srv,channel),"Недостаточно прав или действие устарело.");
  }else if(board.portal){
    requireValue(!move&&!control&&!topic&&portalWrite(board,channel),"Запись временно недоступна или ограничена.");
  }else if(control){
    checkControl(control);
    requireValue(!move&&!topic&&board.group&&board.access&&board.access.until<=Date.now(),"Запись ограничена правилами группы.");
    if(control.kind==="report")requireValue(board.posts.some(p=>p.id===control.id&&p.channel===channel&&p.reportable)&&
      !board.receipts?.some(r=>r.post===control.id)&&!s.pending.some(e=>e.control?.kind==="report"&&e.control.id===control.id),"Жалоба уже отправлена или запись недоступна.");
    else requireValue(board.desk?.revision===control.revision&&board.desk.allow.includes(control.kind)&&
      board.expires!>Date.now(),"Доступ администратора изменился. Обновите группу.");
  }else if(board.access){
    const mine=!!move&&"id" in move&&[...board.forum?.polls??[],...board.forum?.lists??[]].some(c=>
      c.id===move.id&&c.own&&board.access!.allow.includes("options" in c?"poll":"tasks"));
    const topicDelete=move?.kind==="delete"&&board.forum?.topics.some(t=>t.id===move.id);
    requireValue(permitted(board.access,{policy:board.access.revision,move:topicDelete?{kind:"lock",id:move.id,value:true}:move},mine),
      "Запись ограничена правилами группы.");
  }
  if(move){
    checkMove(move);
    if(["topic","pin","lock","erase"].includes(move.kind))requireValue(board.role==="moderator","Недостаточно прав.");
  }
  const id=Math.max(Date.now(),state.sent+1,s.cursor+1,board.chat+1);
  return setStream({...state,sent:id},{...s,pending:[...pending,{id,channel,...(srv?{srv}:{}),...(board.portal?{policy:board.portal.rev}:{}),...(board.access?{policy:board.access.revision}:{}),...(control?{control}:{}),text:srv||move||control?"Действие":text.trim(),...(topic?{topic}:{}),...(move?{move}:{})}]});
}
export function readyPacket(state:Store,s:Stream):Board|Batch|undefined{
  if(s.host){
    const h=hosted(state,s.tag);
    if(h.seq<=s.cursor||h.outgoing)return;
    const g=h.members.find(m=>samePeer(m,s));
    if(g?.epoch===s.epoch&&g.chat!==undefined)return snapshotFor(h,s);
    return;
  }
  const b=boardFrom(state,s.tag,s),entries=s.pending.filter(e=>currentEntry(e)).slice(0,8),seq=entries.at(-1)?.id??0;
  if(b?.offer)return;
  const pulse=s.pending.length<=8&&s.pulse&&s.pulse.session===b?.cinema?.session&&live(b.cinema)?s.pulse:undefined;
  const version=Math.max(seq,pulse?.seq??0);
  // Сначала требуется подтверждение своих сообщений. Чужой конверт не
  // заменяет собственную неподтверждённую очередь в транспорте.
  if(!entries.length&&!pulse&&b&&b.epoch===s.epoch&&
    (b.access&&b.expires!>Date.now()&&b.access.until<=Date.now()||
     b.portal?.duty&&b.portal.duty.expires>Date.now()&&b.portal.until<=Date.now())){
    const k=state.keepers?.find(k=>samePeer(k.root,s)&&k.tag===s.tag&&k.parcels?.length&&k.parcels[0].upto>(k.forwarded??0));
    if(k?.parcels?.length)return {kind:"chat",tag:s.tag,epoch:s.epoch,seq:Math.max(s.cursor+1,Date.now()),entries:[],
      relay:{author:{id:k.id,device:k.device},parcel:k.parcels[0]}};
  }
  if(version>s.cursor&&b?.epoch===s.epoch&&b.chat!==undefined&&(!entries.length||canConnect(b))&&
     entries.every(e=>b.channels.some(c=>c.id===e.channel)))
    return {kind:"chat",tag:s.tag,epoch:s.epoch,seq:version,entries,...(pulse?{pulse}:{})};
  if(!entries.length&&b?.epoch===s.epoch&&b.chat!==undefined&&b.expires!>Date.now()){
    const stored=ackFor(state,b,s);
    if(stored)return {kind:"chat",tag:s.tag,epoch:s.epoch,seq:Math.max(s.cursor+1,Date.now()),entries:[],stored};
  }
}
// Одноразовая заявка подтверждается двумя подписями. Вложенный билет
// проверяется ключом владельца, сама заявка — ключом адресата билета.
export function redeem(state:Store,owner:ProfileView,peer:Peer,p:Batch,t:Ticket){
  parsePacket(p);parsePacket(t);
  const h=hosted(state,p.tag);
  const slot=h.passes?.find(x=>samePeer(x,peer)&&x.seq===t.seq);
  if(h.outgoing||!owner.primary||!active(owner.contacts.find(c=>c.id===peer.id),peer)||!p.claim||(!h.group&&(!h.server||!hasRoom(owner,p.tag)))||!!h.group===!!t.server||t.tag!==p.tag||t.seq!==p.epoch||!slot||slot.nonce!==t.nonce||
    slot.applied||slot.review!==t.review||slot.expires!==t.expires||slot.role!==t.role||t.expires<=Date.now()||
    h.members.some(m=>m.id===peer.id&&m.role!=="removed"))return state;
  if(slot.review){
    const applicant=owner.contacts.find(c=>c.id===peer.id);
    if(!applicant||!active(applicant,peer))return state;
    const pending=record({...h,seq:Math.max(h.seq+1,Date.now()),
      passes:h.passes!.map(x=>x===slot?{...x,applied:applicant.callsign}:x)},
      {actor:peer.id,action:"request",role:slot.role,object:slot.seq});
    return checkedStore({...state,hosted:state.hosted.map(r=>r===h?pending:r)});
  }
  const accepted=applyEdit(state,owner,p.tag,{op:"grant",peer,role:slot.role,chat:true});
  return checkedStore({...accepted,hosted:accepted.hosted.map(r=>r.tag===p.tag?
    record(r,{actor:peer.id,action:"claim",role:slot.role}):r)});
}

// Внешняя подпись определяет курьера. Внутреннюю подпись отдельно проверяем
// по доверенной карточке автора. Вложение цепочек и передача прав запрещены.
export async function collectRelay(state:Store,owner:ProfileView,courier:Peer,p:Batch,
  read:(author:Peer,token:string)=>Promise<Packet|string>){
  parsePacket(p);
  if(!p.relay)return state;
  const {author,parcel}=p.relay,h=hosted(state,p.tag);
  const c=h.members.find(m=>samePeer(m,courier)),a=h.members.find(m=>samePeer(m,author));
  if(!owner.primary||(!h.group&&!h.server?.autonomous)||!c?.mesh||!a?.mesh||a===c||c.epoch!==p.epoch||c.pause&&c.pause.until>Date.now()||
    a.chat!<parcel.after||a.chat!>=parcel.upto||!active(owner.contacts.find(x=>x.id===courier.id),courier)||
    streamFor(state,p.tag,courier,true)?.epoch!==c.epoch)return state;
  if(h.server&&(!h.channels.some(ch=>canMirror(h,c,ch)&&canMirror(h,a,ch))||h.seq+lease<=Date.now()))return state;
  const inner=await read(author,parcel.token);
  if(typeof inner==="string"||inner.kind!=="chat"||inner.tag!==p.tag||inner.relay||inner.claim||inner.quit||inner.pulse||
    inner.after!==parcel.after||inner.entries.at(-1)?.id!==parcel.upto||inner.seq!==parcel.upto)return state;
  if(h.server&&inner.entries.some(e=>!shareable(e)||e.move||e.control||e.policy!==h.server?.rev||
    !h.channels.some(ch=>ch.id===e.channel&&canMirror(h,c,ch)&&canMirror(h,a,ch))))return state;
  return receiveBatch(state,owner,author,inner);
}
export function receiveBatch(state:Store,owner:ProfileView,peer:Peer,p:Batch):Store{
  parsePacket(p);
  const h=hosted(state,p.tag),g=h.members.find(m=>samePeer(m,peer));
  const person=owner.contacts.find(c=>c.id===peer.id);
  if(!owner.primary||!person||!active(person,peer)||(!h.group&&!hasRoom(owner,p.tag))||!g||g.chat===undefined||
    h.outgoing||p.claim||(p.after??0)>g.chat||(p.entries.length&&!h.server&&level[g.role]<level.writer&&(!h.group||!h.policy?.reader&&!p.entries.some(e=>e.control?.kind==="report")))||p.epoch!==g.epoch||streamFor(state,p.tag,peer,true)?.epoch!==g.epoch)return state;
  if(p.stored){
    const changed=confirmCopy(h,peer,p,Math.max(Date.now(),h.seq+1));
    if(!changed)return state;
    const part=snapshotFor(h,peer).part;
    if(!part||part.offset+part.data.length!==p.stored.end)return state;
    // Квитанция меняет только смещение одного получателя. Пропускаем
    // повторную рассылку остальным, если у них уже была предыдущая версия.
    const streams=state.streams!.map(x=>x.host&&x.tag===h.tag&&x.cursor===h.seq&&!samePeer(x,peer)?
      {...x,cursor:changed.seq}:x);
    return checkedStore({...state,streams,hosted:state.hosted.map(r=>r===h?changed:r)});
  }
  if(p.quit&&h.group&&p.seq>g.chat){
    // Выход по собственной подписанной просьбе нельзя ставить на голосование.
    const base={...h};delete base.council;delete base.archive;
    const out=applyEdit({...state,hosted:state.hosted.map(x=>x===h?base:x)},owner,p.tag,{op:"grant",peer,role:"removed"});
    if(h.council)hosted(out,p.tag).council=h.council;
    if(h.archive)hosted(out,p.tag).archive=h.archive;
    return checkedStore({...out,hosted:out.hosted.map(r=>r.tag===p.tag?record(r,{actor:peer.id,action:"quit"}):r)});
  }
  const fresh=p.entries.filter(e=>e.id>g.chat!);
  const event=p.pulse,film=h.cinema,now=Date.now();
  let audience:ReturnType<typeof arrive>|undefined;
  if(event&&event.seq>(g.lastPulse??0)&&event.seq<=now+10000&&now-event.seq<75000&&
     film?.audience&&film.session===event.session&&live(film)&&admitted(film.audience,g.epoch)&&
     h.channels.some(c=>c.id===film.channel&&visible(h,g,c))&&event.vote<film.audience.choices.length&&
     (film.audience.seats.filter(s=>!s.epoch||s.until>now).length<33||film.audience.seats.some(s=>s.epoch===g.epoch))){
    audience=arrive(film.audience,g.epoch,person.callsign,peer.id,event,now);
  }
  if((!fresh.length&&!audience)||!h.server&&!fresh.every(e=>h.channels.some(c=>c.id===e.channel&&canRead(g.role,c))))return state;
  let seq=Math.max(h.seq+1,now);
  let updates=h;
  const grant={...g,chat:fresh.at(-1)?.id??g.chat,...(audience?{lastPulse:event!.seq}:{})};
  // Подтверждаем и устаревшие действия, чтобы они не задержали следующие сообщения.
  if(fresh.length)delete grant.declined;
  for(const e of fresh){
    seq++;
    const move=e.move;
    const access=rights(updates,grant);
    const mine=!!move&&"id" in move&&updates.book?.some(row=>row.id===move.id&&row.by===peer.id)&&
      access.allow.includes(updates.forum?.polls.some(p=>p.id===move.id)?"poll":"tasks");
    const topicDelete=move?.kind==="delete"&&updates.forum?.topics.some(t=>t.id===move.id);
    if(h.server){
      try{
        const result=serverEntry(updates,grant,e,seq,person.callsign);
        if(!e.srv&&result.posts===updates.posts)grant.declined=e.id;
        if(e.srv?.type==="schedule")checkServer({...result,seq});
        updates=result;
      }
      catch{grant.declined=e.id;}
    }else if(e.srv){
      grant.declined=e.id;
    }else if(e.control){
      try{updates=receiveControl({...updates,seq},owner,grant,e);}
      catch{grant.declined=e.id;}
    }else if(h.group&&!permitted(access,topicDelete?{...e,move:{kind:"lock",id:move.id,value:true}}:e,!!mine)){
      grant.declined=e.id;
    }else if(h.group&&publication(e)&&moderate(updates,grant,e,seq)){
      updates=record({...updates,seq},{action:"spam",actor:owner.id,target:g.id,until:grant.pause!.until});
      grant.declined=e.id;
    }else if(e.move){
      try{
        updates=changeForum({...updates,seq},e.channel,e.move,peer.id,g.role==="moderator"?"moderator":"writer");
        const event=moderation(e.move);
        if(event)updates=record(updates,{actor:peer.id,...event});
      }catch{grant.declined=e.id;}
    }else if(writable(updates.forum,e.channel,e.topic??0)){
      const post={id:seq,channel:e.channel,text:e.text,author:person.callsign,sender:peer.id,...(e.topic?{topic:e.topic}:{})};
      updates={...updates,posts:[...updates.posts,post]};
    }else grant.declined=e.id;
    if(grant.declined===e.id)updates=record({...updates,seq},{action:"denied",actor:peer.id});
  }
  const next={...updates,seq,...(film&&audience?{cinema:{...film,audience}}:{}),
    members:updates.members.map(m=>m===g?grant:m)};
  return checkedStore({...state,hosted:[...state.hosted.filter(x=>x!==h),reconcileServer(reconcile(next))]});
}
