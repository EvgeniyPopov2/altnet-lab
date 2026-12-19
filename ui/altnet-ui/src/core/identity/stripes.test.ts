import {describe,expect,it} from "vitest";
import {assemble,recoverLane,stripeWidth,collectPair,joinLanes,stripeSize,validPlan,WIDTH,xorLanes} from "./stripes";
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

describe("Восстановление 4/6",()=>{
  it("читает все пятнадцать четвёрок и восстанавливает обе пропавшие части",()=>{
    const w=stripeWidth(6),len=5*w+41;
    const raw=Uint8Array.from({length:len},(_,i)=>(i*31+(i>>7)+17)&255);
    const x2=(x:number)=>(x<<1)^(x&128?0x11d:0);
    const fragments=Array.from({length:6},()=>new Uint8Array(2*w));
    for(let i=0;i<raw.length;i++){
      const n=Math.floor(i/w)%4,j=Math.floor(i/(w*4))*w+i%w;
      fragments[n][j]=raw[i];
      fragments[4][j]^=raw[i];
      let v=raw[i];for(let k=0;k<n;k++)v=x2(v);
      fragments[5][j]^=v;
    }
    const parts=Array.from(fragments.entries()).reverse();
    for(let a=0;a<6;a++)for(let b=0;b<a;b++){
      const live=parts.filter(([i])=>i!==a&&i!==b);
      const full=new Uint8Array(assemble(live,len,6));
      expect(full.length).toBe(len);
      expect(full.every((v,n)=>raw[n]===v)).toBe(true);
      for(const lost of [a,b])expect(recoverLane(live,lost,6).every((v,n)=>v===fragments[lost][n])).toBe(true);
    }
    expect(()=>assemble(parts.slice(0,3),len,6)).toThrow();
    expect(()=>assemble([...parts.slice(0,3),parts[0]],len,6)).toThrow();
    expect(()=>assemble(parts.slice(0,4),len,3)).toThrow();
    expect(()=>recoverLane(parts.slice(0,4),4,6)).toThrow();
  });
  it("сразу отдаёт свободное место следующей роли, не скачивая пятую",async()=>{
    const peers=[0,0,1,2,3,4].map((lane,i)=>({lane,id:String(i),device:String(i),lanes:6}));
    const calls:number[]=[];
    let release!:()=>void,active=0,peak=0;
    const wait=new Promise<void>(resolve=>{release=resolve;});
    const {pair}=await collectPair(peers,8,async p=>{
      calls.push(p.lane!);
      peak=Math.max(peak,++active);
      if(p.lane===0)await wait;
      if(p.lane===3)release();
      --active;
      return new ArrayBuffer(8*stripeWidth(6));
    },6,2);
    expect(peak).toBe(2);
    expect(calls).toEqual([0,1,2,3]);
    expect(pair.map(([n])=>n).sort()).toEqual([0,1,2,3]);
  });
  it("начинает с долгого чтения только среди выбранных ролей и заменяет оборванное",async()=>{
    const peers=[0,1,2,3,4].map((lane,i)=>({lane,id:String(i),device:String(i),lanes:6}));
    const finished=performance.now();
    const times=new Map([[peers[3],{finished,duration:500}],[peers[4],{finished,duration:900}]]);
    const calls:number[]=[];
    const {pair,failed}=await collectPair(peers,1,async p=>{
      calls.push(p.lane!);
      if(p.lane===1)throw Error();
      return new ArrayBuffer(stripeWidth(6));
    },6,2,times);
    expect(calls.slice(0,2)).toEqual([3,0]);
    expect(calls).toHaveLength(5);
    expect(failed.has(peers[1])).toBe(true);
    expect(pair.map(([n])=>n).sort()).toEqual([0,2,3,4]);
  });
  it("даёт ожидающему соединению место до истечения 12 секунд простоя",async()=>{
    const peers=[0,1,2,3].map(lane=>({lane,id:String(lane),device:String(lane),lanes:6}));
    for(const idle of [9500,12500]){
      const now=performance.now(),calls:number[]=[];
      const times=new Map(peers.map((p,j)=>[p,{duration:4000-j*1000,finished:now-(j===3?idle:0)}]));
      await collectPair(peers,8,async p=>{
        calls.push(p.lane!);
        return new ArrayBuffer(8*stripeWidth(6));
      },6,2,times);
      expect(calls[0]).toBe(idle<12000?3:0);
      expect(calls.sort()).toEqual([0,1,2,3]);
    }
  });
  it("не начинает лишнюю передачу без четырёх ролей и сохраняет один поток Tor",async()=>{
    const peers=[0,1,2,3].map((lane,i)=>({lane,id:String(i),device:String(i),lanes:6}));
    let active=0,peak=0,reads=0;
    async function get(){
      reads++;
      peak=Math.max(peak,++active);
      await Promise.resolve();
      --active;
      return new ArrayBuffer(stripeWidth(6));
    }
    await collectPair(peers.slice(1),1,get,6,2);
    expect(reads).toBe(0);
    expect((await collectPair(peers,1,get,6,1)).pair).toHaveLength(4);
    expect(peak).toBe(1);
  });
  it("переживает два недоступных узла, отбрасывает дубликаты и старый формат",async()=>{
    const peers=[0,1,1,2,3,4,5].map((lane,i)=>({lane,id:String(i),device:String(i),lanes:6}));
    const {pair,failed}=await collectPair([{...peers[0],lanes:3},...peers],8,async p=>{
      if(p.lane===0)throw Error();
      return new ArrayBuffer(p.lane===2?12:stripeWidth(6)*8);
    },6);
    expect(pair.map(([n])=>n)).toEqual([1,3,4,5]);
    expect(failed.size).toBe(2);
    const members=peers.slice(1).map(p=>p.device.repeat(64)),wire=3*1024**3+16*16384;
    const plan={members,wire,lane:3,hashes:members};
    expect(validPlan(plan,16384*stripeWidth(6),members[3])).toBe(true);
    expect(validPlan({...plan,hashes:members.slice(0,3)},stripeSize(wire),members[0])).toBe(false);
    expect(validPlan({...plan,pool:true,hashes:members.slice(0,3)},stripeSize(wire),members[0])).toBe(true);
    expect(validPlan({...plan,pool:true},16384*stripeWidth(6),members[3])).toBe(false);
  });
});
