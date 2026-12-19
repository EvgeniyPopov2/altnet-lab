import {InterruptedRead,type DownloadWindow} from "./downloadWindow";
import {PART} from "./attachmentCrypto";
import type {Peer} from "../communities/rooms";

export const WIDTH=(PART+16)/2;
export const STRIPE_MIN=8*1024**2;
export const stripeWidth=(count:number)=>count===6?WIDTH/2:WIDTH;
export const stripeSize=(wire:number,count=3)=>Math.ceil(wire/(PART+16))*stripeWidth(count);
export const threshold=(count:number)=>count===6?4:2;
export type Plan={pool?:true;lane:number;wire:number;members:string[];hashes:string[]};
export type Provider=Peer&{lane?:number;lanes?:number};
const hash=(v:unknown)=>typeof v==="string"&&/^[a-f0-9]{64}$/.test(v);

export function validPlan(p:Plan,size:number,digest:string){
  const count=p?.hashes?.length;
  return p&&Number.isSafeInteger(p.wire)&&STRIPE_MIN<=p.wire&&p.wire<=16384*WIDTH*2&&stripeSize(p.wire,count)===size&&
    Array.isArray(p.members)&&(count===6?p.members.length>=6&&p.members.length<=12:p.members.length>=3&&p.members.length<=8)&&new Set(p.members).size===p.members.length&&
    (p.pool===true)===(p.members.length>(count===6?10:5))&&p.members.every(hash)&&Number.isInteger(p.lane)&&p.lane>=0&&p.lane<p.members.length&&
    Array.isArray(p.hashes)&&(count===3||count===6)&&p.hashes.every(hash)&&p.hashes[p.lane%count]===digest;
}

export function xorLanes(a:Uint8Array,b:Uint8Array){
  if(!a.length||a.length!==b.length||a.length%WIDTH||a.length>WIDTH*8)throw Error("Повреждён фрагмент.");
  const out=new Uint8Array(a.length);
  for(let i=0;i<out.length;i++)out[i]=a[i]^b[i];
  return out;
}

// Только шифротекст. У получателя после сборки проверяется GCM каждой части.
export function joinLanes(left:number,a:Uint8Array,right:number,b:Uint8Array,length:number){
  if(![0,1,2].includes(left)||![0,1,2].includes(right)||left===right||
     !Number.isSafeInteger(length)||length<=0||stripeSize(length)!==a.length||a.length!==b.length||
     a.length>8*WIDTH)throw Error("Не хватает разных фрагментов.");
  const lanes:Uint8Array[]=[];
  lanes[left]=a;lanes[right]=b;
  if(left===2||right===2)lanes[3-left-right]=xorLanes(a,b);
  const bytes=new Uint8Array(length);
  for(let i=0;i*WIDTH<length;i++){
    const offset=Math.floor(i/2)*WIDTH;
    bytes.set(lanes[i%2].subarray(offset,offset+Math.min(WIDTH,length-i*WIDTH)),i*WIDTH);
  }
  return bytes.buffer;
}

export type ReadTiming={duration:number;finished:number};

// У клиента Linux до четырёх свободных соединений по 12 секунд. Сначала
// используем то, которое может остыть за время ещё одного запроса.
// Это подсказка для очереди, право на чтение проверяет сам транспорт.
function prefer(a:ReadTiming|undefined,b:ReadTiming|undefined,now:number){
  const age=(t?:ReadTiming)=>t?now-t.finished:Infinity;
  const wait=Math.max(a?.duration??0,b?.duration??0);
  const urgent=(t?:ReadTiming)=>age(t)>=Math.max(3000,11000-wait)&&age(t)<12000;
  if(urgent(a)!==urgent(b))return urgent(a);
  if(urgent(a)&&age(a)!==age(b))return age(a)>age(b);
  return (a?.duration??0)>(b?.duration??0);
}

