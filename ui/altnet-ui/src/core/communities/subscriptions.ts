import type {ProfileView} from "../identity/accountService";
import type {ReputationEntry} from "../identity/reputation";
import type {Shelf,MediaKind} from "../sites/movieShelf";
import type {PublicSource} from "./catalogue";
import {publications} from "./exploration";
import {travelIndex,type QueueClip,type Picked} from "./travel";
import {genres,videoGenres} from "./waveList";

export function news(owner:ProfileView,sources:PublicSource[],marks:ReputationEntry[],shelf:Shelf,query:string[]=[]){
  const following=new Set(shelf.following);
  if(!following.size)return [];
  const stamps=new Map(shelf.news?.map(n=>[n.author+":"+n.cid,n]));
  return publications(owner,sources,marks,shelf,query,true).filter(h=>following.has(h.source)).map(h=>{
    const stamp=stamps.get(h.key);
    return {...h,read:stamp?.read??false,at:stamp?.at??Number.MAX_SAFE_INTEGER};
  }).sort((a,b)=>b.at-a.at||a.label.localeCompare(b.label,"ru"));
}
export type WaveRequest={kind:MediaKind;mode:"mine"|"following"|"discover"|"saved"|"channel";genre?:string;mood?:string;source?:string;tag?:string;warm?:boolean};
export const defaultWave:WaveRequest={kind:"music",mode:"mine"};
const tags=new Map<string,string>();
for(const [id,title] of Object.entries({...genres,...videoGenres})){
  tags.set(id,id);tags.set(title.toLowerCase(),id);
}
for(const [key,value] of Object.entries({hiphop:"rap","хипхоп":"rap",electronic:"electro",edm:"electro",classical:"classic",synthwave:"electro",chill:"ambient"}))tags.set(key,value);
export function genreOf(title:string,tag?:string){
  const words=title.normalize("NFKC").toLowerCase().split(/[^\p{L}\d#]+/u);
  for(const word of [...words.filter(w=>w.startsWith("#")),tag??"",...words]){
    const genre=tags.get(word.replace(/^#/,""));
    if(genre)return genre;
  }
}
export function waveLibrary(owner:ProfileView,sources:PublicSource[],marks:ReputationEntry[],shelf:Shelf,kind:MediaKind){
  const media=travelIndex(owner,[],shelf,marks,sources,true).media.filter(v=>v.kind===kind);
  const known=new Set(media.map(m=>m.clip.cid));
  const denied=new Set([...marks.filter(m=>m.mark!=="trusted").map(m=>m.id),...(shelf.interests?.hidden??[])]);
  // Личные ссылки не должны возвращать в радио скрытый или отозванный источник.
  for(const s of [...sources,...[owner,...owner.contacts].map(c=>({items:c.showcase?.items??[]}))]){
    for(const c of s.items)known.add(c.cid);
  }
  for(const clip of [...shelf.saved,...(shelf.playlists??[]).flatMap(p=>p.items)]){
    if(clip.kind!==kind||known.has(clip.cid)||denied.has(clip.cid))continue;
    media.push({clip,kind,source:"",author:"Моя коллекция",reason:"Из своей коллекции",score:0,progress:0});
    known.add(clip.cid);
  }
  if(kind==="music"){
    const labels=new Map<string,string>();
    for(const s of sources)if(s.wave?.mood)for(const [cid] of s.wave.tracks)labels.set(s.id+":"+cid,s.wave.mood);
    for(const p of shelf.playlists??[])if(p.mood)for(const {cid} of p.items)labels.set(":"+cid,p.mood);
    for(const item of media){
      const mood=labels.get(item.source+":"+item.clip.cid)??labels.get(":"+item.clip.cid);
      if(mood)item.mood=mood;
    }
  }
  return media;
}
// Explicit labels take priority. Genre suggestions stay on the device.
const suggestions:Record<string,string[]>={
  focus:["lofi","classic","ambient","soundtrack"],energy:["rock","metal","rap","techno"],
  calm:["ambient","lofi","folk","classic"],dance:["electro","house","techno","pop"],
  night:["jazz","blues","lofi","ambient"],sun:["indie","pop","folk","house"]
};
export function fitsMood(m:Picked,mood:string){
  return m.kind==="music"&&(m.mood?m.mood===mood:Object.hasOwn(suggestions,mood)&&suggestions[mood].includes(genreOf(m.clip.title,m.tag)??""));
}
export function filterWave(media:Picked[],shelf:Shelf,request:WaveRequest){
  const following=new Set(shelf.following),saved=new Set(shelf.saved.map(c=>c.cid));
  return media.filter(m=>m.kind===request.kind&&
    (!request.mood||fitsMood(m,request.mood))&&
    (!request.genre||genreOf(m.clip.title,m.tag)===request.genre)&&
    (request.mode==="mine"||
      request.mode==="following"&&following.has(m.source)||
      request.mode==="discover"&&!!m.source&&!following.has(m.source)&&!saved.has(m.clip.cid)||
      request.mode==="saved"&&saved.has(m.clip.cid)||
      request.mode==="channel"&&!!m.source&&m.source===request.source&&m.tag===request.tag));
}
export function station(owner:ProfileView,sources:PublicSource[],marks:ReputationEntry[],shelf:Shelf,
  recent:string[]=[],request:WaveRequest=defaultWave,skipped:string[]=[],failed:string[]=[]):QueueClip[]{
  const songs=filterWave(waveLibrary(owner,sources,marks,shelf,request.kind),shelf,request);
  const personal=shelf.interests?.personal!==false;
  const history=personal?shelf.history.filter(h=>h.kind===request.kind).slice(0,40):[];
  const favorites=new Set(personal?shelf.saved.map(c=>c.cid):[]);
  const ranks=new Map([...history.slice(0,12).reverse().map(h=>h.cid),...recent].map((cid,i)=>[cid,i+1]));
  const avoid=new Set(personal?skipped:[]),unavailable=new Set(failed);
  const fresh=new Set(shelf.news?.filter(n=>!n.read).map(n=>n.author+":"+n.cid));
  const affinity=new Map<string,number>();
  if(personal)for(const m of songs){
    const genre=genreOf(m.clip.title,m.tag),h=history.find(h=>h.cid===m.clip.cid);
    const delta=avoid.has(m.clip.cid)?-3:favorites.has(m.clip.cid)?3:h&&h.at>=h.duration*.6?2:0;
    if(genre&&delta)affinity.set(genre,Math.min(6,Math.max(-6,(affinity.get(genre)??0)+delta)));
  }
  const pool=songs.filter(m=>!unavailable.has(m.clip.cid)).map(song=>{
    const cid=song.clip.cid;
    const bonus=request.mode==="following"&&fresh.has(song.source+":"+cid)?9:0;
    const score=song.score+bonus+(affinity.get(genreOf(song.clip.title,song.tag)??"")??0)+Math.random()*5;
    return {song,rank:(ranks.get(cid)??0)+(avoid.has(cid)?1000:0),score};
  }).sort((a,b)=>a.rank-b.rank||b.score-a.score);
  const selected:QueueClip[]=[];
  let previous=songs.find(m=>m.clip.cid===recent.at(-1))?.source;
  while(pool.length&&selected.length<30){
    const last=selected.at(-1)?.cid??recent.at(-1);
    const first=pool.find(p=>p.song.clip.cid!==last)??pool[0];
    const {song}=pool.find(m=>m.song.source!==previous&&m.song.clip.cid!==last&&m.rank===first.rank)??first;
    selected.push({...song.clip,sourceId:song.source||undefined,network:song.network,tag:song.tag,
      radio:request.kind==="music",reel:request.kind==="short",wave:request});
    previous=song.source;
    for(let i=pool.length-1;i>=0;i--)if(pool[i].song.clip.cid===song.clip.cid)pool.splice(i,1);
  }
  return selected;
}
