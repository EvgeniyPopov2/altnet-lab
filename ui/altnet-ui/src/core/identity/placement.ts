import type {Candidate} from "./custodians";
import type {KeeperGroups} from "./accountService";
import {stripeSize,STRIPE_MIN} from "./stripes";
import type {Peer} from "../communities/rooms";

// Наблюдения остаются в текущем сеансе. Отсутствие общей ошибки
// не доказывает независимость. Совпадения используются только как штраф.
export class OutageHistory {
  private rounds:{at:number;up:Set<string>;down:Set<string>}[]=[];
  clear(){this.rounds=[];}
  record(up:string[],down:string[],now=performance.now()){
    const last=this.rounds.at(-1);
    if(last&&now-last.at<30000)return;
    this.rounds=this.rounds.filter(r=>now-r.at<900000).slice(-7);
    this.rounds.push({at:now,up:new Set(up),down:new Set(down)});
  }
  linked(a:string,b:string,now=performance.now()){
    let joint=false,losses=0;
    for(const r of this.rounds){
      if(now-r.at>=900000)continue;
      if(r.up.has(a)&&r.up.has(b))joint=true;
      else if(r.down.has(a)&&r.down.has(b)&&r.up.size){
        if(joint)losses++;
        joint=false;
      }else if(!r.up.size)joint=false;
    }
    return losses>=2;
  }
}

// Распределяем ограниченную выборку. Два псевдонима одного узла
// не могут получить разные роли, включая роли резерва.
function sameDevice(a:Candidate,b:Candidate){
  return a.id===b.id||a.device===b.device||!!(a.machine&&a.machine===b.machine)||
    !!(a.host&&a.host===b.host)||!!(a.pin&&a.pin===b.pin);
}
function better(a:number[],b:number[]){
  for(let i=0;i<a.length;i++)if(a[i]!==b[i])return a[i]>b[i];
  return false;
}
type Plan={team:Candidate[];count:number;worst:number};
function select(pool:Candidate[],size:number,count:1|2|3|6,strict:boolean,history:OutageHistory):Plan{
  const valid=pool.filter(p=>p.capacity>=size&&(count!==6||p.six)&&(!strict||p.network));
  const result:Plan={team:[],count,worst:0};
  if(valid.length<count)return result;
  const conflicts=valid.map(a=>valid.map(b=>sameDevice(a,b)));
  const shared=valid.map(a=>valid.map(b=>!!(a.network&&a.network===b.network)||history.linked(a.device,b.device)));
  const ranked:number[]=[];
  let best:number[]=[];
  function evaluate(){
    const primary=ranked.slice(0,count);
    let worst=1,pairs=0,reservePairs=0;
    for(let i=0;i<ranked.length;i++){
      let loss=1;
      for(let j=0;j<ranked.length;j++){
        if(i===j||!shared[ranked[i]][ranked[j]])continue;
        if(i<count&&j<count){loss++;pairs++;}
        else reservePairs++;
      }
      if(i<count)worst=Math.max(worst,loss);
    }
    const reserves=ranked.slice(count);
    const score=[-worst,-pairs,new Set(primary.map(i=>valid[i].network).filter(Boolean)).size,
      reserves.length,-reservePairs,reserves.filter(i=>valid[i].autonomous).length,
      reserves.filter(i=>valid[i].permanent).length, -ranked.reduce((n,i)=>n+i,0),
      -reserves.reduce((n,i)=>n+i,0)];
    if(!best.length||better(score,best)){
      best=score;
      result.worst=worst;
      result.team=[...primary,...reserves.sort((i,j)=>Number(!!valid[j].autonomous)-Number(!!valid[i].autonomous))]
        .map(i=>valid[i]);
    }
  }
  function visit(from:number){
    const spare=ranked.length>=count;
    if(spare){
      evaluate();
      if(count<3||ranked.length>=count+(count===6?2:1))return;
    }
    for(let i=from;i<valid.length;i++){
      if(!spare&&valid.length-i<count-ranked.length)break;
      if(spare&&count===6&&(!valid[i].permanent||!valid[i].resilient||ranked.some(j=>!valid[j].resilient)))continue;
      if(ranked.some(j=>conflicts[i][j]||(strict&&shared[i][j])))continue;
      ranked.push(i);
      visit(ranked.length===count?0:i+1);
      ranked.pop();
    }
  }
  visit(0);
  return result;
}

export function placement(candidates:Candidate[],wire:number,groups:KeeperGroups,history=new OutageHistory()){
  const pool=candidates.filter(p=>Number.isSafeInteger(p.capacity)&&p.capacity>0&&Number.isFinite(p.latency)&&p.latency>=0)
    .map(p=>({...p,network:groups.devices[p.device]?.network,machine:groups.devices[p.device]?.machine}))
    .sort((a,b)=>(b.stability??0)-(a.stability??0)||Number(!!b.permanent)-Number(!!a.permanent)||
      a.latency-b.latency||b.capacity-a.capacity||a.device.localeCompare(b.device)).slice(0,12);
  if(wire>=STRIPE_MIN){
    const six=select(pool,stripeSize(wire,6),6,groups.strict,history);
    if(six.team.length&&six.worst<=2)return six;
    const three=select(pool,stripeSize(wire),3,groups.strict,history);
    if(six.team.length&&(!three.team.length||three.worst>1))return six;
    if(three.team.length)return three;
  }
  const pair=select(pool,wire,2,groups.strict,history);
  return pair.team.length?pair:select(pool,wire,1,groups.strict,history);
}

// При большой адресной книге сначала опрашиваем разные отмеченные сети.
export function spread<T extends Peer>(pool:T[],groups:KeeperGroups){
  const first:T[]=[],others:T[]=[],seen=new Set<number>();
  for(const p of pool){
    const n=groups.devices[p.device]?.network;
    if(!n&&groups.strict)continue;
    if(n&&!seen.has(n)){first.push(p);seen.add(n);}
    else others.push(p);
  }
  return [...first,...others];
}
