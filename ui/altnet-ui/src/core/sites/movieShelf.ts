import {editJournal,readJournal,type Journal,type JournalChange} from "./filmJournal";
import {album,type Album} from "../communities/album";
import {mediaLink} from "./mediaLinks";
import {readAnnouncement,topics,type Topic} from "../communities/directory";
import type {ContactPreview, ProfileView} from "../identity/accountService";
import type {Selection} from "../identity/profileShowcase";
import type {ReputationEntry} from "../identity/reputation";
import {parseSiteRoot} from "./siteCid";

export type MediaKind="music"|"short"|"film";
export type Clip = {cid:string; title:string; kind?:MediaKind};
export type Playlist=Album & {name:string;items:Clip[]};
export type Link={url:string;title:string};
export type Viewed = Clip & {at:number; duration:number};
export type Interests={personal:boolean;topics:Topic[];hidden:string[]};
export const initialInterests=():Interests=>({personal:true,topics:[],hidden:[]});
function interests(raw:Interests):Interests{
  const {personal,topics:choices,hidden}=raw;
  if(typeof personal!=="boolean"||!Array.isArray(choices)||choices.length>Object.keys(topics).length||
    !choices.every(t=>typeof t==="string"&&Object.hasOwn(topics,t))||new Set(choices).size!==choices.length||
    !Array.isArray(hidden)||hidden.length>256||new Set(hidden).size!==hidden.length||
    !hidden.every(id=>typeof id==="string"&&id.length<=150&&(/^[a-f0-9]{64}:c[a-f0-9]{15}$/.test(id)||parseSiteRoot(id).toString()===id)))throw Error();
  return {personal,topics:[...choices],hidden:[...hidden]};
}
export type Arrival={author:string;cid:string;at:number;read:boolean};
export type Shelf = Journal & {autoNext?:boolean;later?:Clip[];news?:Arrival[];interests?:Interests;following:string[]; saved:Clip[]; history:Viewed[]; playlists?:Playlist[]; links?:Link[]};
export type Change = JournalChange
  | {op:"autoNext";value:boolean}
  | {op:"arrival";items:{author:string;cid:string}[]}
  | {op:"readNews";items:{author:string;cid:string}[]}
  | ({op:"mix"} & Playlist)
  | ({op:"album";name:string} & Album)
  | {op:"personal";value:boolean}
  | {op:"topic";topic:Topic}
  | {op:"hide";id:string;undo?:boolean}
  | {op:"resetInterests"}
  | {op:"playlist";name:string;first?:Clip;rename?:string;remove?:boolean}
  | {op:"track";name:string;clip:Clip;move?:1|-1;remove?:boolean}
  | {op:"link";link:Link;remove?:boolean}
  | {op:"follow"; id:string; value:boolean}
  | {op:"save"; clip:Clip; value:boolean}
  | {op:"later"; clip:Clip; value:boolean}
  | {op:"watch"; clip:Viewed}
  | {op:"forget"; cid?:string; section?:"music"|"video"};
export type Listing = Clip & {channel?:ContactPreview; reason?:string; tag?:string};
export function emptyShelf():Shelf { return {following:[],saved:[],history:[]}; }

