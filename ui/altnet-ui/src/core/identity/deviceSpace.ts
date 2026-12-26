/** Реплика открытой карточки. В пакет попадает только разрешённая часть данных. */
import {acceptJournal,journalPage,journalView,pruneJournal,type JournalState,type JournalPeer,type JournalPage} from "./deviceJournal";
import {acceptCinema,cinemaPage,cinemaView,pruneCinema,type CinemaState,type CinemaPeer,type CinemaPage} from "./deviceCinema";
import {albumStorage,albumView,acceptAlbum,type AlbumState,type AlbumPeer,type AlbumPage} from "./deviceAlbum";
import {libraryStorage,libraryView,acceptLibrary,type LibraryState,type LibraryPage,type LibraryPeer} from "./deviceLibrary";
import {activeResponses,type StoryState,liveMoments,type Moments,dialogView,checkLine,checkPrefs,type Preferences,type Line} from "./dialog";
import {contentView,fileStorage,receiveContent,type ContentState,type Extra,type Progress} from "./deviceContent";
import {digest,fields,random,requireValue} from "./accountCrypto";
import type {Profile} from "./accountRoster";
import {communityData,type AccountSession} from "./account";
import {checkLetter,validId} from "../mail/letter";
import {checkConfig,checkDraft,defaults,type Editing,type Settings} from "../mail/organizer";
import type {MailBook,Row} from "../mail/mailbox";

export type SpaceStore=Pick<Storage,"getItem"|"setItem">&Partial<Pick<Storage,"removeItem">>;
export type Looks={appearance:"pulse"|"folio";accent:"default"|"amber"|"blue"|"violet"|"mint"};
export type ChatLine={id:string;contact:string;device:string;sent:boolean;text:string;expires:number;note:boolean};
export const changeEvent="altnet:private-replica";
const prefs=["theme","density","pane","pages","snippets","hover","group","sort","advance","readAfter","undo","hotkeys",
  "sendArchive","font","size","markup","autosave","quote","quick","signature","replySignature","signatures","templates",
  "boxes","primary","tags"] as const;
