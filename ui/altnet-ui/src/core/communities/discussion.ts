import {visibleVideo} from "./videoEditions";
import {boundedText,digest,fields,fingerprint,keypair,random,readUnverified,requireValue,sign,verify} from "../identity/accountCrypto";
import type {Profile} from "../identity/accountRoster";
import type {ReputationEntry} from "../identity/reputation";
import {parseSiteRoot} from "../sites/siteCid";
import {waveItems} from "./waveList";
import type {Index} from "./catalogue";

const type="altnet-public-comment-v1+jws";
const ttl=72*3600000;
const id=/^[a-f0-9]{64}$/;
export type CommentAction={op:"comment";cid:string;alias:string;text:string;edit?:string;reply?:string};
type Note={profile:Profile;publisher:string;issued:number;cid:string;nonce:string;alias:string;text:string;reply:string};
export type NoteRow={body:Note;key:string;author:string;token:string;via:string};
export type Comment={key:string;author:string;mine:boolean;cid:string;issued:number;text:string;reply:string;alias:string};
export type Discussion={talk?:boolean;notes?:NoteRow[];muted?:string[]};
export type TalkState={talk?:boolean;comments?:Comment[];muted?:string[];partners?:number};
export type TalkLink={remote?:boolean;advertised?:boolean;notify?:boolean};

export function visibleRoots(state:Index,marks:ReputationEntry[],now:number){
  const hidden=new Set(marks.filter(m=>m.mark!=="trusted").map(m=>m.id));
  const roots=new Set<string>();
  for(const row of [state.mine,...state.rows]){
    if(!row||row.ad.issued<=now-ttl||hidden.has(row.via.slice(0,64)))continue;
    const items=[...row.ad.items,...waveItems(row.ad.wave)];
    if(items.some(i=>hidden.has(i.cid)))continue;
    for(const item of items)roots.add(item.cid);
  }
  for(const row of state.films??[])if(row.body.video&&visibleVideo(row,marks,now))roots.add(row.body.cid);
  return roots;
}
async function inspect(token:string,profile:Profile,via:string,now:number):Promise<NoteRow>{
  requireValue(typeof token==="string"&&token.length<=3200);
  const raw=readUnverified(token);
  fields(raw,["profile","publisher","issued","cid","nonce","alias","text","reply"]);
  requireValue(raw.profile===profile&&typeof raw.publisher==="string"&&typeof raw.issued==="number"&&
    Number.isSafeInteger(raw.issued)&&raw.issued>now-ttl&&raw.issued<=now+120000&&
    typeof raw.cid==="string"&&parseSiteRoot(raw.cid).toString()===raw.cid&&
    typeof raw.nonce==="string"&&/^[a-zA-Z0-9_-]{22}$/.test(raw.nonce)&&
    (raw.reply===""||typeof raw.reply==="string"&&id.test(raw.reply)));
  if(raw.text==="")requireValue(raw.alias===""&&raw.reply==="");
  else {boundedText(raw.alias,32,"Псевдоним");boundedText(raw.text,480,"Комментарий");}
  const checked=await verify(type,token,raw.publisher);
  requireValue(JSON.stringify(checked)===JSON.stringify(raw));
  const author=await fingerprint(raw.publisher);
  const key=await digest(JSON.stringify([author,raw.cid,raw.nonce]));
  requireValue(key!==raw.reply);
  return {body:raw as Note,key,author,via,token};
}
function insert(rows:NoteRow[],note:NoteRow){
  const i=rows.findIndex(r=>r.key===note.key);
  if(i>=0){
    if(rows[i].body.issued>=note.body.issued||!rows[i].body.text)return false;
    rows[i]=note;return true;
  }
  const personal=rows.filter(r=>r.author===note.author);
  if(rows.length>=96||personal.length>=12||personal.filter(r=>r.body.cid===note.body.cid).length>=4||
    rows.filter(r=>r.body.cid===note.body.cid).length>=24||
    note.via&&rows.filter(r=>r.via===note.via).length>=32)return false;
  rows.push(note);return true;
}

export async function writeNote(state:Index,profile:Profile,command:CommentAction,marks:ReputationEntry[],now=Date.now()){
  const notes=state.notes??[],{cid}=command;
  requireValue(state.talk&&visibleRoots(state,marks,now).has(cid),"Сначала откройте обсуждения для доступной сетевой публикации.");
  const old=command.edit?notes.find(n=>n.key===command.edit):undefined;
  requireValue(!command.edit||old&&old.body.cid===cid&&old.body.publisher===state.key?.x&&old.body.text&&old.body.issued>now-ttl);
  const text=command.text.trim();
  requireValue(text||old&&command.text==="");
  const reply=old?.body.reply??command.reply??"";
  if(!old&&reply)requireValue(notes.some(n=>n.key===reply&&n.body.cid===cid&&n.body.text&&!state.muted?.includes(n.author)));
  const key=state.key??await keypair();
  const body:Note={profile,publisher:key.x,issued:Math.max(now,(old?.body.issued??0)+1),cid,nonce:old?.body.nonce??random(16),
    alias:text?command.alias.trim():"",text,reply:text?reply:""};
  const note=await inspect(await sign(type,body,key),profile,"",now);
  requireValue(insert(notes,note),"Достигнут лимит комментариев.");
  state.key=key;state.notes=notes;
}
export async function receivedNotes(state:Index,profile:Profile,peer:string,tokens:string[],roots:Set<string>,now:number){
  const notes=[...(state.notes??[])];
  const rows=await Promise.all(tokens.map(t=>inspect(t,profile,peer,now)));
  requireValue(new Set(rows.map(n=>n.key)).size===rows.length);
  for(const n of rows){
    if(n.body.publisher===state.key?.x||state.muted?.includes(n.author))continue;
    if(roots.has(n.body.cid)||(!n.body.text&&notes.some(r=>r.key===n.key)))insert(notes,n);
  }
  return notes;
}
export function publicNotes(state:Index,marks:ReputationEntry[],now:number){
  if(!state.talk)return [];
  const roots=visibleRoots(state,marks,now);
  return (state.notes??[]).filter(n=>n.body.issued>now-ttl&&!state.muted?.includes(n.author)&&
    !marks.some(m=>m.mark!=="trusted"&&m.id===n.via.slice(0,64))&&roots.has(n.body.cid));
}
export function discussionView(state:Index,marks:ReputationEntry[],now:number):TalkState{
  const comments=publicNotes(state,marks,now).filter(n=>n.body.text).map(({key,author,body})=>({
    key,author,mine:body.publisher===state.key?.x,cid:body.cid,issued:body.issued,text:body.text,reply:body.reply,alias:body.alias,
  })).sort((a,b)=>a.issued-b.issued);
  return {comments,talk:!!state.talk,muted:state.muted??[],partners:state.links.filter(l=>l.remote&&!l.paused).length};
}
export function moderate(state:Index,author:string,hide:boolean){
  requireValue(id.test(author)&&!state.notes?.some(n=>n.author===author&&n.body.publisher===state.key?.x));
  const muted=(state.muted??[]).filter(a=>a!==author);
  if(hide){requireValue(muted.length<96);muted.push(author);}
  state.muted=muted;
}
export function setDiscussion(state:Index,enabled:boolean){
  requireValue(typeof enabled==="boolean");
  state.talk=enabled;
  if(!enabled)state.notes=state.notes?.filter(n=>!n.via);
  for(const link of state.links)link.notify=true;
}
