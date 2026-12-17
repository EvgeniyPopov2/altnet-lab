import {readAnnouncement} from "../communities/directory";
import type {ContactPreview, ProfileView} from "../identity/accountService";
import type {Selection} from "../identity/profileShowcase";
import type {ReputationEntry} from "../identity/reputation";
import {parseSiteRoot} from "./siteCid";

export type Clip = {cid:string; title:string};
export type Viewed = Clip & {at:number; duration:number};
export type Shelf = {following:string[]; saved:Clip[]; history:Viewed[]};
export type Change =
  | {op:"follow"; id:string; value:boolean}
  | {op:"save"; clip:Clip; value:boolean}
  | {op:"watch"; clip:Viewed}
  | {op:"forget"; cid?:string};
export type Listing = Clip & {channel?:ContactPreview; reason?:string; tag?:string};
export function emptyShelf():Shelf { return {following:[],saved:[],history:[]}; }

export function movieTitle(title:string) {
  return Array.from(title.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu," ").trim()).slice(0,120).join("").slice(0,120).replace(/[\uD800-\uDBFF]$/,"").trim() || "Видео AltNet";
}
function clean(clip:Clip):Clip {
  return {cid:parseSiteRoot(clip.cid).toString(),title:movieTitle(clip.title)};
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
  return {following:[...following],saved:saved.map(clean),history:history.map(viewed)};
}
export function editShelf(previous:Shelf, change:Change):Shelf {
  const next={...previous};
  switch(change.op){
    case "follow":
      next.following=previous.following.filter(id=>id!==change.id);
      if(change.value)next.following.push(change.id);
      break;
    case "save":
      next.saved=previous.saved.filter(c=>c.cid!==change.clip.cid);
      if(change.value)next.saved.unshift(clean(change.clip));
      break;
    case "watch":
      next.history=[viewed(change.clip),...previous.history.filter(c=>c.cid!==change.clip.cid)].slice(0,80);
      break;
    case "forget":
      next.history=change.cid?previous.history.filter(c=>c.cid!==change.cid):[];
      break;
  }
  return readShelf(next);
}
export function resumeAt(row?:Viewed) {
  return row && row.at>=1 && row.duration-row.at>Math.min(3,row.duration*.1) ? row.at : 0;
}

// Метка входит в подписанное название. Прежние клиенты читают обычную подборку.
// Доказательством формата служит только проверенный индекс, авторство не предполагается.
export function videoSelection(clip:Clip,tag=""):Selection {
  if(tag && !/^[a-z0-9-]{1,16}$/.test(tag))throw Error();
  const prefix="▶ "+(tag?"#"+tag+" ":"");
  const title=movieTitle(clip.title).replace(/^#[a-z0-9-]{1,16}\s+/,"");
  // Название из файла не должно превращать обычную рекомендацию в объявление.
  const label=tag&&/^◈1[a-z] /.test(title)?"Видео · "+title:title;
  return {cid:clean(clip).cid,title:(prefix+(label||"Видео")).slice(0,60).replace(/[\uD800-\uDBFF]$/,"").trim()};
}
export function channelClips(person:ContactPreview):Listing[] {
  return (person.showcase?.items??[]).flatMap(item=>{
    const match=/^▶ (?:#([a-z0-9-]{1,16}) )?(.+)$/.exec(item.title);
    if(!match)return [];
    try{return [{...clean({cid:item.cid,title:readAnnouncement(item)?.name??match[2]}),channel:person,tag:match[1]}];}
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