type Options=Pick<Settings,typeof prefs[number]>;
type Item={k:string;n:number;by:string;value:Row|Editing|ChatLine|Line|Preferences|Options|Looks|null};
type Peer=Progress&JournalPeer&CinemaPeer&{album?:AlbumPeer;shelf?:LibraryPeer;epoch:string;through:number;ack:number;want:boolean;rev:number;login:number;read:number};
export type Stamp={name:string;id:string;png:string;favorite?:boolean};
export type Space=StoryState&JournalState&CinemaState&{emoji?:import("./emoji").EmojiPrefs}&AlbumState&LibraryState&ContentState&{moments?:Moments;stamps?:Stamp[];v:1;rev:number;epoch:string;enabled:boolean;login:number;clock:number;paused?:string[];records:Record<string,Item>;peers:Record<string,Peer>};
type Page={journal?:JournalPage;cinema?:CinemaPage;album?:AlbumPage;shelf?:LibraryPage;extra?:Extra;forRev:number;rev:number;epoch:string;enabled:boolean;login:number;forEpoch:string;ack:number;after:number;changes:Item[]};
const fresh=():Space=>({v:1,rev:0,epoch:random(),enabled:false,login:0,clock:0,records:{},peers:{}});
const blank=():Peer=>({epoch:"",through:0,ack:0,want:false,rev:0,login:0,read:0});
const isSeq=(n:number)=>Number.isSafeInteger(n)&&n>=0&&n<2**48;
const id=(s:string)=>typeof s==="string"&&/^[\w-]{43}$/.test(s);
const eq=(a:unknown,b:unknown)=>JSON.stringify(a)===JSON.stringify(b);
const size=(x:unknown)=>new TextEncoder().encode(JSON.stringify(x)).length;
const options=(s:Settings)=>Object.fromEntries(prefs.map(k=>[k,s[k]])) as Options;
const fail="Проверьте пакет истории устройств.";
const big="История слишком велика для синхронизации. Данные на устройстве сохранены.";
function validItem(x:Item){
  fields(x,["k","n","by","value"]);
  requireValue(validId(x.by)&&isSeq(x.n)&&x.n>0&&typeof x.k==="string"&&size(x)<106000,fail);
  const k=x.k,v=x.value;
  if(k.startsWith("dialog:"))checkLine(k,x.by,v as Line);
  else if(k.startsWith("style:"))checkPrefs(k,v as Preferences);
  else if(k==="look"){
    fields(v,["appearance","accent"]);
    const l=v as Looks;
    requireValue(["pulse","folio"].includes(l.appearance)&&["default","amber","blue","violet","mint"].includes(l.accent),fail);
  }else if(k==="options"){
    fields(v,[...prefs]);checkConfig({...defaults(),...v as Options});
  }else if(k.startsWith("draft:")){
    requireValue(/^draft:[a-zA-Z0-9_-]{1,64}$/.test(k),fail);
    if(v===null)return;
    const d=v as Editing;
    requireValue(d.key===k.slice(6)&&Number.isSafeInteger(d.updated)&&
      Object.keys(d).every(t=>["address","device","subject","text","key","updated","reply","from","boundId"].includes(t)),fail);
    checkDraft(d);
  }else if(k.startsWith("mail:")){
    requireValue(validId(k.slice(5)),fail);
    if(v===null)return;
    const r=v as Row;
    checkLetter(r);
    requireValue(Object.keys(r).every(t=>["id","issuer","device","read","sent","expires","delivered","via","subject","text","files","folder","star","important","until","labels"].includes(t))&&
      r.id===k.slice(5)&&validId(r.issuer)&&validId(r.device)&&typeof r.sent==="boolean"&&typeof r.read==="boolean"&&Number.isSafeInteger(r.expires)&&
      (r.delivered===undefined||r.sent&&r.delivered===true)&&[undefined,"normal","trash","archive","spam"].includes(r.folder)&&
      [r.star,r.important].every(b=>b===undefined||typeof b==="boolean")&&(r.until===undefined||Number.isSafeInteger(r.until))&&
      (r.labels===undefined||Array.isArray(r.labels)&&r.labels.length<=100&&r.labels.every(l=>typeof l==="string"&&l.length<=64)),fail);
  }else{
    fields(v,["id","contact","device","sent","text","expires","note"]);
    const c=v as ChatLine;
    requireValue(validId(c.id)&&k==="dm:"+c.id&&validId(c.contact)&&validId(c.device)&&typeof c.text==="string"&&
      size(c.text)<=600&&!/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u.test(c.text)&&typeof c.sent==="boolean"&&typeof c.note==="boolean"&&
      Number.isSafeInteger(c.expires)&&c.expires<=Date.now()+9*86400000,fail);
  }
}
function put(s:Space,by:string,k:string,value:Item["value"]){
  const old=s.records[k];
  if(eq(old?.value,value))return;
  const item={k,by,n:++s.clock,value};
  validItem(item);
  s.records[k]=item;
}
export function collectMail(s:Space,device:string,book:MailBook,previous?:MailBook){
  if(!s.enabled){
    // Пока обмен приостановлен, запоминаем только ключи изменённых старых записей.
    if(previous&&Object.keys(s.records).length){
      const changed=new Set(s.paused);
      const rows=new Map(book.rows.map(r=>[r.id,r])),drafts=new Map(book.drafts.map(d=>[d.key,d]));
      for(const row of previous.rows)if(s.records["mail:"+row.id]&&!eq(row,rows.get(row.id)))changed.add("mail:"+row.id);
      for(const d of previous.drafts)if(s.records["draft:"+d.key]&&!eq(d,drafts.get(d.key)))changed.add("draft:"+d.key);
      if(!eq(options(book.settings),options(previous.settings)))changed.add("options");
      if(changed.size)s.paused=[...changed];
    }
    return;
  }
  if(s.paused){
    for(const k of s.paused){
      if(k==="options")put(s,device,k,options(book.settings));
      else if(k.startsWith("mail:"))put(s,device,k,book.rows.find(r=>r.id===k.slice(5))??null);
      else if(k.startsWith("draft:"))put(s,device,k,book.drafts.find(d=>d.key===k.slice(6))??null);
    }
    delete s.paused;
  }
  const oldRows=new Map(previous?.rows.map(r=>[r.id,r])),oldDrafts=new Map(previous?.drafts.map(d=>[d.key,d]));
  for(const row of book.rows)if(!previous||oldRows.get(row.id)!==row){
    const k="mail:"+row.id;
    if(previous||!s.records[k])put(s,device,k,row);
  }
  for(const d of book.drafts)if(!previous||oldDrafts.get(d.key)!==d){
    const k="draft:"+d.key;
    if(previous||!s.records[k])put(s,device,k,d);
  }
  for(const r of previous?.rows??[])if(!book.rows.some(x=>x.id===r.id))put(s,device,"mail:"+r.id,null);
  for(const d of previous?.drafts??[])if(!book.drafts.some(x=>x.key===d.key))put(s,device,"draft:"+d.key,null);
  if(previous?!eq(options(book.settings),options(previous.settings)):!s.records.options&&!eq(options(book.settings),options(defaults())))
    put(s,device,"options",options(book.settings));
}
export function mergeMail(s:Space,book:MailBook){
  if(!s.enabled)return book;
  const rows=new Map(book.rows.map(r=>[r.id,r])),drafts=new Map(book.drafts.map(d=>[d.key,d]));
  const deleted={...book.deleted},copies=new Set(book.copies);
  for(const {k,value} of Object.values(s.records)){
    if(k.startsWith("mail:")){
      const key=k.slice(5);
      if(!value){deleted[key]=rows.get(key)?.expires??deleted[key]??0;rows.delete(key);copies.delete(key);}
      else if(!deleted[key]){if(!rows.has(key))copies.add(key);rows.set(key,value as Row);}
    }else if(k.startsWith("draft:")){
      const key=k.slice(6);
      if(!value)drafts.delete(key);
      else if(!book.plans.some(p=>p.draft.key===key))drafts.set(key,value as Editing);
    }
  }
  const settings={...book.settings,...s.records.options?.value as Options};
  // Фильтры и действия остаются локальными. Не ломаем ссылки местных правил на ярлыки.
  for(const t of book.settings.tags)if(book.settings.rules.some(r=>r.label===t.key)&&!settings.tags.some(x=>x.key===t.key))
    settings.tags=[...settings.tags,t];
  const next={...book,...(copies.size||book.copies?{copies:[...copies]}:{}),rows:[...rows.values()].sort((a,b)=>b.expires-a.expires),drafts:[...drafts.values()],settings,deleted};
  return eq(next,book)?book:next;
}
export function captureChat(s:Space,device:string,lines:ChatLine[]){
  if(s.enabled)for(const l of lines)if(l.expires>Date.now()&&!s.records["dm:"+l.id])put(s,device,"dm:"+l.id,l);
}
export function captureLook(s:Space,device:string,value:Looks){
  if(s.enabled)put(s,device,"look",value);
}
export function viewSpace(s:Space,device?:string,active?:(by:string)=>boolean){
  return {...journalView(s,device,active),...cinemaView(s,device,active),cacheStories:!!s.cacheStories,offlineStories:s.offlineStories??{},...albumView(s,active),...libraryView(s,active),responses:activeResponses(s),hiddenStories:s.hiddenStories??[],viewedStories:s.viewedStories??{},emoji:s.emoji,moments:liveMoments(s),stamps:s.stamps,...dialogView(s,device),...contentView(s,device,active),enabled:s.enabled,login:s.login,look:s.enabled?s.records.look?.value as Looks|undefined:undefined,
    peers:s.peers,lines:s.enabled?Object.values(s.records).filter(x=>x.k.startsWith("dm:")).map(x=>x.value as ChatLine)
      .filter(x=>x.expires>Date.now()):[],count:Object.keys(s.records).length};
}
export function page(s:Space,device:string,target:string,budget=112000):Page{
  const p=s.peers[target]??blank();
  const data:Page={forRev:p.rev,rev:s.rev,epoch:s.epoch,enabled:s.enabled,login:s.login,forEpoch:p.epoch,ack:p.through,after:p.ack,changes:[]};
  if(s.enabled&&p.want&&!s.paused){
    let left=budget;
    for(const x of Object.values(s.records).filter(e=>e.by===device&&e.n>p.ack).sort((a,b)=>a.n-b.n)){
      const cost=size(x)+1;
      if(left<cost){requireValue(data.changes.length>0,big);break;}
      data.changes.push(x);left-=cost;
    }
  }
  return data;
}
export async function fullPage(replica:Awaited<ReturnType<typeof space>>,target:string,budget:number){
  const {s,device,files}=replica;
  const data=page(s,device,target,budget);
  if(s.enabled&&s.media&&!s.paused)data.extra=await files.extra(device,s.peers[target]??blank(),budget-size(data.changes),target);
  const shelf=await replica.library.outgoing(target,Math.min(budget+500,127000)-size(data));
  if(shelf)data.shelf=shelf;
  const album=await replica.album.outgoing(target,Math.min(budget+800,127500)-size(data));
  if(album)data.album=album;
  const cinema=cinemaPage(s,target,replica.profile,Math.min(budget+1000,127800)-size(data));
  if(cinema)data.cinema=cinema;
  const journal=journalPage(s,target,replica.profile,Math.min(budget+1200,127950)-size(data));
  if(journal)data.journal=journal;
  return data;
}
export function accept(s:Space,by:string,input:unknown,profile:Profile="anon"){
  fields(input,["forRev","rev","epoch","enabled","login","forEpoch","ack","after","changes",...(input&&typeof input==="object"&&"journal" in input?["journal"]:[]),...(input&&typeof input==="object"&&"cinema" in input?["cinema"]:[]),...(input&&typeof input==="object"&&"album" in input?["album"]:[]),...(input&&typeof input==="object"&&"extra" in input?["extra"]:[]),...(input&&typeof input==="object"&&"shelf" in input?["shelf"]:[])]);
  const q=input as Page;
  requireValue(id(q.epoch)&&(q.forEpoch===""||id(q.forEpoch))&&[q.forRev,q.rev,q.after,q.ack].every(isSeq)&&
    Number.isSafeInteger(q.login)&&q.login>=0&&q.login<Date.now()+5*60000&&typeof q.enabled==="boolean"&&
    Array.isArray(q.changes)&&size(q)<128000&&(q.enabled||!q.changes.length)&&validId(by),fail);
  const old=s.peers[by]??blank();
  const p={...old};
  if(p.epoch!==q.epoch){
    if(old.epoch&&q.login<=old.login)return;
    p.epoch=q.epoch;p.through=0;p.ack=0;p.rev=0;p.got=0;p.seen=0;delete p.films;delete p.screen;delete p.remoteCues;delete p.cueAck;delete p.album;delete s.albums?.[by];delete p.shelf;delete s.mirrors?.[by];
  }
  if(q.rev<p.rev)return;
  if(q.rev>p.rev){delete p.films;delete p.remoteCues;delete p.cueAck;}
  p.media=!!q.extra&&q.enabled;
  p.rev=q.rev;p.login=Math.max(p.login,q.login);p.want=q.enabled;
  if(!q.album||!p.media){delete p.album;delete s.albums?.[by];}
  if(!q.shelf||!q.extra||!q.enabled){delete p.shelf;delete s.mirrors?.[by];}
  if(q.journal!==undefined)requireValue(q.enabled,fail);
  acceptJournal(s,p,q.journal,profile,q.forEpoch===s.epoch&&q.forRev===s.rev);
  if(q.cinema!==undefined)requireValue(q.enabled,fail);
  acceptCinema(s,p,q.cinema,profile,q.forEpoch===s.epoch&&q.forRev===s.rev);
  if(q.forEpoch===s.epoch&&q.forRev===s.rev){
    requireValue(q.ack<=s.clock,fail);
    p.ack=Math.max(p.ack,q.ack);
    if(s.enabled&&s.media&&q.enabled&&q.extra)receiveContent(s,p,by,q.extra);
    if(s.enabled&&s.media&&s.albumSync&&p.media&&q.album&&!s.paused)p.album=acceptAlbum(s,by,q.album,profile);
    if(s.enabled&&s.media&&s.library&&p.media&&q.shelf)p.shelf=acceptLibrary(s,by,q.shelf);
    if(s.enabled&&q.after<=p.through){
      let last=q.after;
      for(const row of q.changes){
        validItem(row);
        requireValue(row.by===by&&row.n>last,fail);
        last=row.n;
        if(last<=p.through)continue;
        const prior=s.records[row.k];
        const tombstone=row.k.startsWith("mail:")&&(prior?.value===null||row.value===null);
        if(!prior||(tombstone?row.value===null:row.n>prior.n||row.n===prior.n&&row.by>prior.by))
          s.records[row.k]=row;
        s.clock=Math.max(s.clock,last);
        p.through=last;
      }
    }
  }
  s.peers[by]=p;
}
export async function space(session:AccountSession,profile:Profile,store:SpaceStore|undefined,guard:()=>void){
  const owner=session.personas[profile].id,device=session.deviceIds[profile];
  const key="altnet.device-space.v1."+await digest(profile+"|"+owner+"|"+device);
  guard();
  const raw=store?.getItem(key)??null;
  const s:Space=raw===null?fresh():JSON.parse(await communityData(session,profile,"read",raw,"device-space"));
  guard();
  requireValue(s.v===1&&id(s.epoch)&&isSeq(s.clock)&&s.peers&&s.records,fail);
  const initial=JSON.stringify(s),enabled=s.enabled;
  for(const [k,item] of Object.entries(s.records))if(k.startsWith("dm:")&&(item.value as ChatLine).expires<=Date.now())delete s.records[k];
  function check(){guard();album.check();requireValue(!store||store.getItem(key)===raw,"История устройств изменилась. Повторите обмен.");}
  const priorJournal=!!s.journalSync;
  const priorVideo=!!s.videoSync;
  const sync=s.albumSync,album=albumStorage(session,profile,store,guard,key,s);
  const lib=s.library,library=libraryStorage(session,profile,store,guard,key,s);
  const media=s.media,files=fileStorage(session,profile,store,guard,key,s);
  return {s,device,profile,files,library,album,exists:raw!==null,check,async save(){
    if(!s.enabled||!s.media)delete s.albumSync;
    pruneJournal(s,profile);
    pruneCinema(s,profile);
    if(priorJournal!==!!s.journalSync||priorVideo!==!!s.videoSync||!!sync!==!!s.albumSync||enabled!==s.enabled||!!media!==!!s.media||!!lib!==!!s.library){
      s.rev++;
      for(const peer of Object.values(s.peers))if(peer.films)peer.films.ack=0;
    }
    library.prune();album.prune();
    files.prune();
    if(s.moments)s.moments=liveMoments(s);
    for(const [k,t] of Object.entries(s.pinUntil??{}))if(t<=Date.now())delete s.pinUntil![k];
    for(const [k,v] of Object.entries(s.offlineStories??{}))
      if(v.expires<=Date.now()||v.issued!==s.moments?.[k]?.issued)delete s.offlineStories![k];
    if(s.responses)s.responses=activeResponses(s);
    if(s.viewedStories)for(const k of Object.keys(s.viewedStories))if(!s.moments?.[k])delete s.viewedStories[k];
    const body=JSON.stringify(s);
    if(body===initial&&raw!==null)return;
    requireValue(store&&size(s)<=2200000,big);
    check();
    await files.flush();await library.flush();await album.flush();
    const sealed=await communityData(session,profile,"write",body,"device-space");
    check();
    store.setItem(key,sealed);
    await files.clean();await library.clean();await album.clean();
    if(typeof window!=="undefined"&&typeof CustomEvent==="function")window.dispatchEvent(new CustomEvent(changeEvent));
  }};
}
