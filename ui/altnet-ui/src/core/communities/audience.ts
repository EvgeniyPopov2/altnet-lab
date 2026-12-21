import {boundedText,fields,requireValue} from "../identity/accountCrypto";
import {parseSiteRoot} from "../sites/siteCid";

export const reactions=["👏","❤️","😂","🔥","😮","😢"] as const;
export type Choice={title:string;cid:string};
export type Party={closed:boolean;invited:number[];choices:Choice[]};
export type Presence={here:boolean;vote:number;emote:number;when:number;air:boolean};
export type Pulse=Presence&{session:number;seq:number};
export type Seat={epoch:number;name:string;until:number;vote:number;emote:number;when:number;mic:boolean;camera:boolean;air:string};
export type Audience={closed:boolean;choices:Choice[];counts:number[];seats:Seat[];invited?:number[]};
export const attendance=90000;
export const emptyPresence:Presence={here:true,vote:-1,emote:-1,when:0,air:false};
const integer=(n:number,min=0)=>Number.isSafeInteger(n)&&n>=min;
function checkChoice(row:Choice){
  fields(row,["cid","title"]);parseSiteRoot(row.cid);
  boundedText(row.title,54,"Название фильма");
}
function ballot(p:Pick<Presence,"vote"|"emote"|"when">,n:number){
  requireValue(integer(p.vote,-1)&&p.vote<n&&integer(p.emote,-1)&&p.emote<reactions.length&&integer(p.when));
}
export function checkPulse(p:Pulse){
  fields(p,["session","seq","here","vote","emote","when","air"]);
  requireValue(integer(p.session,1)&&integer(p.seq,1)&&typeof p.here==="boolean"&&typeof p.air==="boolean");
  ballot(p,4);
}
export function checkAudience(h:Audience,local:boolean,distributed=false){
  fields(h,["closed","choices","seats","counts",...(local?["invited"]:[])]);
  requireValue(typeof h.closed==="boolean"&&Array.isArray(h.choices)&&[0,2,3,4].includes(h.choices.length)&&
    Array.isArray(h.counts)&&h.counts.length===h.choices.length&&h.counts.every(n=>integer(n)&&n<=33)&&
    Array.isArray(h.seats)&&h.seats.length<=33);
  h.choices.forEach(checkChoice);
  requireValue(new Set(h.choices.map(c=>c.cid)).size===h.choices.length);
  if(local){
    const list=h.invited;
    requireValue(Array.isArray(list)&&(h.closed?list.length>0&&list.length<=(distributed?256:32):!list.length)&&
      list.every(n=>integer(n,1))&&new Set(list).size===list.length,"Выберите приглашённых зрителей.");
  }
  for(const s of h.seats){
    fields(s,["epoch","name","until","vote","emote","when","mic","camera","air"]);
    requireValue(integer(s.epoch)&&integer(s.until,1)&&typeof s.mic==="boolean"&&typeof s.camera==="boolean"&&
      typeof s.air==="string"&&(!s.air||/^[a-f0-9]{64}$/.test(s.air)));
    boundedText(s.name,64,"Позывной");ballot(s,h.choices.length);
  }
  requireValue(new Set(h.seats.map(s=>s.epoch)).size===h.seats.length&&h.seats.some(s=>!s.epoch));
}
export function admitted(h:Audience|undefined,epoch:number){
  return !h?.closed||!!h.invited?.includes(epoch);
}
export function tally(h:Audience,seats:Seat[],now=Date.now()):Audience{
  const fresh=seats.filter(s=>!s.epoch||s.until>now);
  return {...h,seats:fresh,counts:h.choices.map((_,i)=>fresh.filter(s=>s.vote===i).length)};
}
export function arrive(h:Audience,epoch:number,name:string,id:string,p:Presence,now=Date.now()){
  requireValue((!epoch||admitted(h,epoch))&&p.vote<h.choices.length);
  const other=h.seats.filter(s=>s.epoch!==epoch);
  if(!p.here&&epoch)return tally(h,other,now);
  const old=h.seats.find(s=>s.epoch===epoch&&s.until>now);
  const react=p.emote>=0&&p.when>(old?.when??0)&&p.when<=now+10000&&now-p.when<20000&&(!old?.when||p.when-old.when>=1000);
  const auto=h.closed||!epoch;
  return tally(h,[...other,{epoch,name,until:now+attendance,vote:p.vote,air:p.air?id:"",
    emote:react?p.emote:old?.emote??-1,when:react?p.when:old?.when??0,
    mic:auto||!!old?.mic,camera:auto||!!old?.camera}],now);
}
export function createAudience(p:Party,name:string,now:number,distributed=false){
  const h=arrive({...p,seats:[],counts:[]},0,name,"",emptyPresence,now);
  checkAudience(h,true,distributed);
  return h;
}
// До согласия на разговор не передаём постоянный идентификатор участника.
// Выбор других зрителей виден лишь в сумме. Список приглашённых остаётся у ведущего.
export function forViewer(h:Audience,epoch:number):Audience{
  const current=tally(h,h.seats);
  const mine=current.seats.find(s=>s.epoch===epoch);
  return {closed:h.closed,choices:h.choices,counts:mine?current.counts:current.counts.map(()=>0),
    seats:current.seats.filter(s=>mine||!s.epoch).map(s=>({
    ...s,vote:s.epoch===epoch?s.vote:-1,air:mine?.air?s.air:""
  }))};
}
export function winning(h:Audience){
  const max=Math.max(0,...h.counts);
  return max&&h.counts.filter(n=>n===max).length===1?h.choices[h.counts.indexOf(max)]:undefined;
}
