import type {ProfileView} from "../identity/accountService";
import type {ReputationEntry} from "../identity/reputation";
import type {Shelf} from "../sites/movieShelf";
import type {PublicSource} from "./catalogue";
import {publications} from "./exploration";
import {travelIndex,type QueueClip} from "./travel";

export function news(owner:ProfileView,sources:PublicSource[],marks:ReputationEntry[],shelf:Shelf,query:string[]=[]){
  const following=new Set(shelf.following);
  if(!following.size)return [];
  const stamps=new Map(shelf.news?.map(n=>[n.author+":"+n.cid,n]));
  return publications(owner,sources,marks,shelf,query,true).filter(h=>following.has(h.source)).map(h=>{
    const stamp=stamps.get(h.key);
    return {...h,read:stamp?.read??false,at:stamp?.at??Number.MAX_SAFE_INTEGER};
  }).sort((a,b)=>b.at-a.at||a.label.localeCompare(b.label,"ru"));
}
export function station(owner:ProfileView,sources:PublicSource[],marks:ReputationEntry[],shelf:Shelf,recent:string[]=[]):QueueClip[]{
  const songs=travelIndex(owner,[],shelf,marks,sources).media.filter(v=>v.kind==="music");
  const history=shelf.interests?.personal===false?[]:shelf.history.slice(0,12).map(h=>h.cid);
  const ranks=new Map([...history.reverse(),...recent].map((cid,i)=>[cid,i+1]));
  const pool=songs.map(song=>({song,rank:ranks.get(song.clip.cid)??0,jitter:Math.random()*5}))
    .sort((a,b)=>a.rank-b.rank||b.song.score+b.jitter-a.song.score-a.jitter);
  const selected:QueueClip[]=[];
  let previous=songs.find(m=>m.clip.cid===recent.at(-1))?.source;
  while(pool.length&&selected.length<30){
    const first=pool.findIndex(m=>m.song.source!==previous&&m.song.clip.cid!==recent.at(-1)&&m.rank<=pool[0].rank);
    const {song}=pool.splice(Math.max(0,first),1)[0];
    selected.push({...song.clip,sourceId:song.source,network:song.network,tag:song.tag,radio:true});
    previous=song.source;
  }
  return selected;
}
