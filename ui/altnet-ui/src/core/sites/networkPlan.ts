import {isRecord} from "../records";

export type EcoMode="auto"|"eco"|"normal";
export type Budget={month:string;limitMiB:number;receiveMiB?:number;sendMiB?:number;mode:EcoMode;received:number;sent:number;blocked:boolean;serial:number};
export function budgetFrom(value:unknown):Budget|null{
  if(value===undefined||value===null)return null;
  if(!isRecord(value))throw Error();
  const {month,limitMiB,receiveMiB=0,sendMiB=0,mode,received,sent,blocked,serial}=value;
  const count=(n:unknown):n is number=>typeof n==="number"&&Number.isSafeInteger(n)&&n>=0;
  if(typeof month!=="string"||!/^\d{4}-(0[1-9]|1[0-2])$/.test(month)||
    !count(receiveMiB)||receiveMiB>8388608||!count(sendMiB)||sendMiB>8388608||
    !count(limitMiB)||limitMiB>8388608||!count(received)||!count(sent)||!count(serial)||
    typeof blocked!=="boolean"||(mode!=="auto"&&mode!=="eco"&&mode!=="normal"))throw Error();
  return {month,limitMiB,...(receiveMiB?{receiveMiB}:{}),...(sendMiB?{sendMiB}:{}),mode,received,sent,blocked,serial};
}

export type ResourceFlag="cpu"|"battery"|"disk"|"link"|"memory"|"heat"|"eco";
export type Resources={
  ram?:number|null;available?:number|null;temp?:number|null;cores?:number|null;weak?:boolean;budget?:Budget|null;
  cpu:number|null;battery:number|null;draining:boolean|null;free:number|null;
  link:"unknown"|"stable"|"slow";flags:ResourceFlag[];limit:number;hold:boolean;full:boolean;
};

export function resourceFrom(data:unknown):Resources|null{
  if(data===null||data===undefined)return null;
  if(!isRecord(data))throw Error();
  const {cpu,battery,draining,free,link,flags,limit,hold,full}=data;
  const metric=(n:unknown,max=100):n is number|null=>n===null||
    typeof n==="number"&&Number.isSafeInteger(n)&&n>=0&&n<=max;
  if(!metric(cpu)||!metric(battery)||!metric(free,Number.MAX_SAFE_INTEGER)||
    (draining!==null&&typeof draining!=="boolean")||
    (link!=="unknown"&&link!=="stable"&&link!=="slow")||
    !Array.isArray(flags)||flags.length>7||!flags.every(f=>["cpu","battery","disk","link","memory","heat","eco"].includes(f))||
    typeof limit!=="number"||![0,256,512,1024].includes(limit)||typeof hold!=="boolean"||typeof full!=="boolean")throw Error();
  const {ram,available,temp,cores,weak}=data;
  if(ram===undefined&&temp===undefined)return {cpu,battery,draining,free,link,flags,limit,hold,full};
  if(!metric(ram,Number.MAX_SAFE_INTEGER)||!metric(available,ram??0)||!metric(cores,65536)||typeof weak!=="boolean"||
    (temp!==null&&(typeof temp!=="number"||!Number.isFinite(temp)||temp<1||temp>125)))throw Error();
  return {cpu,battery,draining,free,link,flags,limit,hold,full,ram,available,temp,cores,weak,budget:budgetFrom(data.budget)};
}

export const resourcePause=(r:Resources|null)=>!!(r?.hold||r?.full);
export function effectiveLimit(manual:number,r:Resources|null){
  const auto=r?.limit??0;
  return manual&&auto?Math.min(manual,auto):manual||auto;
}

export type Schedule={enabled:boolean;days:number;start:number;end:number;sharingPaused:boolean};
export const anytime:Schedule={enabled:false,days:127,start:0,end:420,sharingPaused:false};

export function scheduleFrom(value:unknown):Schedule{
  if(value===undefined)return {...anytime};
  if(!isRecord(value)||typeof value.enabled!=="boolean"||typeof value.sharingPaused!=="boolean"
    ||typeof value.days!=="number"||typeof value.start!=="number"||typeof value.end!=="number"
    ||!Number.isInteger(value.days)||value.days<1||value.days>127
    ||![value.start,value.end].every(v=>Number.isInteger(v)&&v>=0&&v<1440))throw Error("Некорректное расписание");
  const {enabled,days,start,end,sharingPaused}=value;
  return {enabled,days,start,end,sharingPaused};
}

export function inWindow(rule:Schedule,at:Date){
  if(!rule.enabled)return true;
  let day=(at.getUTCDay()+6)%7;
  const minute=at.getUTCHours()*60+at.getUTCMinutes();
  const {start,end}=rule;
  if(start<end&&(minute<start||minute>=end))return false;
  if(start>end){
    if(minute>=end&&minute<start)return false;
    if(minute<end)day=(day+6)%7;
  }
  return !!(rule.days&(1<<day));
}

export type Amounts={incoming:number;outgoing:number};
export type Sample=Amounts & {time:number};
export type Activity={total:Amounts;points:Sample[];last?:Sample};
export const noActivity=():Activity=>({total:{incoming:0,outgoing:0},points:[]});

// Считаем по монотонным часам. Сброс счётчика процесса не создаёт
// отрицательной скорости, разрыв наблюдения не рисует всплеск.
export function observe(activity:Activity,sample:Sample):Activity{
  const prev=activity.last;
  if(prev&&prev.time>=sample.time)return activity;
  const dt=prev?sample.time-prev.time:0;
  const delta=(key:keyof Amounts)=>sample[key]-(prev&&sample[key]>=prev[key]?prev[key]:0);
  const total={incoming:activity.total.incoming+delta("incoming"),outgoing:activity.total.outgoing+delta("outgoing")};
  const points=activity.points.filter(row=>row.time>=sample.time-60000);
  if(prev&&dt>=250&&dt<=12000){
    const rate=(key:keyof Amounts)=>Math.round(delta(key)*1000/dt);
    points.push({time:sample.time,incoming:rate("incoming"),outgoing:rate("outgoing")});
  }
  return {total,points,last:sample};
}
