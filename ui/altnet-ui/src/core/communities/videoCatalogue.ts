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
  const authors=new Map<string,{name:string;bio?:string;network?:boolean}>();
  const announcements=new Set<string>();
  for(const a of [owner,...owner.contacts]){
    if(!a.devices.some(d=>!d.revoked)||marks.some(m=>m.id===a.id&&m.mark!=="trusted"))continue;
    authors.set(a.id,{name:a.displayName,bio:a.showcase?.bio});
    for(const i of a.showcase?.items??[])if(readAnnouncement(i))announcements.add(a.id+":"+i.cid);
  }
  for(const s of sources){
    if(s.issued<=Date.now()-3*86400000||marks.some(m=>m.id===s.id&&m.mark!=="trusted"))continue;
    authors.set(s.id,{name:s.alias,network:true});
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
