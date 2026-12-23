/** One append-only stream per authenticated device pair. Never send another device's replica. */
import {bytes,fields,fromBytes,random,requireValue} from "./accountCrypto";
import {checkSeries,type Reel,type Picture} from "./storySeries";
import {catalog} from "./stickerCatalog";
import {validId} from "../mail/letter";
import type {Space} from "./deviceSpace";

export type Pair={contact:string;device:string};
export type Action={kind:"text"|"edit"|"react"|"seen"|"forward"|"sticker";target:string;text:string};
export type Entry=Action&{seq:number;id:string;time:number};
export type Line=Pair&{origin:string;sent:boolean;ack:boolean;event:Entry};
export type Preferences={folder:string;archive:boolean;pins:string[];read:boolean;large:boolean;motion:boolean;replace:boolean};
export const defaults=():Preferences=>({folder:"",archive:false,pins:[],read:false,large:true,motion:true,replace:true});
export const reactions=["❤️","👍","🔥","🙏","😂","😮","😢","👏","💯","👎"];
export const stickers=Object.keys(catalog);
const fail="Не удалось проверить пакет переписки.";
const rid=(x:string)=>typeof x==="string"&&/^[\w-]{43}$/.test(x);
const seq=(n:number)=>Number.isSafeInteger(n)&&n>=1&&n<2**48;
const key=(r:Line)=>["dialog",r.origin,r.contact,r.device,r.sent?"s":"r",r.event.seq].join(":");
const pair=(a:Pair,b:Pair)=>a.contact===b.contact&&a.device===b.device;
export function checkEntry(e:Entry){
  fields(e,["kind","target","text","seq","id","time"]);
  requireValue(rid(e.id)&&seq(e.seq)&&seq(e.time)&&(e.target===""||rid(e.target))&&typeof e.text==="string",fail);
  requireValue(e.text.length<=4096&&bytes(e.text).length<=8192&&!/[\p{Cc}\u202a-\u202e\u2066-\u2069]/u.test(e.text.replace(/[\n\t]/g,"")),"Проверьте длину и символы сообщения.");
  switch(e.kind){
    case "seen": requireValue(e.target&&!e.text,fail);break;
    case "react":requireValue(e.target&&(!e.text||reactions.includes(e.text)),fail);break;
    case "edit":requireValue(e.target&&e.text.trim(),fail);break;
    case "forward":requireValue(!e.target&&e.text.trim(),fail);break;
    case "text":requireValue(e.text.trim(),fail);break;
    case "sticker":requireValue(stickers.includes(e.text),fail);break;
    default:throw Error(fail);
  }
}
export function checkLine(k:string,by:string,r:Line){
  fields(r,["origin","sent","ack","contact","device","event"]);
  checkEntry(r.event);
  requireValue(validId(r.contact)&&validId(r.device)&&r.origin===by&&typeof r.sent==="boolean"&&
    typeof r.ack==="boolean"&&(r.sent||!r.ack)&&k===key(r),fail);
}
export function checkPrefs(k:string,p:Preferences){
  fields(p,["folder","archive","pins","read","large","motion","replace"]);
  requireValue(validId(k.slice(6))&&typeof p.folder==="string"&&p.folder.length<=32&&!/[\p{Cc}\p{Cf}]/u.test(p.folder)&&
    Array.isArray(p.pins)&&p.pins.length<=100&&p.pins.every(rid)&&[p.archive,p.read,p.large,p.motion,p.replace].every(x=>typeof x==="boolean"),fail);
}
export function dialogView(s:Space,by?:string){
  const messages:Line[]=[],preferences:Record<string,Preferences>={};
  for(const item of Object.values(s.records)){
    if(item.k.startsWith("dialog:")&&(s.enabled||item.by===by))messages.push(item.value as Line);
    if(item.k.startsWith("style:"))preferences[item.k.slice(6)]=item.value as Preferences;
  }
  return {messages,preferences};
}
export function setPrefs(s:Space,by:string,contact:string,change:Partial<Preferences>){
  const k="style:"+contact,value={...defaults(),...s.records[k]?.value as Preferences,...change};
  checkPrefs(k,value);
  s.records[k]={by,k,n:++s.clock,value};
}
function write(s:Space,value:Line){
  const k=key(value),by=value.origin;
  checkLine(k,by,value);
  s.records[k]={k,by,n:++s.clock,value};
}
export function channel(lines:Line[],origin:string,to:Pair){
  return lines.filter(r=>r.origin===origin&&pair(r,to)).sort((a,b)=>a.event.seq-b.event.seq);
}
const isMessage=(e:Entry)=>e.kind==="text"||e.kind==="forward"||e.kind==="sticker";
function authorized(lines:Line[],sent:boolean,e:Entry){
  if(!e.target)return true;
  const r=lines.find(r=>r.event.id===e.target);
  return !!r&&(isMessage(r.event)||e.kind==="seen"&&r.event.kind==="edit")&&(e.kind!=="edit"||r.sent===sent&&r.event.kind!=="sticker")&&(e.kind!=="seen"||r.sent!==sent);
}
export function enqueue(s:Space,origin:string,to:Pair,action:Action,id=random()){
  const lines=channel(dialogView(s,origin).messages,origin,to);
  if(lines.some(r=>r.event.id===id))return;
  if(action.kind==="seen"&&lines.some(r=>r.sent&&r.event.kind==="seen"&&r.event.target===action.target))return;
  const seq=(lines.filter(r=>r.sent).at(-1)?.event.seq??0)+1;
  const event={...action,id,seq,time:Date.now()};
  requireValue(authorized(lines,true,event),"Ответьте с исходного устройства или отправьте новое сообщение.");
  write(s,{origin,contact:to.contact,device:to.device,sent:true,ack:false,event});
}
export type StoryAsset=Picture;
export type AudienceRights={react:boolean;reply:boolean};
import {checkCover,type Cover} from "./storySeries";
export type Moment={cover?:Cover;pinned?:true;issued:number;status:string;story:string;asset?:StoryAsset;series?:Reel;access?:AudienceRights&{token:string}};
export type Feedback={token:string;rev:number;reaction:string;replies:string[]};
export type StoryState={cacheStories?:boolean;offlineStories?:Record<string,{issued:number;bytes:number;ready:boolean;expires:number}>;pinUntil?:Record<string,number>;responses?:Record<string,Feedback>;hiddenStories?:string[];viewedStories?:Record<string,number>};
export const storyEnd=(m:Moment)=>m.issued+86400000*(m.pinned?7:1);
export const visibleStory=(m?:Moment,now=Date.now())=>!!(m&&storyEnd(m)>now&&(m.series||m.asset||m.status||m.story));
export type Moments=Record<string,Moment>;
export const momentKey=(p:Pair,mine:boolean)=>(mine?"s":"r")+":"+p.contact+":"+p.device;
function checkMoment(value:Moment,now:number){
  if("pinned" in value)requireValue(value.pinned===true,fail);
  if("cover" in value){requireValue(value.pinned===true&&!!value.access,fail);checkCover(value.cover!);}
  fields(value,[...("cover" in value?["cover"]:[]),...("pinned" in value?["pinned"]:[]),"issued","status","story",...("asset" in value?["asset"]:[]),...("access" in value?["access"]:[]),...("series" in value?["series"]:[])]);
  if("series" in value){requireValue(!value.asset&&!!value.access,fail);checkSeries(value.series!);requireValue(value.story===value.series!.slides[0].text,fail);}
  if("access" in value){
    fields(value.access,["react","reply","token"]);
    requireValue(rid(value.access!.token)&&typeof value.access!.react==="boolean"&&typeof value.access!.reply==="boolean",fail);
  }
  if("asset" in value){
    fields(value.asset,["id","kind"]);
    requireValue(validId(value.asset.id as string)&&(value.asset.kind==="png"||value.asset.kind==="circle"),fail);
  }
  requireValue(seq(value.issued)&&value.issued<=now+60000&&typeof value.status==="string"&&value.status.length<=64&&
    typeof value.story==="string"&&value.story.length<=500&&!/[\p{Cc}\u202a-\u202e\u2066-\u2069]/u.test(value.status+value.story),fail);
}
export function shareMoment(s:Space,to:Pair,status:string,story:string,asset?:StoryAsset,rights?:AudienceRights,series?:Reel,pinned=false,cover?:Cover){
  const k=momentKey(to,true),now=Date.now();
  const value={...(cover?{cover}:{}),...(pinned?{pinned:true as const}:{}),issued:Math.max(now,(s.moments?.[k]?.issued??0)+1),status:status.trim(),story:story.trim(),...(asset?{asset}:{}),
    ...(series?{series}:{}),...(rights&&(status.trim()||story.trim()||asset||series)?{access:{react:rights.react,reply:rights.reply,token:random()}}:{})};
  checkMoment(value,now);
  if(pinned)(s.pinUntil??={})[k]=storyEnd(value);
  (s.moments??={})[k]=value;
  delete s.responses?.[k];
}
export function liveMoments(s:Space,now=Date.now()){
  const result:Moments={};
  for(const [k,m] of Object.entries(s.moments??{})){
    if(storyEnd(m)>now)result[k]=m;
    // Keep only an empty withdrawal if a short replacement expired before an older pin.
    else if((s.pinUntil?.[k]??0)>now)result[k]={issued:m.issued,status:"",story:"",pinned:true};
  }
  return result;
}
// Личный ответ живёт только вместе с конкретной историей на этой паре устройств.
function validateResponse(f:Feedback){
  fields(f,["token","rev","reaction","replies"]);
  requireValue(rid(f.token)&&seq(f.rev)&&(!f.reaction?f.reaction==="":reactions.includes(f.reaction))&&
    Array.isArray(f.replies)&&f.replies.length<=8&&f.replies.every(t=>typeof t==="string"&&t===t.trim()&&
      !!t&&t.length<=500&&!/[\p{Cc}\u202a-\u202e\u2066-\u2069]/u.test(t)),fail);
}
function permitted(m:Moment|undefined,f:Feedback){
  return visibleStory(m)&&m?.access?.token===f.token&&(!f.reaction||m.access.react)&&(!f.replies.length||m.access.reply);
}
export function respond(s:Space,to:Pair,token:string,change:{reply:string}|{reaction:string}){
  const k=momentKey(to,false),m=s.moments?.[k],old=s.responses?.[k];
  requireValue(m?.access?.token===token&&("reply" in change?m.access.reply:m.access.react),fail);
  const next={token,rev:(old?.rev??0)+1,reaction:"reaction" in change?change.reaction:old?.reaction??"",
    replies:[...(old?.replies??[]),...("reply" in change?[change.reply.trim()]:[])]};
  validateResponse(next);
  requireValue(permitted(m,next),fail);
  (s.responses??={})[k]=next;
}
export function activeResponses(s:Space){
  return Object.fromEntries(Object.entries(s.responses??{}).filter(([k,f])=>permitted(s.moments?.[k],f)));
}
export const packetLimit=48000;
type Packet={v:1;through:number;receipt:string;items:Entry[];moment?:Moment;response?:Feedback};
export function packet(messages:Line[],origin:string,to:Pair,moment?:Moment,response?:Feedback){
  const lines=channel(messages,origin,to),last=lines.filter(r=>!r.sent).at(-1)?.event;
  const p:Packet={v:1,through:last?.seq??0,receipt:last?.id??"",items:[],...(response?{response}:{}),...(moment&&storyEnd(moment)>Date.now()?{moment}:{})};
  for(const r of lines)if(r.sent&&!r.ack){
    p.items.push(r.event);
    if(bytes(JSON.stringify(p)).length>packetLimit){p.items.pop();break;}
    if(p.items.length===32)break;
  }
  return last||p.items.length||p.moment||p.response?bytes(JSON.stringify(p)):undefined;
}
// Called ONLY after verifying the signed, encrypted dm-sync header, content and peer pin.
// The enclosing deviceSpace transaction discards every mutation on failure.
export function receive(s:Space,origin:string,to:Pair,data:Uint8Array){
  requireValue(data.length<=packetLimit,fail);
  const p:Packet=JSON.parse(fromBytes(data));
  fields(p,["v","through","receipt","items",...(p?.moment?["moment"]:[]),...(p&&"response" in p?["response"]:[])]);
  if("response" in p)validateResponse(p.response!);
  const now=Date.now();
  if(p.moment)checkMoment(p.moment,now);
  requireValue(p.v===1&&Array.isArray(p.items)&&p.items.length<=32,fail);
  const lines=channel(dialogView(s,origin).messages,origin,to);
  const own=lines.filter(r=>r.sent),incoming=lines.filter(r=>!r.sent);
  requireValue(p.through===0?p.receipt==="":seq(p.through)&&rid(p.receipt)&&own[p.through-1]?.event.id===p.receipt,fail);
  const fresh:Line[]=[];
  for(const event of p.items){
    checkEntry(event);
    if(event.seq<=incoming.length){
      const old=incoming[event.seq-1].event;
      requireValue(old.id===event.id&&old.kind===event.kind&&old.text===event.text&&old.target===event.target&&old.time===event.time,fail);
      continue;
    }
    requireValue(event.seq===incoming.length+1&&!lines.some(r=>r.event.id===event.id)&&authorized(lines,false,event),fail);
    const line={origin,contact:to.contact,device:to.device,sent:false,ack:false,event};
    incoming.push(line);lines.push(line);fresh.push(line);
  }
  for(const r of own)if(!r.ack&&r.event.seq<=p.through)write(s,{...r,ack:true});
  for(const r of fresh)write(s,r);
  const k=momentKey(to,false);
  if(p.moment&&storyEnd(p.moment)>now&&p.moment.issued>(s.moments?.[k]?.issued??0)){
    if(p.moment.pinned)(s.pinUntil??={})[k]=storyEnd(p.moment);
    (s.moments??={})[k]=p.moment;
    delete s.responses?.[k];
    delete s.viewedStories?.[k];
  }
  // Запоздалый отклик не меняет новую историю и не мешает получить обычные сообщения.
  const mine=momentKey(to,true),f=p.response,prior=s.responses?.[mine];
  if(f&&permitted(s.moments?.[mine],f)&&(!prior||prior.rev<f.rev&&prior.replies.every((t,i)=>f.replies[i]===t)))
    (s.responses??={})[mine]=f;
}

export function timeline(lines:Line[]){
  const result=lines.filter(r=>isMessage(r.event)).map(r=>({...r,body:r.event.text,version:r.event.id,edited:false,seen:false,mine:"",theirs:""}));
  const index=new Map(result.map(r=>[r.event.id,r]));
  for(const {sent,event,ack} of lines){
    const row=index.get(event.target);
    if(!row)continue;
    if(event.kind==="edit"&&sent===row.sent){row.body=event.text;row.edited=true;row.ack=ack;row.version=event.id;}
    if(event.kind==="react")row[sent?"mine":"theirs"]=event.text;

  }
  const seen=new Set(lines.filter(r=>r.event.kind==="seen").map(r=>r.event.target));
  for(const row of result)row.seen=seen.has(row.version);
  return result.sort((a,b)=>a.event.time-b.event.time);
}
