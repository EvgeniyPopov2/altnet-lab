import {boundedText,fields,requireValue as check} from "../identity/accountCrypto";
import type {Board,Hosted,Content,Peer} from "./rooms";

export type RoomKey={id:string;tag:string;channel:number};
export type Enrollment=Peer & {tag:string;epoch:number;joined:boolean};
export type Settings={
  reminder?:number;
  mode:"all"|"mentions"|"none";topics:number[];keywords:string;
  quiet:boolean;start:number;end:number;mute:number;
  preview:boolean;sound:boolean;cards:boolean;banner:boolean;
};
export type Watch=RoomKey&{settings:Settings;seen:number};
export const defaults:Settings={mode:"all",topics:[],keywords:"",quiet:false,start:1320,end:480,
  mute:0,preview:false,sound:false,cards:true,banner:true};
const num=(n:number,max=Number.MAX_SAFE_INTEGER)=>Number.isSafeInteger(n)&&n>=0&&n<=max;
const account=(s:string)=>typeof s==="string"&&/^[a-f0-9]{64}$/.test(s);
const valid=(s:string)=>typeof s==="string"&&/^c[a-f0-9]{15}$/.test(s);
export const roomKey=(r:RoomKey)=>[r.id,r.tag,r.channel].join(":");
export function validateLocal(watches:Watch[],enroll:Enrollment[]){
  check(Array.isArray(watches)&&watches.length<=512&&new Set(watches.map(roomKey)).size===watches.length);
  for(const w of watches){
    fields(w,["id","tag","channel","seen","settings"]);
    check(account(w.id)&&valid(w.tag)&&w.channel>0&&num(w.channel)&&num(w.seen));
    const s=w.settings;
    fields(s,["mode","topics","keywords","quiet","start","end","mute","preview","sound","cards","banner",...("reminder" in s?["reminder"]:[])]);
    if("reminder" in s)check([0,5,15,60].includes(s.reminder!));
    check(["all","mentions","none"].includes(s.mode)&&Array.isArray(s.topics)&&s.topics.length<=33&&
      s.topics.every(x=>num(x))&&new Set(s.topics).size===s.topics.length);
    check([s.quiet,s.preview,s.sound,s.cards,s.banner].every(x=>typeof x==="boolean")&&num(s.start,1439)&&
      num(s.end,1439)&&num(s.mute)&&(!s.quiet||s.start!==s.end),"Проверьте время тишины.");
    if(s.keywords!=="")boundedText(s.keywords,120,"Ключевые слова");
  }
  check(Array.isArray(enroll)&&enroll.length<=256&&new Set(enroll.map(r=>r.id+r.tag)).size===enroll.length);
  for(const r of enroll){
    fields(r,["id","device","tag","epoch","joined"]);
    check(account(r.id)&&account(r.device)&&valid(r.tag)&&r.epoch>0&&num(r.epoch)&&typeof r.joined==="boolean");
  }
}
type Feed=Content&Pick<Board,"portal">&Pick<Hosted,"server">;
function agenda(feed:Feed){
  return feed.portal?.events??feed.server?.events.map(e=>({...e,going:e.guests.includes(0)}))??[];
}
export function eventRows(feed:Feed,channel:number){
  const events=feed.posts.filter(p=>p.channel===channel&&!p.self).map(p=>({
    seq:p.id,topic:p.topic??0,text:p.text,by:p.author,card:false,
  }));
  const f=feed.forum;
  for(const item of [...f?.polls??[],...f?.lists??[]]){
    if(item.channel===channel&&!item.self)events.push({seq:item.rev,topic:item.topic,text:item.title,
      by:"items" in item?"Задачи":"Опрос",card:true});
  }
  for(const item of feed.portal?.events??[])if(item.channel===channel){
    events.push({seq:item.version,topic:-1,by:item.cancelled?"Отменено":item.programme?"Приглашение в кинозал":item.version===item.id?"Встреча":"Изменение встречи",text:item.title,card:true});
  }
  return events.sort((a,b)=>a.seq-b.seq);
}
// Только подтверждённое участие. Смена даты сбрасывает участие в самом документе.
export function reminders(feed:Feed,channel:number,s:Settings,name:string,now:Date){
  const lead=s.reminder??15;
  if(!lead||!s.cards||!s.banner&&!s.sound)return [];
  return agenda(feed).filter(e=>e.channel===channel&&e.going&&!e.cancelled&&
    (e.start>now.getTime()||!!e.programme&&now.getTime()-e.start<120000)&&e.start-now.getTime()<=lead*60000&&
    notify(s,{seq:e.version,topic:-1,by:"Афиша",text:e.title,card:true},name,now));
}
export function notify(s:Settings,e:ReturnType<typeof eventRows>[number],name:string,now:Date){
  const m=now.getHours()*60+now.getMinutes();
  if(s.mode==="none"||now.getTime()<s.mute||e.card&&!s.cards||s.topics.includes(e.topic))return false;
  if(s.quiet&&(s.start<s.end?m>=s.start&&m<s.end:m>=s.start||m<s.end))return false;
  if(s.mode==="all")return true;
  const text=e.text.toLowerCase();
  const mention="@"+name.toLowerCase();
  const words=s.keywords.split(",").map(x=>x.trim().toLowerCase()).filter(Boolean);
  return words.some(w=>text.includes(w))||text.split(mention).some((part,i,parts)=>
    i>0&&!/[\p{L}\p{N}_-]$/u.test(parts[i-1])&&!/^[\p{L}\p{N}_-]/u.test(part));
}
