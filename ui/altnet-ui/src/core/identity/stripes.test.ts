import {describe,expect,it} from "vitest";
import {collectPair,joinLanes,stripeSize,validPlan,WIDTH,xorLanes} from "./stripes";
import {choose} from "./custodians";

describe("Зашифрованные фрагменты вложений",()=>{
  it("собирает все пары, в том числе с неполным последним блоком",()=>{
    const a=Uint8Array.from({length:3*WIDTH},(_,i)=>i&255);
    const b=Uint8Array.from(a,x=>x^19);
    const lanes=[a,b,xorLanes(a,b)];
    const original=new Uint8Array(6*WIDTH);
    for(let i=0;i<6;i++)original.set(lanes[i%2].subarray((i>>1)*WIDTH,((i>>1)+1)*WIDTH),i*WIDTH);
    for(const [x,y] of [[0,1],[0,2],[1,2],[1,0],[2,1],[2,0]]){
      for(const size of [4*WIDTH+17,5*WIDTH+1,6*WIDTH]){
        const bytes=new Uint8Array(joinLanes(x,lanes[x],y,lanes[y],size));
        expect(bytes.length).toBe(size);
        expect(bytes.every((v,p)=>original[p]===v)).toBe(true);
      }
    }
    expect(()=>joinLanes(0,a,0,b,original.length)).toThrow();
    expect(()=>joinLanes(0,a,1,b.slice(1),original.length)).toThrow();
  });
  it("переключается после отказа и не считает один фрагмент дважды",async()=>{
    const peers=[0,1,1,2].map((lane,i)=>({lane,id:String(i),device:String(i)}));
    const {pair,failed}=await collectPair(peers,2,async p=>{
      if(p.lane===0)throw Error();
      return new ArrayBuffer(WIDTH*2);
    });
    expect(pair.map(x=>x[0])).toEqual([1,2]);
    expect(failed.has(peers[0])).toBe(true);
    expect((await collectPair(peers,2,async()=>new ArrayBuffer(17))).pair).toEqual([]);
  });
  it("проверяет поручение и рассчитывает место для половины файла с тегами",()=>{
    const wire=3*1024**3+16*16384;
    const size=stripeSize(wire);
    expect(size).toBe(16384*WIDTH);
    const members=["1","2","3","4"].map(v=>v.repeat(64));
    const hashes=members.slice(0,3);
    const plan={members,wire,lane:3,hashes};
    expect(validPlan(plan,size,hashes[0])).toBe(true);
    expect(validPlan({...plan,lane:4},size,hashes[0])).toBe(false);
    expect(validPlan({...plan,members:members.fill(members[0])},size,hashes[0])).toBe(false);
    const candidates=[0,0,1,2,3,4].map((id,i)=>({id:String(id),device:String(i),label:"",capacity:size,latency:i}));
    expect(choose(candidates,size,4).map(x=>x.id)).toEqual(["0","1","2","3"]);
    expect(choose(candidates,size+1,4)).toHaveLength(0);
  });
});
