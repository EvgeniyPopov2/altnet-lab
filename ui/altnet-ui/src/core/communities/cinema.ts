import type {Reservation} from "./cinemaPlan";
import {arrive,checkAudience,createAudience,tally,type Audience,type Party,type Presence} from "./audience";
import type {TrackFormat,TrackSource} from "../rtc/airTrackMedia";
import {boundedText,fields,requireValue} from "../identity/accountCrypto";
import {parseSiteRoot} from "../sites/siteCid";

// Время ведущего относится к текущему кадру, независимо от номера доставки ленты.
export type Clock={ms:number;rate:number;running:boolean};
export type Broadcast={distributed?:true;title:string;source:TrackSource;format:TrackFormat};
export type Screening=Clock&{broadcast?:Broadcast;audience?:Audience;channel:number;cid:string;session:number;stamp:number};
export type CinemaEdit=
  | {op:"screen";planned?:Reservation;broadcast?:Broadcast;channel:number;cid:string;party?:Party}
  | {op:"attend";session:number;presence:Presence}
  | {op:"allow";session:number;epoch:number;mic:boolean;camera:boolean}
  | {op:"clock";session:number;clock:Clock}
  | {op:"finish";session:number};
export type WatchRequest={scope:string;server:string;tag:string;channel:number;cid:string;party?:Party;planned?:Reservation;resume?:number;guest?:{session:number;epoch:number;device:string}};
export type Watching=WatchRequest&{session:number};
export const lease=75000;
export function checkScreening(s:Screening,channels:{id:number}[],seq:number,local=false){
  fields(s,[...("broadcast" in s?["broadcast"]:[]),"session","channel","cid","ms","rate","running","stamp",...("audience" in s?["audience"]:[])]);
  if("audience" in s){requireValue(s.audience);checkAudience(s.audience,local,s.broadcast?.distributed);}
  requireValue(Number.isSafeInteger(s.session)&&s.session>0&&s.session<=seq&&
    Number.isSafeInteger(s.stamp)&&s.stamp>0&&s.stamp<=seq&&
    channels.some(c=>c.id===s.channel)&&typeof s.running==="boolean"&&
    Number.isSafeInteger(s.ms)&&s.ms>=0&&s.ms<=86400000&&[.5,.75,1,1.25,1.5,2].includes(s.rate));
  if("broadcast" in s){
    const b=s.broadcast;
    requireValue(b&&s.cid===""&&s.ms===0&&s.rate===1&&s.audience&&!s.audience.choices.length);
    fields(b,["source","title","format",...("distributed" in b?["distributed"]:[])]);
    requireValue(!("distributed" in b)||b.distributed===true);
    boundedText(b.title,60,"Название трансляции");
    requireValue(["screen","camera"].includes(b.source)&&["720p30","720p60","1080p30","1080p60"].includes(b.format));
  }else parseSiteRoot(s.cid);
}
export function live(s:Screening,now=Date.now()){
  return s.stamp<=now+10000&&now-s.stamp<lease;
}
export function position(s:Screening,duration:number,now=Date.now()){
  return Math.min(Math.max(0,duration-.05),(s.ms+(s.running?Math.max(0,now-s.stamp)*s.rate:0))/1000);
}
export function updateScreening(previous:Screening|undefined,action:CinemaEdit,seq:number,stamp:number,host="Ведущий"):Screening|undefined{
  if(action.op==="screen"){
    requireValue(!previous||!live(previous,stamp),"Завершите текущий сеанс.");
    const audience=action.party?createAudience(action.party,host,stamp,action.broadcast?.distributed):undefined;
    return {...(action.broadcast?{broadcast:action.broadcast}:{}),...(audience?{audience}:{}),cid:action.cid,channel:action.channel,session:seq,stamp,ms:0,rate:1,running:false};
  }
  requireValue(previous&&previous.session===action.session,"Сеанс уже завершён.");
  if(action.op==="finish")return;
  requireValue(live(previous,stamp),"Время сеанса истекло.");
  if(action.op==="attend"||action.op==="allow"){
    const h=previous.audience;
    requireValue(h);
    if(action.op==="attend")return {...previous,audience:arrive(h,0,host,"",action.presence,stamp)};
    requireValue(!h.closed&&action.epoch>0&&h.seats.some(s=>s.epoch===action.epoch&&s.until>stamp));
    return {...previous,audience:tally(h,h.seats.map(s=>s.epoch!==action.epoch?s:{...s,mic:action.mic,camera:action.camera}),stamp)};
  }
  const {ms,running,rate}=action.clock;
  return {...previous,ms,running,rate,stamp,...(previous.audience?{audience:tally(previous.audience,previous.audience.seats,stamp)}:{})};
}
