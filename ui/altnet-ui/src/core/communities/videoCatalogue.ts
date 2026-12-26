import {readAnnouncement} from "./directory";
import {genreOf} from "./subscriptions";
import {travelIndex,type Picked,type QueueClip} from "./travel";
import type {PublicSource} from "./catalogue";
import type {Edition} from "./videoEditions";
import type {ProfileView} from "../identity/accountService";
import type {ReputationEntry} from "../identity/reputation";
import type {Shelf} from "../sites/movieShelf";

export function episodeName(title:string){
  const match=/^(.{1,32}?) · S(\d{2})E(\d{2,3}) · (.+)$/u.exec(title);
  if(!match||!match[1].trim()||!Number(match[2])||!Number(match[3]))return;
  return {name:match[1].trim(),season:Number(match[2]),number:Number(match[3]),title:match[4]};
}
export function seriesTitle(name:string,season:number,number:number,title:string){
  if(!name.trim()||name.trim().length>32||!Number.isInteger(season)||season<1||season>99||
    !Number.isInteger(number)||number<1||number>999||!title.trim())return;
  return name.trim()+" · S"+String(season).padStart(2,"0")+"E"+String(number).padStart(2,"0")+" · "+title.trim();
}
export type VideoRow=Picked&{fromHistory?:boolean;edition?:Edition;label:string;genre?:string;episode?:ReturnType<typeof episodeName>;item:QueueClip};
export function videoCatalogue(owner:ProfileView,shelf:Shelf,marks:ReputationEntry[],sources:PublicSource[]){
  const authors=new Map<string,{name:string;bio?:string;network?:boolean;art?:PublicSource['art']}>();
  const announcements=new Set<string>();
  for(const a of [owner,...owner.contacts]){
    if(!a.devices.some(d=>!d.revoked)||marks.some(m=>m.id===a.id&&m.mark!=="trusted"))continue;
    authors.set(a.id,{name:a.displayName,bio:a.showcase?.bio});
    for(const i of a.showcase?.items??[])if(readAnnouncement(i))announcements.add(a.id+":"+i.cid);
  }
  for(const s of sources){
    if(s.issued<=Date.now()-3*86400000||marks.some(m=>m.id===s.id&&m.mark!=="trusted"))continue;
    authors.set(s.id,{name:s.alias,network:true,art:s.art,bio:s.art?.bio});
    for(const i of s.items)if(readAnnouncement(i))announcements.add(s.id+":"+i.cid);
  }
  const editions=new Map(sources.flatMap(s=>(s.films??[]).map(f=>[s.id+":"+f.cid,f] as const)));
  const videos:VideoRow[]=[];
  for(const m of travelIndex(owner,[],shelf,marks,sources,true).media){
    if(m.kind==="music"||announcements.has(m.source+":"+m.clip.cid))continue;
    const label=m.clip.title.replace(/^\[#[a-z]{1,16}\] /,"");
    const edition=m.network?editions.get(m.source+":"+m.clip.cid):undefined;
    if(edition&&edition.issued<=Date.now()-3*86400000)continue;
    const item={...m.clip,sourceId:m.source,tag:m.tag,network:m.network,edition:edition?.issued};
    const ep=edition?.video.episode;
    videos.push({...m,item,edition,label,genre:edition?.video.genre??genreOf(m.clip.title,m.tag),
      episode:edition?ep&&{...ep,title:edition.video.title}:episodeName(label)});
  }
  return {authors,videos};
}
// Оценка строится только по доступным выпускам. Дубликат CID у другого
// издателя не должен переносить интерес пользователя к первому каналу.
export function forViewer(rows:VideoRow[],shelf:Shelf):VideoRow[]{
  if(shelf.interests?.personal===false)return rows;
  const watched=new Map(shelf.history.filter(h=>h.kind!=="music").map((h,i)=>[h.cid,{...h,rank:i}]));
  const later=new Set(shelf.later?.map(c=>c.cid));
  const saved=new Set(shelf.saved.filter(c=>c.kind!=="music").map(c=>c.cid));
  const hidden=new Set(shelf.interests?.hidden);
  const owners=new Map<string,Set<string>>();
  for(const r of rows){
    const ids=owners.get(r.item.cid)??new Set<string>();
    ids.add(r.source);owners.set(r.item.cid,ids);
  }
  const genres=new Map<string,number>(),channels=new Map<string,number>(),next=new Set<VideoRow>();
  const historyGenres=new Set<string>();
  const ratings=new Map(shelf.reviews?.map(v=>[v.source+":"+v.cid,v.stars]));
  const votes=new Map<string,number>();
  function vote(k:string,value:number){votes.set(k,(votes.get(k)??0)+value);}
  const bounded=(score:number)=>Math.max(-12,Math.min(12,score));
  const signals=new Set<string>();
  for(const r of rows){
    const cid=r.item.cid;
    if(hidden.has(cid)||signals.has(cid)||owners.get(cid)!.size>1)continue;
    signals.add(cid);
    const stars=ratings.get(videoKey(r));
    if(stars&&stars!==3){
      // A low score outweighs merely watching the film to the end.
      if(r.genre)vote("g:"+r.genre,(stars-3)*6);
      vote("c:"+r.source,(stars-3)*3);
      if(stars<3)continue;
    }
    const h=watched.get(cid);
    const viewed=h&&h.at>=Math.min(30,h.duration*.25)
      ? (1+3*Math.min(1,h.at/h.duration))/(1+h.rank/8):0;
    const weight=(saved.has(cid)?2:0)+(later.has(cid)?1.5:0)+viewed;
    if(!weight)continue;
    if(viewed&&r.genre)historyGenres.add(r.genre);
    if(r.genre)genres.set(r.genre,Math.min(8,(genres.get(r.genre)??0)+weight));
    if(viewed)channels.set(r.source,Math.min(4,(channels.get(r.source)??0)+viewed/2));
  }
  for(const list of seriesGroups(rows)){
    for(let i=1;i<list.length;i++){
      const before=list[i-1],after=list[i],prior=watched.get(before.item.cid);
      if(hidden.has(before.item.cid)||hidden.has(after.item.cid)||sameNumber(before,list[i-2])||!prior||prior.at<prior.duration*.9||owners.get(before.item.cid)!.size!==1||watched.has(after.item.cid))continue;
      if(adjacent(before,after)&&!sameNumber(after,list[i+1]))next.add(after);
    }
  }
  return rows.map(r=>{
    const h=watched.get(r.item.cid);
    const affinity=r.genre?genres.get(r.genre)??0:0;
    const channel=channels.get(r.source)??0;
    const completed=h&&h.at>=h.duration*.9;
    const mine=ratings.get(videoKey(r));
    const rated=mine||h||owners.get(r.item.cid)!.size>1?0:
      bounded((votes.get("g:"+r.genre)??0)+(votes.get("c:"+r.source)??0));
    const boost=mine&&mine<3?-40:next.has(r)?26:completed?-32:mine?-8:!h?affinity+channel+rated:0;
    const similar=!!r.genre&&historyGenres.has(r.genre);
    const fromHistory=boost>0&&(next.has(r)||similar||channel>0);
    const reason=next.has(r)?"Следующая серия":rated>0?"По вашим оценкам":boost>0?similar||!channel?"Похожий жанр":"Знакомый канал":r.reason;
    return {...r,score:r.score+boost,reason,fromHistory};
  }).sort((a,b)=>b.score-a.score||releaseAt(b)-releaseAt(a));
}

function sameNumber(row:VideoRow,other?:VideoRow){
  return !!other&&row.episode!.season===other.episode!.season&&row.episode!.number===other.episode!.number;
}
function adjacent(a:VideoRow,b:VideoRow){
  const prev=a.episode!,next=b.episode!;
  return next.season===prev.season?next.number===prev.number+1:next.season===prev.season+1&&next.number===1;
}

// В первой строке даём место нескольким каналам, сохраняя порядок внутри канала.
export function highlights(rows:VideoRow[],shelf:Shelf){
  const done=new Set(shelf.interests?.personal===false?[]:shelf.history
    .filter(h=>h.kind!=="music"&&h.at>=h.duration*.9).map(h=>h.cid));
  const candidates=rows.filter(v=>!done.has(v.item.cid));
  const pool=candidates.length?candidates:rows;
  const lead:VideoRow[]=[],rest:VideoRow[]=[];
  const sources=new Set<string>(),cids=new Set<string>();
  for(const row of pool){
    if(cids.has(row.item.cid)||shelf.interests?.hidden.includes(row.item.cid))continue;
    cids.add(row.item.cid);
    (sources.has(row.source)?rest:lead).push(row);
    sources.add(row.source);
  }
  return [...lead,...rest].slice(0,6);
}
export function seriesGroups(rows:VideoRow[]){
  // Псевдонимы не уникальны. Подписанные карточки разных издателей никогда не образуют общую очередь.
  const groups=new Map<string,VideoRow[]>();
  for(const row of rows){
    if(!row.episode)continue;
    const key=row.source+":"+row.episode.name.normalize("NFC").toLocaleLowerCase("ru");
    const list=groups.get(key)??[];
    list.push(row);
    groups.set(key,list);
  }
  for(const list of groups.values())list.sort((a,b)=>a.episode!.season-b.episode!.season||
    a.episode!.number-b.episode!.number||a.item.cid.localeCompare(b.item.cid));
  return [...groups.values()];
}

export const videoKey=(row:VideoRow)=>row.source+":"+row.clip.cid;
export const releaseAt=(row:VideoRow)=>row.edition?.video.premiere??row.edition?.issued??0;
export function feedRows(rows:VideoRow[],data:Shelf,unread:boolean,channel=""){
  const receipts=new Map(data.news?.map(n=>[n.author+":"+n.cid,n]));
  const following=new Set(data.following);
  const stamp=(row:VideoRow)=>releaseAt(row)||receipts.get(videoKey(row))?.at||0;
  return rows.filter(r=>following.has(r.source)&&(!channel||r.source===channel)&&(!unread||!receipts.get(videoKey(r))?.read))
    .sort((a,b)=>stamp(b)-stamp(a)||videoKey(a).localeCompare(videoKey(b)));
}
export function episodeRun(rows:VideoRow[],start:VideoRow,now:number):QueueClip[]{
  if(releaseAt(start)>now)return [];
  const same=(r:VideoRow)=>videoKey(r)===videoKey(start);
  const group=seriesGroups(rows).find(list=>list.some(same));
  if(!group)return [start.item];
  const result=[start.item];
  for(let i=group.findIndex(same)+1;i<group.length;i++){
    const row=group[i];
    if(releaseAt(row)>now||sameNumber(row,group[i+1])||!adjacent(group[i-1],row))break;
    result.push(row.item);
  }
  return result.map(item=>({...item,episodeRun:true}));
}

export const folded=(s:string)=>s.normalize("NFC").toLocaleLowerCase("ru");
export function relatedFilms(rows:VideoRow[],current:VideoRow,now:number){
  const cast=new Set(current.edition?.video.cast?.map(folded));
  const ranked=rows.flatMap(row=>{
    if(row.clip.cid===current.clip.cid||releaseAt(row)>now||row.kind!==current.kind)return [];
    if(current.episode&&row.episode&&row.source===current.source&&folded(row.episode.name)===folded(current.episode.name))return [];
    const actor=row.edition?.video.cast?.find(s=>cast.has(folded(s)));
    const genre=!!current.genre&&row.genre===current.genre;
    const topic=!!current.topic&&row.topic===current.topic;
    if(!actor&&!genre&&!topic)return [];
    return [{row,rank:(genre?3:0)+(actor?4:0)+Number(topic),
      reason:actor?"В ролях · "+actor:genre?"Тот же жанр":"Общая тема"}];
  }).sort((a,b)=>b.rank-a.rank||releaseAt(b.row)-releaseAt(a.row)||videoKey(a.row).localeCompare(videoKey(b.row)));
  const seen=new Set<string>(),series=new Set<string>();
  return ranked.filter(({row})=>{
    if(seen.has(row.clip.cid))return false;
    const name=row.episode&&row.source+":"+folded(row.episode.name);
    if(name&&series.has(name))return false;
    if(name)series.add(name);
    seen.add(row.clip.cid);return true;
  }).slice(0,6);
}

// Имя из титров не является идентификатором участника AltNet.
export function filmography(rows:VideoRow[],name:string,now:number){
  const key=folded(name),seen=new Set<string>(),series=new Set<string>();
  return rows.filter(r=>releaseAt(r)<=now&&r.edition?.video.cast?.some(s=>folded(s)===key))
    .sort((a,b)=>releaseAt(b)-releaseAt(a)||videoKey(a).localeCompare(videoKey(b)))
    .filter(r=>{
      const show=r.episode&&r.source+":"+folded(r.episode.name);
      if(seen.has(r.clip.cid)||show&&series.has(show))return false;
      seen.add(r.clip.cid);
      if(show)series.add(show);
      return true;
    });
}
