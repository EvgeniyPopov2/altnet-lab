import {PART} from "./attachmentCrypto";
import type {Peer} from "../communities/rooms";

export const WIDTH=(PART+16)/2;
export const STRIPE_MIN=8*1024**2;
export const stripeSize=(wire:number)=>Math.ceil(wire/(PART+16))*WIDTH;
export type Plan={lane:number;wire:number;members:string[];hashes:string[]};
export type Provider=Peer&{lane?:number};
const hash=(v:unknown)=>typeof v==="string"&&/^[a-f0-9]{64}$/.test(v);

export function validPlan(p:Plan,size:number,digest:string){
  return p&&Number.isSafeInteger(p.wire)&&STRIPE_MIN<=p.wire&&p.wire<=16384*WIDTH*2&&stripeSize(p.wire)===size&&
    Array.isArray(p.members)&&p.members.length>=3&&p.members.length<=4&&new Set(p.members).size===p.members.length&&
    p.members.every(hash)&&Number.isInteger(p.lane)&&p.lane>=0&&p.lane<p.members.length&&
    Array.isArray(p.hashes)&&p.hashes.length===3&&p.hashes.every(hash)&&p.hashes[p.lane%3]===digest;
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

export async function collectPair(peers:Provider[],span:number,fetch:(p:Provider)=>Promise<ArrayBuffer>){
  const found=new Map<number,Uint8Array>();
  const failed=new Set<Provider>();
  for(const p of peers){
    if(p.lane===undefined||![0,1,2].includes(p.lane)||found.has(p.lane))continue;
    try{
      const data=await fetch(p);
      if(data.byteLength!==WIDTH*span)throw Error();
      found.set(p.lane,new Uint8Array(data));
      if(found.size===2)break;
    }catch{failed.add(p);}
  }
  return {pair:Array.from(found),failed};
}
