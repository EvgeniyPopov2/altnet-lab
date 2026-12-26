import {boundedText,fields,requireValue as check} from "../identity/accountCrypto";
import {parseSiteRoot} from "../sites/siteCid";
import type {Choice} from "./audience";

// Нулевой голос означает воздержание. Только у ведущего есть соответствие
// голосов допускам. Перевыдача допуска не передаёт приглашение новому устройству.
type Bill={films:Choice[];started?:number;winner?:number};
export type Programme=Bill&{invited:number[];ballots:number[]};
export type Playbill=Bill&{votes:number[];mine:number};
export type Reservation={id:number;version:number};

export function leading(votes:number[]){
  return votes.indexOf(Math.max(...votes));
}
export function playbill(p:Programme,epoch:number):Playbill{
  const {films,started,winner}=p;
  const votes=films.map(()=>0);
  for(const n of p.ballots)if(n)votes[n-1]++;
  return {films,votes,mine:p.ballots[epoch?p.invited.indexOf(epoch)+1:0],
    ...(started?{started,winner}:{})};
}
const integer=(n:number,max:number)=>Number.isSafeInteger(n)&&n>=0&&n<=max;
function checkBill(p:Bill,keys:string[],seq:number){
  fields(p,["films",...keys,...("started" in p?["started","winner"]:[])]);
  check(Array.isArray(p.films)&&p.films.length>=1&&p.films.length<=5);
  for(const f of p.films){
    fields(f,["title","cid"]);boundedText(f.title,54,"Название фильма");
    check(typeof f.cid==="string"&&f.cid.length<=150&&parseSiteRoot(f.cid).toString()===f.cid);
  }
  check(new Set(p.films.map(f=>f.cid)).size===p.films.length,"Фильмы должны быть разными.");
  if("started" in p)check(integer(p.started!,seq)&&p.started!>0&&integer(p.winner!,p.films.length-1));
}
export function checkProgramme(p:Programme,seq:number,eligible:(n:number)=>boolean,cancelled=false){
  checkBill(p,["invited","ballots"],seq);
  check(Array.isArray(p.invited)&&p.invited.length<=32&&(cancelled||p.invited.length>0)&&
    new Set(p.invited).size===p.invited.length&&p.invited.every(n=>integer(n,Number.MAX_SAFE_INTEGER)&&n>0&&eligible(n)),
    "Проверьте доступ приглашённых к каналу.");
  check(Array.isArray(p.ballots)&&p.ballots.length===p.invited.length+1&&p.ballots.every(n=>integer(n,p.films.length)));
}
export function checkPlaybill(p:Playbill,seq:number){
  checkBill(p,["votes","mine"],seq);
  check(Array.isArray(p.votes)&&p.votes.length===p.films.length&&p.votes.every(n=>integer(n,33))&&
    p.votes.reduce((a,b)=>a+b,0)<=33&&integer(p.mine,p.films.length)&&(!p.mine||p.votes[p.mine-1]>0));
}
export function withdraw(p:Programme,eligible:(n:number)=>boolean){
  for(let i=p.invited.length-1;i>=0;i--)if(!eligible(p.invited[i])){
    p.invited.splice(i,1);p.ballots.splice(i+1,1);
  }
}
