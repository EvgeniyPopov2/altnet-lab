import type {PublicSource} from "./catalogue";
import {readAnnouncement,topics} from "./directory";
import type {ProfileView} from "../identity/accountService";
import type {ReputationEntry} from "../identity/reputation";
import {initialInterests,mediaItems,type Shelf} from "../sites/movieShelf";
import {fits,type Picked} from "./travel";

export function publications(owner:ProfileView,sources:PublicSource[],marks:ReputationEntry[],shelf:Shelf,q:string[],byAuthor=false){
  const hidden=new Set(shelf.interests?.hidden);
  const denied=new Set(marks.filter(m=>m.mark!=="trusted").map(m=>m.id));
  const channels=[owner,...owner.contacts].filter(p=>p.devices.some(d=>!d.revoked))
    .map(p=>({id:p.id,alias:p.callsign,name:p.displayName,items:p.showcase?.items??[],network:false}));
  for(const s of sources)if(s.issued>Date.now()-259200000)channels.push({id:s.id,alias:s.alias,name:"",items:s.items,network:true});
  const found=new Set<string>();
  return channels.filter(p=>!denied.has(p.id)).flatMap(p=>p.items.flatMap(item=>{
    const row=readAnnouncement(item),media=mediaItems([item])[0],tag=row?.tag??media?.tag;
    const label=row?.name??media?.title??item.title;
    if(hidden.has(item.cid)||hidden.has(p.id+":"+tag)||denied.has(item.cid)||
      !fits(q,label,p.name,p.alias,p.id,item.cid,tag&&"#"+tag,row&&topics[row.topic]))return [];
    const key=byAuthor?p.id+":"+item.cid:row?p.id+":"+row.tag:item.cid;
    if(found.has(key))return [];
    found.add(key);
    const clip:Picked|undefined=media?{network:p.network,clip:{cid:media.cid,title:media.title,kind:media.kind??"film"},
      kind:media.kind??"film",source:p.id,author:p.alias,reason:"Из каталога",tag,score:0,progress:0}:undefined;
    return [{key,tag,label,cid:item.cid,source:p.id,author:p.alias,network:p.network,row,clip}];
  }));
}

export type Mix={title:string;note:string;tracks:Picked[]};
export function mixes(items:Picked[],shelf:Shelf,now=Date.now()):Mix[]{
  const songs=items.filter(m=>m.kind==="music");
  if(!songs.length)return [];
  const personal=(shelf.interests??initialInterests()).personal;
  const seen=new Set(shelf.history.map(h=>h.cid)),follows=new Set(shelf.following);
  const loved=new Set([...shelf.saved,...(shelf.playlists??[]).flatMap(p=>p.items)].map(c=>c.cid));
  const day=Math.floor(now/86400000);
  // Стабильно на день. Чередуем каналы, даже когда у одного много треков.
  function sequence(input:Picked[]){
    const groups=new Map<string,Picked[]>();
    for(const m of input){
      const group=groups.get(m.source)??[];
      group.push(m);groups.set(m.source,group);
    }
    const result:Picked[]=[];
    const sorted=[...groups.values()];
    for(const group of sorted)group.push(...group.splice(0,day%group.length));
    for(let i=0;result.length<Math.min(input.length,40);i++)for(const g of sorted)if(g[i])result.push(g[i]);
    return result.slice(0,40);
  }
  const options:Mix[]=[{title:personal?"Мой день":"Вращение",note:personal?"Любимые и новые каналы":"Разные каналы без персонализации",tracks:sequence(songs)}];
  if(personal)options.push(
    {title:"Открытия",note:"Ещё не звучали в вашей истории",tracks:sequence(songs.filter(m=>!seen.has(m.clip.cid)&&!loved.has(m.clip.cid)))},
    {title:"Снова в эфире",note:"Подписки, сохранённое и плейлисты",tracks:sequence(songs.filter(m=>follows.has(m.source)||loved.has(m.clip.cid)))});
  const unique=new Set<string>();
  return options.filter(m=>{
    const signature=m.tracks.map(t=>t.clip.cid).join(" ");
    if(!signature||unique.has(signature))return false;
    unique.add(signature);return true;
  });
}