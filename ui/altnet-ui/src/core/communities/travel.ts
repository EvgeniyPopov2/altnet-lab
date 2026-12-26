import type {Profile,ProfileView} from "../identity/accountService";
import type {ReputationEntry} from "../identity/reputation";
import type {PublicSource} from "./catalogue";
import {channelClips,mediaItems,initialInterests,resumeAt,type Clip,type Shelf,type MediaKind} from "../sites/movieShelf";
import {topics,readAnnouncement,type Community,type Topic} from "./directory";
import {live} from "./cinema";
import type {Board,Store} from "./rooms";

export type QueueClip=Clip & {episodeRun?:boolean;offline?:boolean;previewOf?:string;edition?:number;sourceId?:string;tag?:string;network?:boolean;reel?:boolean;radio?:boolean;wave?:import("./subscriptions").WaveRequest};
export function playable(item:QueueClip,owner:ProfileView,marks:ReputationEntry[],shelf?:Shelf,sources:PublicSource[]=[]){
  if(!item.sourceId)return !marks.some(m=>m.id===item.cid&&(m.mark==="blocked"||!!item.wave&&m.mark==="caution"))&&
    (!item.wave||!shelf?.interests?.hidden.includes(item.cid));
  const source=[owner,...owner.contacts].find(c=>c.id===item.sourceId);
  const hidden=shelf?.interests?.hidden??[];
  if(hidden.includes(item.cid)||hidden.includes(item.sourceId+":"+item.tag)||
    marks.some(m=>(m.id===item.cid||m.id===item.sourceId)&&m.mark!=="trusted"))return false;
  const publisher=item.network?sources.find(p=>p.id===item.sourceId&&p.issued>Date.now()-3*86400000):undefined;
  if(item.previewOf||item.edition!==undefined){
    const row=publisher?.films?.find(f=>f.cid===(item.previewOf??item.cid));
    return !!row&&row.issued===item.edition&&row.issued>Date.now()-3*86400000&&
      (!item.previewOf||row.video.trailer===item.cid&&!hidden.includes(row.cid)&&!marks.some(m=>m.id===row.cid&&m.mark!=="trusted"));
  }
  const clips=item.network?mediaItems(publisher?.items??[]):
    source?.devices.some(d=>!d.revoked)?channelClips(source):[];
  return clips.some(c=>c.cid===item.cid&&c.tag===item.tag&&(!item.wave||c.title===item.title));
}
export type Picked={mood?:string;network?:boolean;clip:Clip;kind:MediaKind;source:string;author:string;tag?:string;topic?:Topic;reason:string;score:number;progress:number};
export type Showtime={invitation?:{going:boolean;duration:number};row:Community;channel:number;channelName:string;session:number;kind:"broadcast"|"cinema"|"event";title:string;start:number;detail:string};
export type TravelIndex={media:Picked[];servers:{row:Community;reason:string;score:number}[]};
export function terms(input:string){
  return input.normalize("NFKC").toLocaleLowerCase("ru").replace(/ё/g,"е").trim().split(/\s+/).filter(Boolean).slice(0,20);
}
export function fits(words:string[],...values:(string|undefined)[]){
  if(!words.length)return true;
  const text=values.join(" ").normalize("NFKC").toLocaleLowerCase("ru").replace(/ё/g,"е");
  return words.every(w=>text.includes(w));
}
export function findServer(c:Community,q:string[]){
  return fits(q,c.name,c.person.callsign,c.person.displayName,"#"+c.tag,topics[c.topic],c.cid,c.person.id);
}

