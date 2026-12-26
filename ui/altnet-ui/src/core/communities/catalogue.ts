import {boundedText,fields,fingerprint,keypair,readUnverified,requireValue,sign,verify,type SecretKey} from "../identity/accountCrypto";
import type {Profile} from "../identity/accountRoster";
import {showcase,type Selection} from "../identity/profileShowcase";
import type {ReputationEntry} from "../identity/reputation";
import {discussionView,publicNotes,receivedNotes,visibleRoots,type Discussion,type NoteRow,type TalkLink,type TalkState} from "./discussion";
import {readWave,waveItems,type WaveList} from "./waveList";
import {maintainVideos,purgeVideos,receivedVideos,unlinkVideos,videoSources,videoToken,visibleVideo,
  type Edition,type LibraryView,type VideoArchive,type VideoRecord} from "./videoEditions";
import {readAnnouncement} from "./directory";

// Только выбранные открытые записи. Не передаём карточку контакта, ключи
// устройств, маршруты, историю, личные отметки или сам запрос.
const type="altnet-discovery-listing-v1+jws";
const day=86400000, ttl=3*day, skew=120000;
export type Listing={profile:Profile;publisher:string;issued:number;alias:string;items:Selection[];wave?:WaveList};
function active(ad:Listing){return !!(ad.items.length||ad.wave);}
export function advertised(ad:Listing){return [...ad.items,...waveItems(ad.wave)];}
type RecordRow={token:string;ad:Listing;via:string};
type Link=TalkLink&{peer:string;last:number;paused?:boolean;hash?:string;sent:{key:string;issued:number;at:number}[]};
export type Index=Discussion&VideoArchive&{renewUntil?:number;key?:SecretKey;mine?:RecordRow;rows:RecordRow[];links:Link[];water:{peer:string;seq:number}[]};
export type CatalogueBatch={kind:"discovery";tag:string;seq:number;epoch:1;hello:boolean;end:boolean;ads:string[];talk?:boolean;posts?:string[]};
export type PublicSource=Listing&{id:string;films?:Edition[];art?:import("./videoEditions").ChannelArt};
export type NetworkView=TalkState&LibraryView&{renewUntil?:number;sources:PublicSource[];own?:PublicSource;links:string[];pending:number};
export const emptyIndex=():Index=>({rows:[],links:[],water:[]});
export function parseBatch(raw:unknown):CatalogueBatch{
  const social=!!raw&&typeof raw==="object"&&Object.hasOwn(raw,"talk");
  fields(raw,["kind","tag","seq","epoch","hello","end","ads",...(social?["talk","posts"]:[])]);
  requireValue(raw.kind==="discovery"&&typeof raw.tag==="string"&&/^c[a-f0-9]{15}$/.test(raw.tag)&&raw.epoch===1&&
    typeof raw.seq==="number"&&Number.isSafeInteger(raw.seq)&&raw.seq>0&&typeof raw.hello==="boolean"&&typeof raw.end==="boolean"&&
    !(raw.hello&&raw.end)&&Array.isArray(raw.ads)&&raw.ads.length<=8&&(!raw.end||!raw.ads.length)&&
    raw.ads.every(t=>typeof t==="string"&&(t.length<=3200||t.length<=11200&&videoToken(t)))&&new Set(raw.ads).size===raw.ads.length&&raw.ads.join("").length<=18000);
  if(social)requireValue(typeof raw.talk==="boolean"&&!raw.end&&Array.isArray(raw.posts)&&raw.posts.length<=4&&
    (raw.talk&&!raw.hello||!raw.posts.length)&&raw.posts.every(t=>typeof t==="string"&&t.length<=3200)&&
    raw.posts.join("").length+raw.ads.join("").length<=18000);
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
  const extended=!!raw&&typeof raw==="object"&&Object.hasOwn(raw,"wave");
  fields(raw,["publisher","profile","issued","alias","items",...(extended?["wave"]:[])]);
  requireValue(raw.profile===profile&&typeof raw.publisher==="string"&&typeof raw.issued==="number"&&Number.isSafeInteger(raw.issued)&&
    raw.issued<=now+skew&&raw.issued>now-ttl&&Array.isArray(raw.items));
  const checked=await verify(type,token,raw.publisher);
  requireValue(JSON.stringify(checked)===JSON.stringify(raw));
  const wave=extended?readWave(raw.wave):undefined;
  if(raw.items.length||wave)boundedText(raw.alias,32,"Подпись каталога");else requireValue(raw.alias==="");
  return {publisher:raw.publisher,profile,alias:raw.alias,issued:raw.issued,items:checkedItems(raw.items),...(wave?{wave}:{})};
}
export async function announce(index:Index,profile:Profile,alias:string,items:Selection[],now=Date.now(),wave?:WaveList){
  const key=index.key??await keypair();
  const issued=Math.max(now,(index.mine?.ad.issued??0)+1);
  const token=await sign(type,{publisher:key.x,profile,issued,alias:items.length||wave?alias.trim():"",items:checkedItems(items),...(wave?{wave:readWave(wave)}:{})},key);
  requireValue(token.length<=3200,"Подборка слишком велика для объявления.");
  index.mine={token,ad:await inspectListing(profile,token,now),via:""};
  index.key=key;
}
export function purge(index:Index,now=Date.now()){
  purgeVideos(index,now);
  index.rows=index.rows.filter(r=>r.ad.issued>now-ttl&&r.ad.issued<=now+skew);
  if(index.notes)index.notes=index.notes.filter(n=>n.body.issued>now-ttl&&n.body.issued<=now+skew);
  if(index.renewUntil&&index.renewUntil<=now)delete index.renewUntil;
  index.water=index.water.filter(w=>w.seq>now-ttl);
  for(const l of index.links)l.sent=l.sent.filter(s=>s.issued>now-ttl);
}
export function connectIndex(index:Index,peer:string,end:boolean){
  requireValue(/^[0-9a-f]{64}:[0-9a-f]{64}$/.test(peer));
  if(end){
    unlinkVideos(index,peer);
    if(index.notes)index.notes=index.notes.filter(n=>n.via!==peer||!n.body.text);
    index.links=index.links.filter(l=>l.peer!==peer);
    index.rows=index.rows.filter(r=>r.via!==peer||!active(r.ad));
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
  const videos=p.ads.filter(videoToken);
  requireValue(!videos.length||videos.length===p.ads.length&&!p.posts?.length);
  const films=videos.length?await receivedVideos(index,profile,peer,videos,now):index.films;
  const incoming=await Promise.all((videos.length?[]:p.ads).map(async token=>({token,ad:await inspectListing(profile,token,now),via:peer})));
  requireValue(new Set(incoming.map(r=>r.ad.publisher)).size===incoming.length);
  const next=index.rows.slice();
  for(const row of incoming){
    if(row.ad.publisher===index.key?.x)continue;
    const i=next.findIndex(r=>r.ad.publisher===row.ad.publisher);
    if(i>=0){
      const old=next[i];
      if(row.ad.issued<=old.ad.issued)continue;
      if(old.via!==peer&&next.filter(r=>r.via===peer).length>=32&&active(row.ad))continue;
      next[i]=row;
    }else if(next.length<128&&next.filter(r=>r.via===peer).length<32)next.push(row);
  }
  if(index.talk&&p.posts?.length){
    const roots=visibleRoots({...index,rows:next},[],now);
    index.notes=await receivedNotes(index,profile,peer,p.posts,roots,now);
  }
  if(films)index.films=films;
  if(p.end)unlinkVideos(index,peer);
  if(p.hello||p.end){
    link.sent=[];link.paused=p.end;link.notify=p.hello&&!!index.talk;
  }
  if(p.end&&index.notes)index.notes=index.notes.filter(n=>n.via!==peer||!n.body.text);
  if(p.talk!==undefined||p.end||p.hello){
    if(link.remote!==!!p.talk&&p.talk)link.sent=[];
    link.remote=!!p.talk;
  }
  index.rows=p.end?next.filter(r=>r.via!==peer||!active(r.ad)):next;
  index.water=[{peer,seq:p.seq},...index.water.filter(w=>w.peer!==peer)].slice(0,32);
  return true;
}
function allowed(row:RecordRow,marks:ReputationEntry[]){
  return !active(row.ad)||!marks.some(m=>m.mark!=="trusted"&&(m.id===row.via.slice(0,64)||advertised(row.ad).some(it=>it.cid===m.id)));
}
function candidates(index:Index,link:Link,marks:ReputationEntry[],now:number){
  if(link.paused)return [];
  return [index.mine,...index.rows].filter((r):r is RecordRow=>!!r&&r.via!==link.peer&&r.ad.issued>now-ttl&&
    r.ad.issued<=now+skew&&allowed(r,marks)&&!link.sent.some(s=>s.key===r.ad.publisher&&s.issued===r.ad.issued&&s.at>now-day/2))
    .sort((a,b)=>Number(active(a.ad))-Number(active(b.ad))||b.ad.issued-a.ad.issued);
}
function batchRows(index:Index,link:Link,marks:ReputationEntry[],now:number){
  const ads=candidates(index,link,marks,now);
  const notes=link.last&&link.remote&&!link.paused?publicNotes(index,marks,now).filter(n=>n.via!==link.peer&&
    !link.sent.some(s=>s.key===n.key&&s.issued===n.body.issued&&s.at>now-day/2))
    .sort((a,b)=>Number(!!a.body.text)-Number(!!b.body.text)||a.body.issued-b.body.issued):[];
  // Старый клиент отвергнет объявление с новым полем целиком. Обычные
  // объявления, отзывы и комментарии не связываем с ним в одном пакете.
  const plain=ads.filter(row=>!row.ad.wave);
  // Отдельные пакеты сохраняют работоспособность старых карточек и AltWave.
  const films=link.paused?[]:(index.films??[]).filter(r=>r.via!==link.peer&&r.body.issued>now-ttl&&
    (!(r.body.video||r.body.art)||visibleVideo(r,marks,now))&&
    !link.sent.some(s=>s.key===r.key&&s.issued===r.body.issued&&s.at>now-day/2))
    .sort((a,b)=>Number(!!(a.body.video||a.body.art))-Number(!!(b.body.video||b.body.art))||b.body.issued-a.body.issued);
  if(films.length&&(!(films[0].body.video||films[0].body.art)||!ads.length)){
    // Оформление поставляется отдельным пакетом для совместимости с первыми видеоканалами.
    const first=films[0].body;
    const brand=first.cid==="channel";
    // A new viewer cannot use artwork until at least one signed edition arrives.
    // Send the pinned or newest playable item first. Never delay a withdrawal.
    if(first.art){
      const available=films.filter(f=>f.body.video);
      const same=available.filter(f=>f.body.publisher===first.publisher);
      const sent=index.films?.some(f=>f.body.publisher===first.publisher&&f.body.video&&
        link.sent.some(s=>s.key===f.key&&s.at>now-day/2));
      if(same.length&&!sent){
        const lead=same.find(f=>f.body.cid===first.art?.featured)??same[0];
        return {ads:[],notes:[],films:[lead,...available.filter(f=>f!==lead)]};
      }
    }
    return {ads:[],notes:[],films:films.filter(f=>(f.body.cid==="channel")===brand)};
  }
  return {ads:plain.length?plain:ads,notes:films.length?[]:notes,films:[]};
}
export function ready(index:Index,peer:string,marks:ReputationEntry[],now=Date.now()){
  const link=index.links.find(l=>l.peer===peer);
  if(!link||link.paused)return false;
  if(link.notify)return true;
  const {ads,notes,films}=batchRows(index,link,marks,now);
  return !!(ads.length||notes.length||films.length);
}
export function prepareBatch(index:Index,peer:string,tag:string,marks:ReputationEntry[],end=false,now=Date.now(),handshake=false){
  const link=index.links.find(l=>l.peer===peer);
  requireValue(link);
  const rows:RecordRow[]=[],posts:NoteRow[]=[],videos:VideoRecord[]=[];
  if(!end&&!handshake){
    const {ads,notes,films}=batchRows(index,link,marks,now);
    let room=18000;
    for(const f of films){
      if(videos.length===8||f.token.length>room)break;
      videos.push(f);room-=f.token.length;
    }
    for(const r of ads){
      if(rows.length===(notes.length?5:8)||r.token.length>room)break;
      rows.push(r);room-=r.token.length;
    }
    for(const n of notes){
      if(posts.length===4||n.token.length>room)break;
      posts.push(n);room-=n.token.length;
    }
  }
  const talk=!end&&(index.talk||link.advertised)?{talk:!!index.talk,posts:posts.map(n=>n.token)}:{};
  const packet=parseBatch({kind:"discovery",tag,seq:Math.max(now,link.last+1),epoch:1,hello:!link.last&&!end,end,ads:[...rows,...videos].map(r=>r.token),...talk});
  return {packet,accept:()=>{
    link.last=packet.seq;link.notify=false;link.advertised=!!packet.talk;
    const sent=[...rows.map(r=>({key:r.ad.publisher,issued:r.ad.issued,at:now})),
      ...videos.map(v=>({key:v.key,issued:v.body.issued,at:now})),
      ...posts.map(n=>({key:n.key,issued:n.body.issued,at:now}))];
    link.sent=[...sent,...link.sent.filter(s=>!sent.some(r=>r.key===s.key))].slice(0,401);
  }};
}

export function maintain(index:Index,profile:Profile,primary:boolean,items:Selection[],marks:ReputationEntry[],now=Date.now()){
  if(index.films?.length)return maintainVideos(index,profile,primary,marks,now).then(()=>
    maintainListing(index,profile,primary,items,marks,now));
  return maintainListing(index,profile,primary,items,marks,now);
}
function maintainListing(index:Index,profile:Profile,primary:boolean,items:Selection[],marks:ReputationEntry[],now:number){
  const ad=index.mine?.ad;
  if(!ad||!active(ad))return;
  if(!primary||ad.items.some(a=>!items.some(b=>a.cid===b.cid&&a.title===b.title))||
    advertised(ad).some(a=>marks.some(m=>m.id===a.cid&&m.mark!=="trusted"))){
    delete index.renewUntil;
    return announce(index,profile,"",[],now);
  }
  // Разрешение на продление не воскрешает уже истёкшее объявление.
  if(index.renewUntil&&index.renewUntil>now&&ad.issued>now-ttl&&ad.issued<=now-2*day)
    return announce(index,profile,ad.alias,ad.items,now,ad.wave);
}
export async function networkView(index:Index,marks:ReputationEntry[],now=Date.now()):Promise<NetworkView>{
  const expose=async(r:RecordRow)=>({...r.ad,id:await fingerprint(r.ad.publisher)});
  const sources=await Promise.all(index.rows.filter(r=>active(r.ad)&&allowed(r,marks)&&r.ad.issued>now-ttl)
    .map(async r=>({...await expose(r),items:advertised(r.ad)})));
  const own=index.mine&&index.mine.ad.issued>now-ttl&&active(index.mine.ad)?await expose(index.mine):undefined;
  const pending=index.links.filter(l=>ready(index,l.peer,marks,now)).length;
  return {...discussionView(index,marks,now),...videoSources(index,sources,marks,now),renewUntil:own?index.renewUntil:undefined,sources,own,links:index.links.map(l=>l.peer),pending};
}