export function movieTitle(title:string) {
  return Array.from(title.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu," ").trim()).slice(0,120).join("").slice(0,120).replace(/[\uD800-\uDBFF]$/,"").trim() || "Видео AltNet";
}
function clean(clip:Clip):Clip {
  const {kind}=clip;
  if(kind!==undefined&&!(["film","music","short"] as unknown[]).includes(kind))throw Error();
  return {cid:parseSiteRoot(clip.cid).toString(),title:movieTitle(clip.title),...(kind?{kind}:{})};
}
function viewed(clip:Viewed):Viewed {
  const {at,duration}=clip;
  if(!Number.isFinite(duration)||duration<2||duration>86400||!Number.isFinite(at)||at<0||at>duration)throw Error();
  return {...clean(clip),at,duration};
}
export function readShelf(value:unknown):Shelf {
  const {following,saved,history}=value as Shelf;
  if(!Array.isArray(following)||following.length>256||!following.every(id=>typeof id==="string"&&/^[a-f0-9]{64}$/.test(id)) ||
     !Array.isArray(saved)||saved.length>200||!Array.isArray(history)||history.length>80 ||
     new Set(following).size!==following.length || new Set(saved.map(c=>c.cid)).size!==saved.length ||
     new Set(history.map(c=>c.cid)).size!==history.length)throw Error();
  const {playlists=[],links=[],later=[]}=value as Shelf;
  if(!Array.isArray(later)||later.length>200||later.some(c=>c.kind==="music")||new Set(later.map(i=>i.cid)).size!==later.length)throw Error();
  if(!Array.isArray(playlists)||playlists.length>32||!Array.isArray(links)||links.length>100)throw Error();
  let total=0;
  const lists=playlists.map(({name,items,...extra})=>{
    if(!name.trim()||name.length>48||name!==movieTitle(name)||!Array.isArray(items)||(total+=items.length)>400||
       new Set(items.map(i=>i.cid)).size!==items.length)throw Error();
    return {name,items:items.map(clean),...album(extra)};
  });
  const bookmarks=links.map(({url,title})=>({url:mediaLink(url),title:movieTitle(title)}));
  if(new Set(lists.map(t=>t.name.toLowerCase())).size!==lists.length||
    new Set(bookmarks.map(t=>t.url)).size!==bookmarks.length)throw Error();
  const news=(value as Shelf).news??[];
  if(!Array.isArray(news)||news.length>768||new Set(news.map(n=>n.author+":"+n.cid)).size!==news.length)throw Error();
  const active=new Set(following);
  const receipts=news.map(({author,cid,at,read})=>{
    if(!active.has(author)||!Number.isSafeInteger(at)||at<0||typeof read!=="boolean"||parseSiteRoot(cid).toString()!==cid)throw Error();
    return {author,cid,at,read};
  });
  const prefs=(value as Shelf).interests;
  const autoNext=(value as Shelf).autoNext;
  if(autoNext!==undefined&&typeof autoNext!=="boolean")throw Error();
  return {...readJournal(value as Shelf),...(autoNext===undefined?{}:{autoNext}),...(later.length?{later:later.map(clean)}:{}),...(receipts.length?{news:receipts}:{}),...(prefs===undefined?{}:{interests:interests(prefs)}),following:[...following],saved:saved.map(clean),history:history.map(viewed),
    ...(lists.length?{playlists:lists}:{}),...(links.length?{links:bookmarks}:{})};
}
export function editShelf(previous:Shelf, change:Change):Shelf {
  const next={...previous};
  const prefs=previous.interests??initialInterests();
  switch(change.op){
    case "collect":case "collection":case "opinion":case "favourite":case "ackEpisodes":
      Object.assign(next,editJournal(previous,change));break;
    case "autoNext":next.autoNext=change.value;break;
    case "personal":next.interests={...prefs,personal:change.value};break;
    case "topic":next.interests={...prefs,topics:prefs.topics.includes(change.topic)?
      prefs.topics.filter(t=>t!==change.topic):[...prefs.topics,change.topic]};break;
    case "hide":{
      const hidden=prefs.hidden.filter(id=>id!==change.id);
      if(!change.undo)hidden.unshift(change.id);
      next.interests={...prefs,hidden:hidden.slice(0,256)};break;
    }
    case "resetInterests":delete next.interests;break;
    case "link":{
      const url=mediaLink(change.link.url);
      next.links=(previous.links??[]).filter(l=>l.url!==url);
      if(!change.remove)next.links.unshift({...change.link,url});
      break;
    }
    case "album":{
      if(!previous.playlists?.some(l=>l.name===change.name))throw Error();
      next.playlists=previous.playlists.map(l=>l.name===change.name?{name:l.name,items:l.items,...album(change)}:l);
      break;
    }
    case "mix":{
      if(!change.items.length||change.items.length>40||change.items.some(t=>t.kind!=="music"))throw Error();
      next.playlists=[...(previous.playlists??[]),{name:change.name,items:change.items.map(clean),...album(change)}];
      break;
    }
    case "playlist":{
      const lists=previous.playlists??[];
      if(change.remove)next.playlists=lists.filter(t=>t.name!==change.name);
      else if(change.rename!==undefined)next.playlists=lists.map(l=>l.name===change.name?{...l,name:change.rename!}:l);
      else next.playlists=[...lists,{name:change.name,items:change.first?[clean(change.first)]:[]}];
      break;
    }
    case "track":{
      const list=previous.playlists?.find(t=>t.name===change.name);
      if(!list)throw Error();
      const items=list.items.slice(),i=items.findIndex(c=>c.cid===change.clip.cid);
      if(change.move){
        const j=i+change.move;
        if(i<0||j<0||j>=items.length)throw Error();
        [items[i],items[j]]=[items[j],items[i]];
      }else if(change.remove){if(i>=0)items.splice(i,1);}
      else if(i<0)items.push(clean(change.clip));
      next.playlists=previous.playlists!.map(l=>l===list?{...l,items}:l);
      break;
    }
    case "readNews":
    case "arrival":{
      const old=previous.news??[],seen=new Set(old.map(n=>n.author+":"+n.cid)),active=new Set(previous.following);
      const now=Date.now();
      const fresh:Arrival[]=[];
      for(const {author,cid} of change.items){
        if(!active.has(author)||seen.has(author+":"+cid))continue;
        seen.add(author+":"+cid);
        fresh.push({author,cid,at:now,read:false});
      }
      const current=new Set(change.items.map(n=>n.author+":"+n.cid));
      // Чтение может опередить фоновое сохранение новинок.
      const records=change.op==="readNews"
        ? [...fresh,...old].map(n=>current.has(n.author+":"+n.cid)?{...n,read:true}:n)
        : [...fresh,...old.filter(n=>current.has(n.author+":"+n.cid)),...old.filter(n=>!current.has(n.author+":"+n.cid))];
      next.news=records.slice(0,768);
      break;
    }
    case "follow":
      if(!change.value)next.news=previous.news?.filter(n=>n.author!==change.id);
      next.following=previous.following.filter(id=>id!==change.id);
      if(change.value)next.following.push(change.id);
      break;
    case "save":
      next.saved=previous.saved.filter(c=>c.cid!==change.clip.cid);
      if(change.value)next.saved.unshift(clean(change.clip));
      break;
    case "later":
      next.later=previous.later?.filter(c=>c.cid!==change.clip.cid)??[];
      if(change.value)next.later.unshift(clean(change.clip));
      break;
    case "watch":
      next.history=[viewed(change.clip),...previous.history.filter(c=>c.cid!==change.clip.cid)].slice(0,80);
      break;
    case "forget":
      next.history=change.cid?previous.history.filter(c=>c.cid!==change.cid):
        change.section?previous.history.filter(c=>(c.kind==="music")!==(change.section==="music")):[];
      break;
  }
  return readShelf(next);
}
export function resumeAt(row?:Viewed) {
  return row && row.at>=1 && row.duration-row.at>Math.min(3,row.duration*.1) ? row.at : 0;
}

