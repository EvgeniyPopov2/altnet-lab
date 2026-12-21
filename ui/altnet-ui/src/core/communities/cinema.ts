import {fields,requireValue} from "../identity/accountCrypto";
import {parseSiteRoot} from "../sites/siteCid";

// Время ведущего относится к текущему кадру, независимо от номера доставки ленты.
export type Clock={ms:number;rate:number;running:boolean};
export type Screening=Clock&{channel:number;cid:string;session:number;stamp:number};
export type CinemaEdit=
  | {op:"screen";channel:number;cid:string}
  | {op:"clock";session:number;clock:Clock}
  | {op:"finish";session:number};
export type WatchRequest={scope:string;server:string;tag:string;channel:number;cid:string;resume?:number;guest?:{session:number;epoch:number;device:string}};
export type Watching=WatchRequest&{session:number};
export const lease=75000;
export function checkScreening(s:Screening,channels:{id:number}[],seq:number){
  fields(s,["session","channel","cid","ms","rate","running","stamp"]);
  requireValue(Number.isSafeInteger(s.session)&&s.session>0&&s.session<=seq&&
    Number.isSafeInteger(s.stamp)&&s.stamp>0&&s.stamp<=seq&&
    channels.some(c=>c.id===s.channel)&&typeof s.running==="boolean"&&
    Number.isSafeInteger(s.ms)&&s.ms>=0&&s.ms<=86400000&&[.5,.75,1,1.25,1.5,2].includes(s.rate));
  parseSiteRoot(s.cid);
}
export function live(s:Screening,now=Date.now()){
  return s.stamp<=now+10000&&now-s.stamp<lease;
}
export function position(s:Screening,duration:number,now=Date.now()){
  return Math.min(Math.max(0,duration-.05),(s.ms+(s.running?Math.max(0,now-s.stamp)*s.rate:0))/1000);
}
export function updateScreening(previous:Screening|undefined,action:CinemaEdit,seq:number,stamp:number){
  if(action.op==="screen"){
    requireValue(!previous||!live(previous,stamp),"Завершите текущий сеанс.");
    return {cid:action.cid,channel:action.channel,session:seq,stamp,ms:0,rate:1,running:false};
  }
  requireValue(previous&&previous.session===action.session,"Сеанс уже завершён.");
  if(action.op==="finish")return;
  requireValue(live(previous,stamp),"Время сеанса истекло.");
  const {ms,running,rate}=action.clock;
  return {...previous,ms,running,rate,stamp};
}
