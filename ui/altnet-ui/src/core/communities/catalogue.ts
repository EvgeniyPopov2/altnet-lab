import {boundedText,fields,fingerprint,keypair,readUnverified,requireValue,sign,verify,type SecretKey} from "../identity/accountCrypto";
import type {Profile} from "../identity/accountRoster";
import {showcase,type Selection} from "../identity/profileShowcase";
import type {ReputationEntry} from "../identity/reputation";
import {readAnnouncement} from "./directory";

// Только выбранные открытые записи. Не передаём карточку контакта, ключи
// устройств, маршруты, историю, личные отметки или сам запрос.
const type="altnet-discovery-listing-v1+jws";
const day=86400000, ttl=3*day, skew=120000;
export type Listing={profile:Profile;publisher:string;issued:number;alias:string;items:Selection[]};
type RecordRow={token:string;ad:Listing;via:string};
type Link={peer:string;last:number;paused?:boolean;hash?:string;sent:{key:string;issued:number;at:number}[]};
export type Index={key?:SecretKey;mine?:RecordRow;rows:RecordRow[];links:Link[];water:{peer:string;seq:number}[]};
export type CatalogueBatch={kind:"discovery";tag:string;seq:number;epoch:1;hello:boolean;end:boolean;ads:string[]};
export type PublicSource=Listing&{id:string};
export type NetworkView={sources:PublicSource[];own?:PublicSource;links:string[];pending:number};
export const emptyIndex=():Index=>({rows:[],links:[],water:[]});
export function parseBatch(raw:unknown):CatalogueBatch{
  fields(raw,["kind","tag","seq","epoch","hello","end","ads"]);
  requireValue(raw.kind==="discovery"&&typeof raw.tag==="string"&&/^c[a-f0-9]{15}$/.test(raw.tag)&&raw.epoch===1&&
    typeof raw.seq==="number"&&Number.isSafeInteger(raw.seq)&&raw.seq>0&&typeof raw.hello==="boolean"&&typeof raw.end==="boolean"&&
    !(raw.hello&&raw.end)&&Array.isArray(raw.ads)&&raw.ads.length<=8&&(!raw.end||!raw.ads.length)&&
    raw.ads.every(t=>typeof t==="string"&&t.length<=3200)&&new Set(raw.ads).size===raw.ads.length&&raw.ads.join("").length<=18000);
  return raw as CatalogueBatch;
}
function checkedItems(items:Selection[]){
  const value=showcase({items,glyph:"wave",palette:"frost",bio:""});
  for(const item of value.items){
    requireValue(!/(?:https?|file|javascript|data):|\.onion\b/i.test(item.title));
    if(item.title.includes("◈1"))requireValue(!!readAnnouncement(item));
  }
  return value.items;
}
export async function inspectListing(profile:Profile,token:string,now=Date.now()):Promise<Listing>{
  requireValue(typeof token==="string"&&token.length<=3200);
  const raw=readUnverified(token);
  fields(raw,["publisher","profile","issued","alias","items"]);
  requireValue(raw.profile===profile&&typeof raw.publisher==="string"&&typeof raw.issued==="number"&&Number.isSafeInteger(raw.issued)&&
    raw.issued<=now+skew&&raw.issued>now-ttl&&Array.isArray(raw.items));
  const checked=await verify(type,token,raw.publisher);
  requireValue(JSON.stringify(checked)===JSON.stringify(raw));
  if(raw.items.length)boundedText(raw.alias,32,"Подпись каталога");else requireValue(raw.alias==="");
  return {publisher:raw.publisher,profile,alias:raw.alias,issued:raw.issued,items:checkedItems(raw.items)};
}
export async function announce(index:Index,profile:Profile,alias:string,items:Selection[],now=Date.now()){
  const key=index.key??await keypair();
  const issued=Math.max(now,(index.mine?.ad.issued??0)+1);
  const token=await sign(type,{publisher:key.x,profile,issued,alias:items.length?alias.trim():"",items:checkedItems(items)},key);
  index.mine={token,ad:await inspectListing(profile,token,now),via:""};
  index.key=key;
}
export function purge(index:Index,now=Date.now()){
  index.rows=index.rows.filter(r=>r.ad.issued>now-ttl&&r.ad.issued<=now+skew);
  index.water=index.water.filter(w=>w.seq>now-ttl);
  for(const l of index.links)l.sent=l.sent.filter(s=>s.issued>now-ttl);
}
export function connectIndex(index:Index,peer:string,end:boolean){
  requireValue(/^[0-9a-f]{64}:[0-9a-f]{64}$/.test(peer));
  if(end){
    index.links=index.links.filter(l=>l.peer!==peer);
    index.rows=index.rows.filter(r=>r.via!==peer||!r.ad.items.length);
  }else if(!index.links.some(l=>l.peer===peer)){
    requireValue(index.links.length<16,"В каталоге уже 16 соединений.");
    index.links.push({peer,last:0,sent:[]});
  }
}
export async function receiveIndex(index:Index,profile:Profile,peer:string,packet:CatalogueBatch,now=Date.now()){
  const p=parseBatch(packet);
  requireValue(p.seq<=now+skew&&p.seq>now-ttl);
  const link=index.links.find(l=>l.peer===peer);
  if(!link||link.paused&&!p.hello)return false;
  const prior=index.water.find(w=>w.peer===peer);
  if(prior&&prior.seq>=p.seq)return false;
  const incoming=await Promise.all(p.ads.map(async token=>({token,ad:await inspectListing(profile,token,now),via:peer})));
  requireValue(new Set(incoming.map(r=>r.ad.publisher)).size===incoming.length);
  const next=index.rows.slice();
  for(const row of incoming){
    if(row.ad.publisher===index.key?.x)continue;
    const i=next.findIndex(r=>r.ad.publisher===row.ad.publisher);
    if(i>=0){
      const old=next[i];
      if(row.ad.issued<=old.ad.issued)continue;
      if(old.via!==peer&&next.filter(r=>r.via===peer).length>=32&&row.ad.items.length)continue;
      next[i]=row;
    }else if(next.length<128&&next.filter(r=>r.via===peer).length<32)next.push(row);
  }
  if(p.hello||p.end){link.sent=[];link.paused=p.end;}
  index.rows=p.end?next.filter(r=>r.via!==peer||!r.ad.items.length):next;
  index.water=[{peer,seq:p.seq},...index.water.filter(w=>w.peer!==peer)].slice(0,32);
  return true;
}
function allowed(row:RecordRow,marks:ReputationEntry[]){
  return !row.ad.items.length||!marks.some(m=>m.mark!=="trusted"&&(m.id===row.via.slice(0,64)||row.ad.items.some(it=>it.cid===m.id)));
}
function candidates(index:Index,link:Link,marks:ReputationEntry[],now:number){
  if(link.paused)return [];
  return [index.mine,...index.rows].filter((r):r is RecordRow=>!!r&&r.via!==link.peer&&r.ad.issued>now-ttl&&
    r.ad.issued<=now+skew&&allowed(r,marks)&&!link.sent.some(s=>s.key===r.ad.publisher&&s.issued===r.ad.issued&&s.at>now-day/2))
    .sort((a,b)=>a.ad.items.length===0&&b.ad.items.length? -1:b.ad.items.length===0&&a.ad.items.length?1:b.ad.issued-a.ad.issued);
}
export function prepareBatch(index:Index,peer:string,tag:string,marks:ReputationEntry[],end=false,now=Date.now(),handshake=false){
  const link=index.links.find(l=>l.peer===peer);
  requireValue(link);
  const rows:RecordRow[]=[];
  if(!end&&!handshake)for(const r of candidates(index,link,marks,now)){
    if(rows.length===8||rows.reduce((s,v)=>s+v.token.length,0)+r.token.length>18000)break;
    rows.push(r);
  }
  const packet=parseBatch({kind:"discovery",tag,seq:Math.max(now,link.last+1),epoch:1,hello:!link.last&&!end,end,ads:rows.map(r=>r.token)});
  return {packet,accept:()=>{
    link.last=packet.seq;
    link.sent=[...rows.map(r=>({key:r.ad.publisher,issued:r.ad.issued,at:now})),...link.sent.filter(s=>!rows.some(r=>r.ad.publisher===s.key))].slice(0,129);
  }};
}
export async function networkView(index:Index,marks:ReputationEntry[],now=Date.now()):Promise<NetworkView>{
  const expose=async(r:RecordRow)=>({...r.ad,id:await fingerprint(r.ad.publisher)});
  const sources=await Promise.all(index.rows.filter(r=>r.ad.items.length&&allowed(r,marks)&&r.ad.issued>now-ttl).map(expose));
  const own=index.mine&&index.mine.ad.issued>now-ttl&&index.mine.ad.items.length?await expose(index.mine):undefined;
  const pending=index.links.filter(l=>candidates(index,l,marks,now).length).length;
  return {sources,own,links:index.links.map(l=>l.peer),pending};
}