// Метка входит в подписанное название. Прежние клиенты читают обычную подборку.
// Доказательством формата служит только проверенный индекс, авторство не предполагается.
export function videoSelection(clip:Clip,tag="",genre=""):Selection {
  if(tag && !/^[a-z0-9-]{1,16}$/.test(tag))throw Error();
  if(genre&&!/^[a-z]{1,16}$/.test(genre))throw Error();
  const prefix="▶ "+(tag?"#"+tag+" ":"")+(clip.kind==="music"?"♫ ":clip.kind==="short"?"▸ ":"")+(genre?"[#"+genre+"] ":"");
  const title=movieTitle(clip.title).replace(/^#[a-z0-9-]{1,16}\s+/,"");
  // Название из файла не должно превращать обычную рекомендацию в объявление.
  const label=tag&&/^◈1[a-z] /.test(title)?"Видео · "+title:title;
  return {cid:clean(clip).cid,title:(prefix+(label||"Видео")).slice(0,60).replace(/[\uD800-\uDBFF]$/,"").trim()};
}
export function channelClips(person:ContactPreview):Listing[] {
  return mediaItems(person.showcase?.items??[]).map(clip=>({...clip,channel:person}));
}
export function mediaItems(items:Selection[]):Listing[] {
  return items.flatMap(item=>{
    const match=/^▶ (?:#([a-z0-9-]{1,16}) )?(.+)$/.exec(item.title);
    if(!match)return [];
    const kind=match[2].startsWith("♫ ")?"music":match[2].startsWith("▸ ")?"short":undefined;
    try{return [{...clean({cid:item.cid,title:readAnnouncement(item)?.name??(kind?match[2].slice(2):match[2]),kind}),tag:match[1]}];}
    catch{return [];}
  });
}
export function recommendations(owner:ProfileView,shelf:Shelf,marks:ReputationEntry[],filter:{following?:boolean;tag?:string;host?:string}={}):Listing[]{
  const ratings=new Map(marks.map(m=>[m.id,m.mark]));
  const clips=[owner,...owner.contacts].flatMap(channelClips);
  const ranked=clips.flatMap(clip=>{
    const channel=clip.channel!;
    const subscribed=shelf.following.includes(channel.id);
    if(filter.following && !subscribed || filter.tag && clip.tag!==filter.tag)return [];
    const source=ratings.get(channel.id),content=ratings.get(clip.cid);
    if(source==="blocked"||content==="blocked")return [];
    const cautious=source==="caution"||content==="caution";
    const own=owner.id===channel.id;
    const official=!!filter.tag&&channel.id===filter.host;
    const score=official?8:cautious?-1:(content==="trusted"?4:0)+(subscribed?2:0)+(source==="trusted"?1:0);
    const reason=cautious?"Осторожно":official?"От владельца":content==="trusted"?"Вы доверяете ролику":subscribed?"Из подписок":
      source==="trusted"?"Вы доверяете каналу":own?"Мой канал":"Из карточки контакта";
    return [{clip:{...clip,reason},score}];
  });
  const seen=new Set<string>();
  return ranked.sort((a,b)=>b.score-a.score).flatMap(({clip,score})=>{
    if(seen.has(clip.cid) || (score<0 && !filter.following && !filter.tag))return [];
    seen.add(clip.cid);
    return [clip];
  });
}
