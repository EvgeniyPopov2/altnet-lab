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
export type VideoRow=Picked&{edition?:Edition;label:string;genre?:string;episode?:ReturnType<typeof episodeName>;item:QueueClip};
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
  const watched=new Map(shelf.history.filter(h=>h.kind!=="music").map(h=>[h.cid,h]));
  const later=new Set(shelf.later?.map(c=>c.cid));
  const saved=new Set(shelf.saved.map(c=>c.cid));
  const genres=new Map<string,number>(),seen=new Set<string>(),next=new Set<VideoRow>();
  for(const r of rows){
    if(!r.genre||seen.has(r.item.cid))continue;
    const h=watched.get(r.item.cid);
    const weight=(saved.has(r.item.cid)?3:0)+(later.has(r.item.cid)?2:0)+(h&&h.at>=Math.min(30,h.duration*.25)?1:0);
    if(!weight)continue;
    seen.add(r.item.cid);
    genres.set(r.genre,Math.min(6,(genres.get(r.genre)??0)+weight));
  }
  for(const list of seriesGroups(rows)){
    for(let i=1;i<list.length;i++){
      const prior=watched.get(list[i-1].item.cid);
      if(prior&&prior.at>=prior.duration*.9&&!watched.has(list[i].item.cid))next.add(list[i]);
    }
  }
  return rows.map(r=>{
    const h=watched.get(r.item.cid);
    const affinity=r.genre?genres.get(r.genre)??0:0;
    const boost=next.has(r)?14:!h&&affinity?affinity:h&&h.at>=h.duration*.9?-10:0;
    const reason=next.has(r)?"Следующая серия":boost>0?"Похожий жанр":r.reason;
    return {...r,score:r.score+boost,reason};
  }).sort((a,b)=>b.score-a.score);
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
  const group=seriesGroups(rows).find(list=>list.includes(start));
  if(!group)return [start.item];
  const result=[start.item];
  for(let i=group.indexOf(start)+1;i<group.length;i++){
    const prev=group[i-1].episode!,row=group[i],next=row.episode!;
    const duplicate=group[i+1]?.episode;
    if(releaseAt(row)>now||duplicate&&duplicate.season===next.season&&duplicate.number===next.number)break;
    if(next.season===prev.season?next.number!==prev.number+1:next.season!==prev.season+1||next.number!==1)break;
    result.push(row.item);
  }
  return result.map(item=>({...item,episodeRun:true}));
}
