import {fields,requireValue} from "./accountCrypto";
import type {Profile} from "./accountRoster";
import type {Space} from "./deviceSpace";
import {movieTitle,type Change,type Viewed} from "../sites/movieShelf";
import {parseSiteRoot} from "../sites/siteCid";

// Только изменения на этом устройстве после согласия. Полученные позиции
// не перепубликуются и не записываются в обычную историю.
type Cue={cid:string;n:number;value:{title:string;at:number;duration:number}|null};
type Snapshot={rows:Cue[];version:number};
export type CinemaState={videoSync?:boolean;videoCues?:Cue[]};
export type CinemaPeer={screen?:boolean;remoteCues?:Snapshot;cueAck?:number};
export type CinemaPage={ack:number;copy?:Snapshot};
const limit=40;
const seq=(n:number)=>Number.isSafeInteger(n)&&n>=0&&n<2**48;
function check(c:Cue){
  fields(c,["cid","n","value"]);
  requireValue(seq(c.n)&&c.n>0&&typeof c.cid==="string"&&parseSiteRoot(c.cid).toString()===c.cid);
  if(c.value===null)return;
  fields(c.value,["title","at","duration"]);
  const {title,at,duration}=c.value;
  requireValue(typeof title==="string"&&title===movieTitle(title)&&Number.isFinite(at)&&Number.isFinite(duration)&&
    duration>=2&&duration<=86400&&at>=0&&at<=duration);
}
function clear(p:CinemaPeer){delete p.remoteCues;delete p.cueAck;}
export function pruneCinema(s:Space,profile:Profile){
  if(profile==="fast"&&s.enabled&&s.videoSync)return;
  delete s.videoSync;delete s.videoCues;
  for(const p of Object.values(s.peers))clear(p);
}
function latest(s:Space,by:string,active?:(id:string)=>boolean){
  const winners=new Map<string,Cue&{by:string}>();
  function apply(rows:Cue[],device:string){
    for(const c of rows){
      const prior=winners.get(c.cid);
      if(!prior||prior.n<c.n||prior.n===c.n&&device>prior.by)winners.set(c.cid,{...c,by:device});
    }
  }
  apply(s.videoCues??[],by);
  for(const [id,p] of Object.entries(s.peers)){
    if(p.want&&p.screen&&p.remoteCues&&(!active||active(id)))apply(p.remoteCues.rows,id);
  }
  return [...winners.values()].sort((a,b)=>b.n-a.n||b.by.localeCompare(a.by));
}
export function captureCinema(s:Space,by:string,change:Change){
  if(!s.enabled||!s.videoSync)return;
  const add=(cid:string,value:Cue["value"])=>{
    const row={cid,n:s.clock+1,value};
    check(row);s.clock++;
    s.videoCues=[row,...(s.videoCues??[]).filter(r=>r.cid!==cid)].slice(0,limit);
  };
  if(change.op==="watch"&&change.clip.kind==="film"){
    const {cid,title,duration,at}=change.clip;
    add(cid,{title:movieTitle(title),duration,at});
  }else if(change.op==="forget"&&change.section!=="music"){
    const rows=latest(s,by).slice(0,limit);
    for(const r of rows.reverse())if(r.value&&(!change.cid||change.cid===r.cid))add(r.cid,null);
  }
}
export function cinemaView(s:Space,by?:string,active?:(id:string)=>boolean){
  const enabled=!!(s.enabled&&s.videoSync&&by);
  const remote:Viewed[]=[],replaced:string[]=[],cueOrder:string[]=[];
  if(enabled)for(const r of latest(s,by!,active).slice(0,limit)){
    if(r.value)cueOrder.push(r.cid);
    if(r.by===by)continue;
    replaced.push(r.cid);
    if(r.value)remote.push({cid:r.cid,kind:"film",...r.value});
  }
  return {videoSync:enabled,remote,replaced,cueOrder};
}
export function cinemaPage(s:Space,target:string,profile:Profile,budget:number):CinemaPage|undefined{
  if(profile!=="fast"||!s.enabled||!s.videoSync)return;
  const peer=s.peers[target];
  const ack=peer?.remoteCues?.version??0;
  const rows=s.videoCues??[],version=rows[0]?.n??0;
  if(!s.paused&&peer?.want&&peer.screen&&version>(peer.cueAck??0)){
    const copy={version,rows};
    if(new TextEncoder().encode(JSON.stringify(copy)).length+64<=budget)return {ack,copy};
  }
  return {ack};
}
export function acceptCinema(s:Space,p:CinemaPeer,page:CinemaPage|undefined,profile:Profile,agreed:boolean){
  if(page===undefined){
    delete p.screen;clear(p);return;
  }
  requireValue(profile==="fast");
  fields(page,["ack",...(Object.hasOwn(page,"copy")?["copy"]:[])]);
  requireValue(seq(page.ack));
  p.screen=true;
  if(!agreed||!s.enabled||!s.videoSync)return;
  // A receipt for an earlier consent cycle may cross a reset in flight.
  if(page.ack<=(s.videoCues?.[0]?.n??0))p.cueAck=Math.max(p.cueAck??0,page.ack);
  if(page.copy===undefined)return;
  fields(page.copy,["version","rows"]);
  const {version,rows}=page.copy;
  requireValue(Array.isArray(rows)&&rows.length>0&&rows.length<=limit&&version===rows[0].n);
  for(const [i,c] of rows.entries()){
    check(c);requireValue(i===0||rows[i-1].n>c.n);
  }
  requireValue(new Set(rows.map(c=>c.cid)).size===rows.length);
  if(version>(p.remoteCues?.version??0)){
    p.remoteCues=page.copy;
    s.clock=Math.max(s.clock,version);
  }
}