// Представления карточек уже проверены при импорте. Метка другого автора
// не даёт ему ни репутацию сервера, ни связь с его закрытыми каналами.
export function travelIndex(owner:ProfileView,rows:Community[],shelf:Shelf,marks:ReputationEntry[],sources:PublicSource[]=[],allSources=false):TravelIndex{
  const prefs=shelf.interests??initialInterests(),personal=prefs.personal;
  const hidden=new Set(prefs.hidden),ratings=new Map(marks.map(m=>[m.id,m.mark]));
  const follow=new Set(personal?shelf.following:[]);
  const likes=new Set(personal?prefs.topics:[]);
  const seen=new Map((personal?shelf.history:[]).map(h=>[h.cid,h]));
  const saved=new Set(personal?[...shelf.saved,...(shelf.playlists??[]).flatMap(p=>p.items)].map(c=>c.cid):[]);
  const safe=(id:string)=>!["blocked","caution"].includes(ratings.get(id)??"");
  const candidates=[owner,...owner.contacts].filter(p=>safe(p.id)&&p.devices.some(d=>!d.revoked)).flatMap(p=>channelClips(p))
    .filter(c=>safe(c.cid)&&!hidden.has(c.cid)&&!!c.channel&&!hidden.has(c.channel.id+":"+c.tag));
  const ownTag=new Map<string,Community>();
  const related=new Set<string>(),engaged=new Map<string,number>(),genres=new Map<string,number>();
  for(const row of rows)if(!row.caution&&!hidden.has(row.id)&&safe(row.person.id)&&safe(row.cid)){
    ownTag.set(row.id,row);
    if(personal&&row.joined)related.add(row.topic);
  }
  for(const c of candidates){
    const author=c.channel!.id,h=seen.get(c.cid);
    const signal=saved.has(c.cid)?3:h&&h.at>=Math.min(15,h.duration*.25)?1:0;
    if(signal){
      engaged.set(author,Math.min(5,(engaged.get(author)??0)+signal));
      const kind=h?.kind??c.kind??"film";
      genres.set(kind,Math.min(4,(genres.get(kind)??0)+signal));
    }
  }
  const score=(author:string,topic?:Topic,cid?:string)=>{
    const factors:[number,string][]=[];
    if(personal){
      if(topic&&likes.has(topic))factors.push([10,"Ваш интерес · "+topics[topic]]);
      if(follow.has(author))factors.push([8,"Вы подписаны"]);
      if(cid&&ratings.get(cid)==="trusted")factors.push([7,"Ваша отметка доверия"]);
      if(ratings.get(author)==="trusted")factors.push([6,"Вы доверяете каналу"]);
      if(engaged.has(author))factors.push([engaged.get(author)!,"Знакомый канал"]);
      if(topic&&related.has(topic))factors.push([3,"Похоже на ваши серверы"]);
    }
    return factors;
  };
  const servers=rows.filter(row=>row.person.devices.some(d=>!d.revoked)&&!hidden.has(row.id)&&!hidden.has(row.cid)&&ratings.get(row.person.id)!=="blocked"&&ratings.get(row.cid)!=="blocked").map(row=>{
    const f=score(row.person.id,row.topic,row.cid);
    const caution=row.caution||!safe(row.cid)||!safe(row.person.id);
    return {row:caution?{...row,caution,trusted:false}:row,score:caution?-1:f.reduce((sum,[n])=>sum+n,0),reason:caution?"Есть предупреждение":
      f[0]?.[1]??(row.mine?"Ваш сервер":row.joined?"Вы участвуете":"Из карточки контакта")};
  }).sort((a,b)=>b.score-a.score||a.row.name.localeCompare(b.row.name,"ru"));
  const media:Picked[]=candidates.map(c=>{
    const author=c.channel!,h=seen.get(c.cid);
    const kind=h?.kind??c.kind??"film",topic=ownTag.get(author.id+":"+c.tag)?.topic;
    const f=score(author.id,topic,c.cid);
    const next=kind==="film"&&resumeAt(h);
    if(next)f.unshift([15,"Продолжить просмотр"]);
    else if(saved.has(c.cid))f.push([3,"В ваших подборках"]);
    if(genres.has(kind))f.push([genres.get(kind)!,"По вашим просмотрам и подборкам"]);
    return {clip:{cid:c.cid,title:c.title,kind},kind,author:author.callsign,source:author.id,topic,tag:c.tag,
      reason:f[0]?.[1]??(author.id===owner.id?"Ваш канал":"Из карточки контакта"),
      progress:next&&h?Math.min(1,next/h.duration):0,score:f.reduce((sum,[n])=>sum+n,0)-(h&&!next?2:0)};
  }).sort((a,b)=>b.score-a.score||a.clip.title.localeCompare(b.clip.title,"ru"));
  const known=new Set(media.map(m=>m.clip.cid));
  for(const s of sources){
    if(!safe(s.id)||s.issued<=Date.now()-3*86400000)continue;
    for(const c of mediaItems(s.items)){
      if(!allSources&&known.has(c.cid)||hidden.has(c.cid)||hidden.has(s.id+":"+c.tag)||!safe(c.cid))continue;
      const topic=s.items.map(readAnnouncement).find(a=>a&&a.tag===c.tag)?.topic;
      const h=seen.get(c.cid),kind=h?.kind??c.kind??"film",f=score(s.id,topic,c.cid);
      const next=kind==="film"&&resumeAt(h);
      if(next)f.unshift([15,"Продолжить просмотр"]);
      if(saved.has(c.cid))f.push([3,"В ваших подборках"]);
      known.add(c.cid);
      media.push({network:true,clip:{cid:c.cid,title:c.title,kind},kind,tag:c.tag,topic,author:s.alias,source:s.id,
        score:f.reduce((sum,[n])=>sum+n,0),reason:f[0]?.[1]??"Открытый каталог",progress:next&&h?Math.min(1,next/h.duration):0});
    }
  }
  media.sort((a,b)=>b.score-a.score);
  if(allSources)return {media,servers};
  const unique=new Set<string>(),first=new Set<string>(),head:Picked[]=[],rest:Picked[]=[];
  for(const m of media){
    if(unique.has(m.clip.cid))continue;
    unique.add(m.clip.cid);
    (first.has(m.source)?rest:head).push(m);first.add(m.source);
  }
  return {media:[...head,...rest],servers};
}