export async function collectPair(peers:Provider[],span:number,fetch:(p:Provider)=>Promise<ArrayBuffer>,count=3,parallel:1|2=1,times?:Map<Provider,ReadTiming>,window?:DownloadWindow){
  const found=new Map<number,Uint8Array>();
  const failed=new Set<Provider>();
  const retry=new Set<Provider>();
  const valid=peers.filter(p=>p.lane!==undefined&&(p.lanes??3)===count&&Number.isInteger(p.lane)&&p.lane>=0&&p.lane<count);
  const queue=window?.order(valid)??valid;
  const need=threshold(count);
  // Запоминаем длительность только в рамках текущей загрузки. Меняем
  // порядок выбранных источников, сохраняя приоритет запасных и дубликатов.
  const active=new Set<number>();
  const worker=async()=>{
    while(found.size+active.size<need){
      const seen=new Set([...found.keys(),...active]);
      let next=-1;
      const now=performance.now();
      for(let j=0;j<queue.length&&seen.size<need;j++){
        const p=queue[j];
        if(seen.has(p.lane!))continue;
        seen.add(p.lane!);
        if(next<0||prefer(times?.get(p),times?.get(queue[next]),now))next=j;
      }
      if((seen.size<need&&!retry.size)||next<0)return;
      const [p]=queue.splice(next,1);
      const lane=p.lane!;
      active.add(lane);
      try{
        const start=performance.now();
        const data=window?await window.measure(p,stripeWidth(count)*span,()=>fetch(p)):await fetch(p);
        if(data.byteLength!==stripeWidth(count)*span)throw Error();
        found.set(lane,new Uint8Array(data));
        if(times){
          const finished=performance.now(),elapsed=finished-start;
          times.set(p,{duration:((times.get(p)?.duration??elapsed)+elapsed)/2,finished});
        }
      }catch(error){
        if(window&&error instanceof InterruptedRead)retry.add(p);
        else failed.add(p);
      }
      finally{active.delete(lane);}
    }
  };
  // Пока медленный источник отвечает, второе место не простаивает.
  for(;;){
    await Promise.all(parallel===2?[worker(),worker()]:[worker()]);
    if(!window||found.size===need||!retry.size)break;
    const pending=[...retry].filter(p=>!found.has(p.lane!));
    if(new Set([...found.keys(),...pending.map(p=>p.lane!)]).size<need)break;
    // Оставляем уже полученные полосы в памяти. Повторяем только
    // недостающие роли после исчерпания доступных альтернатив.
    await window.retry();
    queue.push(...pending);
    retry.clear();
  }
  return {pair:Array.from(found),failed};
}

// Как в replica_car: четыре исходные полосы, P и Q над GF(256).
const rows=[[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1],[1,1,1,1],[1,2,4,8]];
const products=new Map<number,Uint8Array>();
function mul(a:number,b:number){
  let x=0;
  while(b){if(b&1)x^=a;a=(a<<1)^(a&128?0x11d:0);b>>=1;}
  return x;
}
type Fragment=[number,Uint8Array];
function combine(weights:number[],parts:Fragment[]){
  const out=new Uint8Array(parts[0][1].length);
  weights.forEach((v,i)=>{
    if(!v)return;
    const block=parts[i][1];
    let table=products.get(v);
    if(!table){table=Uint8Array.from({length:256},(_,x)=>mul(v,x));products.set(v,table);}
    for(let n=0;n<out.length;n++)out[n]^=table[block[n]];
  });
  return out;
}
function decode(parts:Fragment[]){
  const width=stripeWidth(6),len=parts[0]?.[1].length;
  if(parts.length!==4||!len||len%width||len>width*8||new Set(parts.map(p=>p[0])).size!==4||
     parts.some(([i,p])=>!Number.isInteger(i)||!rows[i]||p.length!==len))throw Error("Нужны четыре разные части.");
  const m=parts.map(([k],i)=>[...rows[k],...rows[i]]);
  for(let i=0;i<4;i++){
    const pivot=m.findIndex((r,n)=>n>=i&&r[i]!==0);
    if(pivot<0)throw Error("Зависимые части.");
    [m[i],m[pivot]]=[m[pivot],m[i]];
    let inv=1;
    while(inv<256&&mul(m[i][i],inv)!==1)inv++;
    if(inv===256)throw Error();
    m[i]=m[i].map(x=>mul(x,inv));
    for(let j=0;j<4;j++)if(i!==j&&m[j][i]){
      const factor=m[j][i];
      m[j]=m[j].map((x,n)=>x^mul(factor,m[i][n]));
    }
  }
  return (lane:number)=>{
    if(!Number.isInteger(lane)||!rows[lane])throw Error();
    const weights=rows[lane].map((_,n)=>rows[lane].reduce((acc,c,i)=>acc^mul(c,m[i][4+n]),0));
    return combine(weights,parts);
  };
}
export function recoverLane(parts:Fragment[],lane:number,count:number){
  if(parts.some(([n])=>n===lane))throw Error();
  if(count===6)return decode(parts)(lane);
  if(count!==3||parts.length!==2||[lane,...parts.map(([n])=>n)].sort().join()!=="0,1,2")throw Error();
  return xorLanes(parts[0][1],parts[1][1]);
}
export function assemble(parts:Fragment[],length:number,count:number){
  if(count===3&&parts.length===2)return joinLanes(parts[0][0],parts[0][1],parts[1][0],parts[1][1],length);
  if(count!==6||!Number.isSafeInteger(length)||length<=0||stripeSize(length,count)!==parts[0]?.[1].length)throw Error();
  const restore=decode(parts);
  const known=new Map(parts),width=stripeWidth(count),out=new Uint8Array(length);
  for(let n=0;n<4;n++){
    const block=known.get(n)??restore(n);
    for(let j=0;j<block.length/width;j++){
      const offset=(4*j+n)*width;
      if(offset>=length)break;
      out.set(block.subarray(j*width,j*width+Math.min(width,length-offset)),offset);
    }
  }
  return out.buffer;
}
