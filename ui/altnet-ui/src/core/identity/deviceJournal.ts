import {boundedText,fields,requireValue} from "./accountCrypto";
import type {Profile} from "./accountRoster";
import type {Space} from "./deviceSpace";
import {editJournal,readJournal,type FilmRef,type Journal,type JournalChange,type Opinion} from "../sites/filmJournal";
import {parseSiteRoot} from "../sites/siteCid";

// Independent registers allow two offline devices to add different films to the same list.
// Never forward another device's changes. Losing a grant removes exactly that device's overlay.
type Mark={n:number;name:string;cid:string;value:FilmRef|boolean|null;stars:number};
type Replica={ack:number;through:number;rows:Mark[]};
export type JournalPeer={films?:Replica};
export type JournalState={journalSync?:boolean;filmRows?:Mark[];privateNotes?:Record<string,Pick<Opinion,"text"|"spoiler">>};
export type JournalPage={ack:number;after:number;changes:Mark[]};
const fold=(name:string)=>name.normalize("NFC").toLocaleLowerCase("ru");
const key=(r:Mark)=>JSON.stringify([fold(r.name),r.cid]);
const seq=(n:number)=>Number.isSafeInteger(n)&&n>=0&&n<2**48;
const limit=2048;
function validate(r:Mark){
  fields(r,["name","cid","n","value","stars"]);
  requireValue(seq(r.n)&&r.n>0&&typeof r.name==="string"&&typeof r.cid==="string");
  if(r.name)boundedText(r.name,48,"Коллекция");
  if(!r.cid){
    requireValue(!!r.name&&typeof r.value==="boolean"&&r.stars===0);return;
  }
  requireValue(parseSiteRoot(r.cid).toString()===r.cid);
  if(r.value===null){requireValue(r.stars===0);return;}
  requireValue(typeof r.value==="object");
  fields(r.value,["cid","title","source"]);
  requireValue(r.value.cid===r.cid&&typeof r.value.source==="string"&&/^[a-f0-9]{64}$/.test(r.value.source));
  boundedText(r.value.title,128,"Фильм");
  requireValue(r.name?r.stars===0:Number.isInteger(r.stars)&&r.stars>=1&&r.stars<=5);
}
function sorted(rows:Mark[]){return rows.sort((a,b)=>a.n-b.n);}
function flatten(j:Journal){
  const out=new Map<string,Mark>();
  function put(name:string,cid:string,value:Mark["value"],stars=0){
    const row={n:0,name,cid,value,stars};
    out.set(key(row),row);
  }
  for(const list of [...j.collections??[]].reverse()){
    put(list.name,"",true);
    for(const {cid,title,source} of [...list.items].reverse())put(list.name,cid,{cid,title,source});
  }
  for(const {cid,title,source,stars} of [...j.reviews??[]].reverse())put("",cid,{cid,title,source},stars);
  return out;
}
function capture(s:Space,before:Journal,after:Journal){
  const own=new Map(s.filmRows?.map(r=>[key(r),r])),prior=flatten(before),next=flatten(after);
  for(const [k,r] of prior)if(!next.has(k))next.set(k,{...r,value:r.cid?null:false,stars:0});
  for(const [k,r] of next){
    if(JSON.stringify(prior.get(k))===JSON.stringify(r))continue;
    r.n=++s.clock;validate(r);own.set(k,r);
  }
  requireValue(own.size<=limit,"Достигнут лимит истории коллекций. Список сохранён без изменений.");
  s.filmRows=sorted([...own.values()]);
}
export function enableJournal(s:Space,j:Journal){
  requireValue(s.enabled);
  if(!s.filmRows){
    const initial=readJournal(j);
    capture(s,{},initial);
    s.privateNotes=Object.fromEntries((initial.reviews??[]).filter(r=>r.text).map(r=>[r.cid,{text:r.text,spoiler:r.spoiler}]));
  }
  s.journalSync=true;
}
export function pruneJournal(s:Space,profile:Profile){
  if(profile==="fast"&&s.enabled&&s.journalSync)return;
  delete s.journalSync;
  for(const p of Object.values(s.peers))delete p.films;
}
export function journalView(s:Space,by?:string,active?:(id:string)=>boolean){
  const journalSync=!!(s.enabled&&s.journalSync&&by);
  if(!s.filmRows||!by)return {journalSync,personalJournal:undefined};
  const winners=new Map<string,Mark&{by:string}>();
  function apply(rows:Mark[],device:string){
    for(const r of rows){
      const k=key(r),prev=winners.get(k);
      if(!prev||r.n>prev.n||r.n===prev.n&&device>prev.by)winners.set(k,{...r,by:device});
    }
  }
  apply(s.filmRows,by);
  if(journalSync)for(const [id,p] of Object.entries(s.peers)){
    if(p.want&&p.films&&(!active||active(id)))apply(p.films.rows,id);
  }
  const rows=[...winners.values()].sort((a,b)=>b.n-a.n||b.by.localeCompare(a.by));
  const reviews:NonNullable<Journal["reviews"]>=[];
  const lists=new Map<string,FilmRef[]>();
  for(const {name,cid,value,stars} of rows){
    if(!value||value===true)continue;
    if(!name)reviews.push({...value,stars,...(s.privateNotes?.[cid]??{text:"",spoiler:false})});
    else{
      const k=fold(name);
      if(!lists.has(k))lists.set(k,[]);
      lists.get(k)!.push(value);
    }
  }
  const collections=rows.filter(r=>r.value===true).map(r=>({name:r.name,items:lists.get(fold(r.name))??[]}));
  return {journalSync,personalJournal:{collections,reviews}};
}
export function editDeviceJournal(s:Space,by:string,change:Extract<JournalChange,{op:"collection"|"collect"|"opinion"}>,active?:(id:string)=>boolean){
  const before=journalView(s,by,active).personalJournal;
  requireValue(before);
  // Two independently valid libraries may jointly exceed the normal limits.
  // Leave removal available so the owner can shrink the merged result.
  const edited=editJournal(before,change);
  const reducing=change.op==="collect"?!change.add:change.op==="collection"?change.remove:change.value===null;
  const after=reducing?edited:readJournal(edited);
  if(change.op==="collect"&&change.add&&!s.filmRows?.some(r=>!r.cid&&r.value===true&&fold(r.name)===fold(change.name))){
    // Keep a locally added film reachable even when the list creator disconnects.
    const marker={n:++s.clock,name:change.name,cid:"",value:true,stars:0};
    s.filmRows=[...s.filmRows?.filter(r=>key(r)!==key(marker))??[],marker];
  }
  capture(s,before,after);
  if(change.op==="opinion"){
    const cid=change.film.cid,r=change.value;
    if(r?.text)(s.privateNotes??={})[cid]={text:r.text,spoiler:r.spoiler};
    else delete s.privateNotes?.[cid];
  }
}