// Для афиши используем только текущую проекцию, полученную устройством.
// Никакого опроса сети, загрузки обложек или подключения к Эфиру.
export function showtimes(owner:ProfileView,profile:Profile,rows:Community[],state:Store|undefined,marks:ReputationEntry[],now=Date.now(),hidden:string[]=[]){
  const out:Showtime[]=[];
  if(!state)return out;
  const denied=new Set([...hidden,...marks.filter(m=>m.mark==="blocked"||m.mark==="caution").map(m=>m.id)]);
  for(const row of rows){
    if(!row.joined||denied.has(row.id)||row.caution||denied.has(row.cid)||denied.has(row.person.id))continue;
    const host=row.mine&&owner.primary&&row.person.id===owner.id?state.hosted.find(h=>h.tag===row.tag&&!h.group&&!h.outgoing):undefined;
    const letter=!row.mine?state.inbox.find(l=>l.id===row.person.id&&l.packet.tag===row.tag&&l.packet.kind==="board"&&!l.packet.group&&
      row.person.devices.some(d=>d.id===l.device&&!d.revoked)):undefined;
    const board:Board|undefined=letter?.packet.kind==="board"?letter.packet:undefined;
    if(!host&&(!board||board.role==="removed"||board.offer))continue;
    const channels=host?.channels??board?.channels??[];
    const film=host?.cinema??board?.cinema;
    const channel=channels.find(c=>c.id===film?.channel);
    if(film&&channel&&(host||board?.chat!==undefined)&&live(film,now)&&!denied.has(film.cid)&&
      (!film.broadcast||profile==="fast")){
      out.push({row,channel:channel.id,channelName:channel.name,session:film.session,
        kind:film.broadcast?"broadcast":"cinema",title:film.broadcast?.title??row.name,start:film.stamp,
        detail:film.broadcast?film.broadcast.format:film.running?"Совместный просмотр":"Показ на паузе"});
    }
    for(const ev of host?.server?.events??board?.portal?.events??[]){
      const dest=channels.find(c=>c.id===ev.channel);
      if(!dest||ev.cancelled||ev.programme?.started||ev.start+ev.duration*60000<=now)continue;
      if(ev.programme?.films.some(f=>denied.has(f.cid)))continue;
      out.push({row,channel:dest.id,channelName:dest.name,session:ev.id,kind:"event",
        ...(ev.programme?{invitation:{going:"going" in ev?ev.going:ev.guests.includes(0),duration:ev.duration}}:{}),
        title:ev.title,start:ev.start,detail:ev.detail});
    }
  }
  return out.sort((a,b)=>Number(a.kind==="event")-Number(b.kind==="event")||a.start-b.start);
}