export function journalPage(s:Space,target:string,profile:Profile,budget:number):JournalPage|undefined{
  if(profile!=="fast"||!s.enabled||!s.journalSync)return;
  const peer=s.peers[target],state=peer?.films,after=state?.ack??0;
  const changes:Mark[]=[];
  if(!s.paused&&peer?.want&&state){
    let left=budget-128;
    for(const row of s.filmRows??[]){
      if(row.n<=after)continue;
      left-=new TextEncoder().encode(JSON.stringify(row)).length+1;
      if(left<0||changes.length>=128)break;
      changes.push(row);
    }
  }
  return {ack:state?.through??0,after,changes};
}
export function acceptJournal(s:Space,p:JournalPeer,page:JournalPage|undefined,profile:Profile,agreed:boolean){
  if(page===undefined){delete p.films;return;}
  requireValue(profile==="fast");
  fields(page,["ack","after","changes"]);
  const {ack,after,changes}=page;
  requireValue(seq(ack)&&seq(after)&&Array.isArray(changes)&&changes.length<=128);
  if(!s.enabled||!s.journalSync)return;
  const peer=p.films??={ack:0,through:0,rows:[]};
  if(!agreed||s.paused)return;
  requireValue(ack<=s.clock);
  if(after>peer.through)return;
  const rows=new Map(peer.rows.map(r=>[key(r),r]));
  let last=after;
  for(const row of changes){
    validate(row);
    requireValue(row.n>last);last=row.n;
    if(last>peer.through)rows.set(key(row),row);
  }
  requireValue(rows.size<=limit);
  s.clock=Math.max(s.clock,last);
  p.films={through:Math.max(last,peer.through),ack:Math.max(ack,peer.ack),rows:sorted([...rows.values()])};
}
